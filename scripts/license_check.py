#!/usr/bin/env python3
"""검토에 적힌 라이선스를 Hugging Face 저장소에 지금 표시된 라이선스와 대조한다(Gemini 불필요).

검토 결과가 틀렸거나, 검토 뒤에 라이선스가 바뀐 경우를 찾아 docs/data/licenses.json 에 기록한다. 판정은 바꾸지 않는다.
집계(export-reviews.yml)가 끝날 때마다 실행되며, 저장소 조회는 하루에 한 번만 하고 그 사이에는 저장된 값으로 비교한다.

result 값: '일치' / '더 엄격'(검토에 없는 제한이 저장소에 있음) / '다름' / '새로 표시됨'(검토는 미명시, 저장소에는 있음)
          / '별도 조건'(저장소가 other 로 표시해 전용 약관을 직접 읽어야 함) / '미표시'(저장소에 라이선스 표시가 없음)
          / '열 수 없음'(삭제·비공개·잘못된 주소)
"""
from __future__ import annotations

import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import evidence_sources as es

DATA = Path(__file__).resolve().parent.parent / "docs" / "data"
MAX_AGE = timedelta(hours=20)
WORKERS = 6
MISSING = "열 수 없음"

# ── 어느 저장소와 비교할지 ─────────────────────────────────────────
_HF_RE = re.compile(r"https?://(?:www\.)?huggingface\.co/datasets/([A-Za-z0-9][\w.\-]*/[A-Za-z0-9][\w.\-]*)")


def pick_repo(dataset: str, *texts: str) -> str:
    """요청·검토 본문의 링크 중 이름이 데이터셋과 가장 비슷한 Hugging Face 저장소. 비슷한 것이 없으면 빈 문자열."""
    repos = list(dict.fromkeys(r.rstrip(".") for text in texts for r in _HF_RE.findall(text or "")))
    scored = [(es.name_similarity(dataset, r), -i, r) for i, r in enumerate(repos)]
    best = max(scored, default=(0.0, 0, ""))
    return best[2] if best[0] >= es.MIN_RATIO else ""


# ── 라이선스 비교 ──────────────────────────────────────────────────
_CC_RE = re.compile(r"\b(?:cc|creative commons)[\s\-_]*by((?:[\s\-_]*(?:nc|sa|nd)\b)*)|creative commons attribution((?:[\s\-]*(?:non-?commercial|share-?\s?alike|no-?deriv\w*))*)", re.I)
_CC_KO_RE = re.compile(r"(?:\bcc|커먼즈)(?:\s*라이선스)?[\s\-:]*저작자\s*표시((?:[\s\-]*(?:비영리|변경\s*금지|동일\s*조건\s*변경\s*허락))*)", re.I)
_OTHERS = (
    ("cc0", r"\bcc[\s\-]?0\b|\bcc0|creative commons zero|public domain|퍼블릭 도메인"), ("mit", r"\bmit\b"), ("apache", r"\bapache"),
    ("bsd", r"\bbsd\b"), ("odc-by", r"\bodc[\s\-]*by\b|open data commons attribution"), ("odbl", r"\bodbl\b|open database licen"),
    ("cdla", r"\bcdla\b|community data licen[sc]e agreement"), ("gpl", r"\b[al]?gpl|general public licen"), ("openrail", r"openrail"), ("llama", r"\bllama\b.{0,12}licen"),
    ("pddl", r"\bpddl\b"), ("c-uda", r"c-uda"),
)
_NC_RE = re.compile(r"비영리|비상업|상업적[^.\n]{0,12}(?:금지|불가|제한)|non-?commercial|\bnc\b|연구\s*목적[^.\n]{0,8}(?:한정|만|제한)|research[- ]only", re.I)
_UNSTATED_RE = re.compile(r"미명시|미지정|미표기|미확인|불명|명시(?:되지|적)?[^.\n]{0,12}(?:없|않)|확인 불가|확인되지|파일 부재|not (?:stated|specified)|unknown", re.I)


def terms(text: str) -> tuple[set[str], set[str]]:
    """(라이선스 계열, 이용 제한). 제한은 nc(비영리)·nd(변경 금지)·sa(동일 조건 공유)."""
    text = re.sub("[\u2010-\u2015]", "-", text or "")
    names: set[str] = set()
    limits: set[str] = set()
    for m in _CC_RE.finditer(text or ""):
        tail = (m.group(1) or m.group(2) or "").lower()
        found = {k for k, p in (("nc", r"nc|non-?comm"), ("sa", r"sa|share"), ("nd", r"nd|no-?deriv")) if re.search(p, tail)}
        names.add("-".join(["cc-by", *sorted(found)]))
        limits |= found
    for m in _CC_KO_RE.finditer(text or ""):
        found = {k for k, word in (("nc", "비영리"), ("sa", "동일"), ("nd", "금지")) if word in m.group(1)}
        names.add("-".join(["cc-by", *sorted(found)]))
        limits |= found
    for name, pattern in _OTHERS:
        if re.search(pattern, text or "", re.I):
            names.add(name)
    if "gpl" in names or "odbl" in names:
        limits.add("sa")
    if _NC_RE.search(text or ""):
        limits.add("nc")
    return names, limits


# 코드가 곧 내용물인 데이터셋("코드 생성 벤치마크", "코드 스니펫")의 말은 소스코드의 라이선스를 가리키지 않는다.
_CODE_RE = re.compile(
    r"코드(?!\s*(?:생성|스니펫|조각|샘플|예제|벤치마크|리뷰|검색|요약|완성|이해|번역|추론|문제|수정|편집|쌍|모음|말뭉치|코퍼스|파일))"
    r"|\bcode\b(?![ -]*(?:generation|snippet|sample|example|benchmark|review|search|summar|completion|understanding|translation|reasoning|problem|edit|pair|corpus|file))"
    r"|소프트웨어|software", re.I)


def data_part(review: str) -> str:
    """'코드는 MIT, 데이터는 CC BY-NC' 처럼 나누어 적었으면 코드에 관한 부분을 뺀다."""
    # "CC BY 4.0 (데이터), MIT (코드)" 처럼 뒤에 적은 구분은 앞의 이름에 붙인다.
    review = re.sub(r"([^,;()（）\n]{1,80})[(（]\s*((?:소스\s*)?코드|데이터(?:셋|세트)?|(?:source )?code|data(?:set)?)\s*[)）]", r", \2: \1", review, flags=re.I)
    clauses = re.split(r"[,;()（）\n]|\.\s|\s/\s|(?<=이며)\s|(?<=이고)\s", review)
    is_data = [bool(re.search(r"데이터|\bdata", c, re.I)) for c in clauses]
    # 데이터를 따로 적었으면 나머지의 "코드 파일·코드 샘플" 은 소스코드를 가리킨다.
    about_code = re.compile(r"코드|\bcode\b|소프트웨어|software", re.I) if any(is_data) else _CODE_RE
    code = [c for c, data in zip(clauses, is_data) if not data and about_code.search(c)]
    rest = ", ".join(c for c in clauses if c not in code)
    return rest if code and terms(rest)[0] else review


def compare(review: str, live: str | None) -> str:
    """검토에 적힌 라이선스(문장)와 저장소에 표시된 라이선스(식별자)를 비교한다. 비교할 수 없으면 빈 문자열."""
    if live is None:
        return MISSING
    if not live or live == "unknown":
        return "미표시"
    if not (review or "").strip():
        return ""
    own = re.fullmatch(r"other \((.*)\)", live)
    # 전용 약관의 이름(mit-modified 등)에 든 낱말은 그 라이선스라는 뜻이 아니다. 표준 이름을 그대로 적은 경우만 비교한다.
    live_names, live_limits = terms(live) if not own or re.fullmatch(r"cc[-_ ]?(?:by|0)[\w.\- ]*", own.group(1), re.I) else (set(), set())
    names, limits = terms(data_part(review))
    if not live_names:  # 'other' 처럼 이름만으로는 조건을 알 수 없는 라이선스
        return "일치" if (own.group(1) if own else live).lower() in review.lower() else "별도 조건" if names else ""
    if names & live_names and live_limits <= limits:
        return "일치"
    if _UNSTATED_RE.search(review) and not names:
        return "새로 표시됨"
    return "더 엄격" if live_limits - limits else "다름"


# ── 조회와 기록 ────────────────────────────────────────────────────
def fetch_license(repo_id: str) -> str | None:
    """저장소에 표시된 라이선스. 표시가 없으면 '', 저장소를 열 수 없으면 None. 일시 오류는 예외로 올린다."""
    status, _, body = es.http_get(es.hf_api_url(repo_id))
    if status in (401, 404):  # Hugging Face 는 없는 저장소와 비공개 저장소에 모두 401 을 준다
        return None
    if status != 200:
        raise RuntimeError(f"HTTP {status}")
    card = json.loads(body).get("cardData") or {}
    value = card.get("license")
    text = ", ".join(map(str, value)) if isinstance(value, list) else str(value or "")
    name = card.get("license_name")
    return f"{text} ({name})" if name and text == "other" else text


_NOTES = {
    "일치": "✅ Hugging Face {repo}의 표시(`{live}`)와 같습니다.",
    "더 엄격": "⚠️ Hugging Face {repo}에는 **`{live}`** 로 표시돼 있어 검토 내용보다 제한이 많습니다. 사용 전에 저장소에서 확인하세요.",
    "다름": "⚠️ Hugging Face {repo}에는 **`{live}`** 로 표시돼 있어 검토 내용과 다릅니다. 공식 배포처의 라이선스를 확인하세요.",
    "별도 조건": "⚠️ Hugging Face {repo}에는 **`{live}`** 로 표시돼 있습니다. 저장소에 적힌 별도 약관을 직접 확인하세요.",
    "새로 표시됨": "ℹ️ Hugging Face {repo}에는 **`{live}`** 로 표시돼 있습니다. 배포자가 공식 권리자인지 함께 확인하세요.",
    MISSING: "⚠️ 검토에 적힌 Hugging Face {repo}를 열 수 없습니다(삭제·비공개·잘못된 주소).",
}
_BANNER_RE = re.compile(r"^> \*\*내부 검토 결과\*\*.*$", re.M)


def annotate(review: str, request: str, fetch=fetch_license) -> str:
    """검토 본문의 판정 바로 아래에 저장소 표시와 대조한 결과를 한 줄 넣는다. 비교할 수 없으면 본문을 그대로 돌려준다."""
    from export_dataset_reviews import parse_review  # 집계가 이 모듈을 쓰므로 순환을 피해 여기서 불러온다

    parsed = parse_review(review)
    repo = pick_repo(parsed["dataset"], request, review)
    if not repo or not _BANNER_RE.search(review):
        return review
    live = fetch(repo)
    note = _NOTES.get(compare(parsed["license_check"], live), "")
    if not note:
        return review
    link = f"[{repo}](https://huggingface.co/datasets/{repo})"
    line = "\n> **라이선스 대조** &nbsp;" + note.format(repo=link, live=str(live).replace("`", ""))
    return _BANNER_RE.sub(lambda m: m.group(0) + line, review, count=1)


def load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def update(rows: list[dict], old: dict, now: datetime, fetch=fetch_license) -> dict:
    """rows 의 hf_repo 를 (필요하면) 조회해 새 기록을 만든다. 조회에 실패한 저장소는 이전 값을 유지한다."""
    known: dict[str, dict] = dict(old.get("repos") or {})
    wanted = sorted({r["hf_repo"] for r in rows if r.get("hf_repo")})

    def is_fresh(repo: str) -> bool:
        try:
            return now - datetime.fromisoformat(known[repo]["checked_at"].replace("Z", "+00:00")) < MAX_AGE
        except (KeyError, ValueError, TypeError, AttributeError):
            return False

    def one(repo: str):
        try:
            return repo, fetch(repo), None
        except Exception as exc:  # noqa: BLE001 - 한 저장소의 실패가 나머지를 막지 않게 한다
            return repo, None, exc

    stamp = now.isoformat(timespec="seconds").replace("+00:00", "Z")
    failed = 0
    due = [r for r in wanted if not is_fresh(r)]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for repo, value, error in pool.map(one, due):
            if error is not None:
                failed += 1
                print(f"::warning::라이선스 조회 실패 {repo}: {type(error).__name__} {error}", file=sys.stderr)
                continue
            before = known.get(repo) or {}
            entry = {"license": value, "checked_at": stamp}
            if before and before.get("license") != value and before.get("license") and value:
                entry |= {"previous": before["license"], "changed_at": stamp}
            elif before.get("previous"):
                entry |= {"previous": before["previous"], "changed_at": before.get("changed_at", "")}
            known[repo] = entry
    results = []
    for row in rows:
        entry = known.get(row.get("hf_repo") or "")
        result = compare(row.get("license_check", ""), entry["license"]) if entry else ""
        if result:
            results.append({"issue": row["issue"], "repo": row["hf_repo"], "result": result} | entry)
    return {"checked_at": stamp, "failed": es.outage(failed, len(due)), "repos": {r: known[r] for r in wanted if r in known}, "rows": results}


def main() -> int:
    rows = load(DATA / "reviews.json").get("rows") or []
    if not rows:
        print("::error::reviews.json 을 읽을 수 없습니다.", file=sys.stderr)
        return 1
    path = DATA / "licenses.json"
    data = update(rows, load(path), datetime.now(timezone.utc))
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    counts: dict[str, int] = {}
    for r in data["rows"]:
        counts[r["result"]] = counts.get(r["result"], 0) + 1
    print(f"라이선스 대조: 저장소 {len(data['repos'])}개, 조회 실패 {data['failed']}개, 결과 {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
