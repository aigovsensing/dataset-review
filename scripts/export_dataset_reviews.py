#!/usr/bin/env python3
"""검토 결과(GitHub 이슈)를 CSV/JSON 으로 내보낸다 (대시보드·집계용).

`dataset-review` 라벨이 붙은 이슈들을 모아, 각 이슈의 최신 검토 댓글에서 구조화된
필드(데이터셋·판정·모델·라이선스·수집방식·개인정보·소송 여부 등)를 파싱해
docs/data/reviews.csv 와 docs/data/reviews.json 을 생성한다.

환경 변수
----------
GITHUB_TOKEN        : (필수) GitHub API 토큰 (Actions 의 secrets.GITHUB_TOKEN)
GITHUB_REPOSITORY   : (선택) "owner/repo". 미지정 시 --repo 인자 사용
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from content_check import QUOTE_LABEL, add_concerns
from license_check import pick_repo

API = "https://api.github.com"
REVIEW_MARKER = "오픈 데이터셋 법적 리스크 검토 결과"  # 검토 결과 댓글 식별용
OUT_DIR = Path(__file__).resolve().parent.parent / "docs" / "data"

# 소송 상세 필드(소송이 걸린 데이터셋 현황용). '## 3. 소송 리스크' 섹션에서 파싱한다.
LITIGATION_FIELDS = [
    "litigation_case", "litigation_court", "litigation_docket",
    "litigation_plaintiff", "litigation_defendant", "litigation_status",
    "litigation_claim", "litigation_strength", "litigation_how",
    "litigation_paragraph", "litigation_quote", "litigation_summary",
    "litigation_judgment", "litigation_basis",
    "litigation_overview", "litigation_kind",
]

CSV_FIELDS = [
    "issue", "dataset", "verdict", "model", "status",
    "review_confidence",
    "license_check", "license_judgment", "license_basis",
    "collection_check", "collection_judgment", "collection_basis",
    "privacy_check", "privacy_judgment", "privacy_basis",
    "litigation",
    *LITIGATION_FIELDS[:14],
    "author", "created_at", "updated_at", "url",
    "state", "comments",
    # 나중에 추가한 열은 CSV 를 열 순서로 읽는 사용자를 위해 뒤에 둔다.
    *LITIGATION_FIELDS[14:], "web_search", "evidence", "hf_repo", "verdict_gap", "reviewed_at", "concerns", "previous_verdict",
    "verdict_since",
]

CONFIDENCE_LABELS = {
    "ai-review-confidence-high": "high",
    "ai-review-confidence-medium": "medium",
    "ai-review-confidence-low": "low",
    "ai-review-confidence-bad": "bad",
}

_VERDICT_RE = re.compile(r"(사용 가능|추가 검토 필요|사용 비권고)")
_BANNER_VERDICT_RE = re.compile(r"^> \*\*내부 검토 결과\*\*.*$", re.M)
_CELL_RE = re.compile(r"(?<!\\)\|")  # 셀 안의 `\|` 는 글자다
# 검토 댓글의 모델 표기. 위에서부터 시도한다. 하이브리드는 최종 작성 모델을 대표로 쓴다.
_MODEL_RES = (
    re.compile(r"최종 작성[^`\n]*`([^`\n]+)`"),             # 하이브리드 2패스
    re.compile(r"\*\*검토 모델[^`\n]*`([^`\n]+)`"),          # 현재 형식(단일 · PLAIN)
    re.compile(r"모델 정보:\*\*\s*`([^`\n]+)`"),            # 2026-08 이전 형식
    re.compile(r"자동 생성 \(model:\s*(?:`|<code>)([^`<\n]+)"),  # 꼬리말(폴백 체인만 표기된 구버전)
)
# 웹검색 없이 생성된 검토(PLAIN). '외부 Google 검색' 보강이 붙은 경우는 제외한다.
_UNSEARCHED_RE = re.compile(r"\*\*검토 모델 \(PLAIN(?![^)\n]*외부 Google 검색)[^)\n]*\)")
_LIT_LEAD = r"소송 리스크[^\n]*\n[\s*\-`]*(?:소송 (?:개요|연루 여부)[*\s]*[:：][\s*`]*)?"
_LIT_UNVERIFIED_RE = re.compile(_LIT_LEAD + r"확인 불가 \((?:웹검색 미수행|CourtListener)")
_LIT_NOT_FOUND_RE = re.compile(_LIT_LEAD + r"미발견 \(CourtListener")
_STRENGTH_VALUE_RE = re.compile(r"근거\s*강도\**\s*[:：][\s*`]*([^\n]*)")
_DATASET_RE = re.compile(r"대상 데이터셋\*\*\s*&nbsp;\s*`([^`]+)`")
# '1. 요약 결론' 항목 불릿: "- **라벨** — 확인 결과: … / 내부 판단: … / 판단 근거: …"
# 들여쓰기 허용, 구분자는 em/en 대시만(하이픈 제외 — 다음 불릿의 '-' 를 삼키지 않도록),
# 대시 주변은 [ \t] 로 제한(줄바꿈을 넘지 않도록).
_BULLET_RE = re.compile(r"^[ \t]*[-*][ \t]+\*\*(.+?)\*\*[ \t]*[—–][ \t]*(.+)$", re.MULTILINE)


def _field(rest: str, key: str, stop: str | None) -> str:
    if stop:
        m = re.search(rf"{key}\s*[:：]\s*(.+?)(?:\s*[/—–]\s*(?:{stop})\s*[:：]|$)", rest)
    else:
        m = re.search(rf"{key}\s*[:：]\s*(.+)$", rest)
    return m.group(1).strip() if m else ""


def gh_get(url: str, token: str, attempts: int = 4):
    import time
    req = urllib.request.Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "dataset-review-export",
        },
    )
    last = None
    for i in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310 - 고정 api.github.com
                return json.loads(resp.read())
        except Exception as exc:  # noqa: BLE001 - 일시적 네트워크 오류 재시도
            last = exc
            if i < attempts - 1:
                time.sleep(2 * (i + 1))
    raise last


def list_review_issues(repo: str, token: str) -> list[dict]:
    issues: list[dict] = []
    page = 1
    while True:
        url = (
            f"{API}/repos/{repo}/issues?labels=dataset-review&state=all"
            f"&per_page=100&page={page}&sort=created&direction=desc"
        )
        batch = gh_get(url, token)
        if not batch:
            break
        issues += [i for i in batch if "pull_request" not in i]
        if len(batch) < 100:
            break
        page += 1
    return issues


def list_comments_by_issue(repo: str, token: str) -> dict[int, list[dict]] | None:
    """저장소의 모든 이슈 댓글을 한꺼번에 받아 이슈 번호별로 묶는다. 실패하면 None(이슈별 조회로 대체).

    이슈마다 조회하면 집계 한 번에 400회 이상을 호출해, Actions 토큰 한도(저장소당 시간당 1,000회)를
    하루 몇 번의 연속 실행만으로 소진한다. 일괄 조회는 10여 회면 끝난다.
    """
    grouped: dict[int, list[dict]] = {}
    page = 1
    try:
        while True:
            batch = gh_get(
                f"{API}/repos/{repo}/issues/comments?per_page=100&page={page}&sort=created&direction=asc", token
            )
            for c in batch:
                grouped.setdefault(int(c["issue_url"].rsplit("/", 1)[-1]), []).append(c)
            if len(batch) < 100:
                break
            page += 1
    except Exception as exc:  # noqa: BLE001 - 일괄 조회는 최적화일 뿐이므로 기존 방식으로 대체
        print(f"[warn] 댓글 일괄 조회 실패({type(exc).__name__}) → 이슈별 조회로 대체합니다.", file=sys.stderr)
        return None
    for comments in grouped.values():
        comments.sort(key=lambda c: c["id"])
    return grouped


def issue_comments(repo: str, issue: dict, token: str, grouped: dict[int, list[dict]] | None) -> list[dict]:
    """이슈의 댓글 목록. 일괄 조회분이 이슈에 기록된 댓글 수보다 적으면 그 이슈만 다시 조회한다."""
    number = issue["number"]
    if grouped is not None:
        comments = grouped.get(number, [])
        if len(comments) >= int(issue.get("comments") or 0):
            return comments
    return gh_get(f"{API}/repos/{repo}/issues/{number}/comments?per_page=100", token)


def is_bot_comment(comment: dict) -> bool:
    """검토 워크플로가 등록한 댓글인가. 누구나 댓글을 달 수 있으므로, 사람이 결과 양식을 흉내 낸 댓글은 집계하지 않는다."""
    return (comment.get("user") or {}).get("login") == "github-actions[bot]"


def latest_review(comments: list[dict]) -> dict:
    """마지막(최신) 검토 댓글. 없으면 빈 dict."""
    return next((c for c in reversed(comments) if is_bot_comment(c) and REVIEW_MARKER in (c.get("body") or "")), {})


def latest_review_comment(comments: list[dict]) -> str:
    return latest_review(comments).get("body") or ""


def verdict_history(comments: list[dict]) -> list[tuple[str, str]]:
    """같은 이슈의 검토들의 (판정, 작성 시각). 오래된 것부터."""
    return [(v, c.get("created_at") or "") for c in comments if is_bot_comment(c) and REVIEW_MARKER in (c.get("body") or "")
            if (v := parse_review(c["body"])["verdict"])]


def previous_verdict(comments: list[dict]) -> str:
    """같은 이슈의 이전 검토 가운데 최신 판정과 다른 가장 최근의 판정. 판정이 바뀐 적 없으면 ''."""
    history = verdict_history(comments)
    return next((v for v, _ in reversed(history) if v != history[-1][0]), "")


def verdict_since(comments: list[dict]) -> str:
    """지금 판정이 처음 나온 검토의 작성 시각. reviewed_at 과 같으면 마지막 재검토에서 바뀐 것이다."""
    since = ""
    for verdict, at in reversed(history := verdict_history(comments)):
        if verdict != history[-1][0]:
            break
        since = at
    return since


def csv_safe(value: object) -> object:
    """Excel 이 이슈 제목 등 외부 입력을 수식으로 실행하지 않게 한다(대시보드의 CSV 와 같은 규칙)."""
    return "'" + value if isinstance(value, str) and re.match(r"[=+\-@\t\r].", value) else value


def shrink_problem(old: list[dict], new: list[dict], key: str) -> str:
    """새 집계가 기존보다 크게 줄었으면 그 이유를 반환한다(정상이면 빈 문자열).

    GitHub API 의 부분 응답이나 결과 양식 변경으로 파싱이 깨졌을 때, 멀쩡한 대시보드 데이터를
    덮어쓰지 않기 위한 안전장치다. 건수가 적을 때는 정상적인 삭제와 구분할 수 없어 검사하지 않는다.
    """
    for label, before, after in (
        ("전체 건수", len(old), len(new)),
        (f"'{key}' 값이 있는 건수", sum(1 for r in old if r.get(key)), sum(1 for r in new if r.get(key))),
    ):
        if before >= 10 and after < before * 0.9:
            return f"{label}가 {before} → {after} 로 10% 넘게 줄었습니다"
    return ""


def write_outputs(stem: str, fields: list[str], rows: list[dict], key: str, out_dir: Path | None = None) -> bool:
    """<stem>.csv · <stem>.json 을 쓴다. 집계가 비정상적으로 줄었으면 기존 파일을 그대로 두고 False.

    의도한 감소라면 EXPORT_ALLOW_SHRINK=1 로 실행한다(Actions 수동 실행의 allow_shrink 옵션).
    """
    out_dir = out_dir or OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path, json_path = out_dir / f"{stem}.csv", out_dir / f"{stem}.json"
    try:
        data = json.loads(json_path.read_text(encoding="utf-8"))
        old = data if isinstance(data, list) else data.get("rows", [])
    except (OSError, ValueError):
        old = []
    problem = shrink_problem(old, rows, key)
    if problem and os.environ.get("EXPORT_ALLOW_SHRINK") != "1":
        print(f"::error::{stem} 집계를 저장하지 않았습니다: {problem}. "
              "의도한 변경이면 워크플로를 수동 실행하면서 allow_shrink 를 켜세요.", file=sys.stderr)
        return False
    payload = {
        "exported_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "rows": rows,
    }
    # 임시 파일에 모두 쓴 뒤 교체해, 도중에 중단돼도 반쪽짜리 파일이 남지 않게 한다.
    csv_tmp, json_tmp = csv_path.with_suffix(".csv.tmp"), json_path.with_suffix(".json.tmp")
    # Excel 한글 호환을 위해 UTF-8 BOM
    with csv_tmp.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows({k: csv_safe(v) for k, v in r.items()} for r in rows)
    json_tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(csv_tmp, csv_path)
    os.replace(json_tmp, json_path)
    print(f"내보내기 완료: {len(rows)}건 → {csv_path}")
    return True


def clean(cell: str) -> str:
    """표 셀 정리: 굵게/이스케이프 제거."""
    cell = cell.replace("\\|", "|").replace("**", "").strip()
    return "" if cell in ("—", "-") else cell


def status_from_labels(labels: list[str]) -> str:
    """이슈 라벨을 상태 하나로 줄인다(논문 집계와 공용).

    reviewed 와 review-failed 가 함께 있으면 유효한 결과가 있고 그 전후의 다른 실행만 실패한 것이므로 완료로 본다.
    실패한 이슈를 다시 검토하는 동안에는 review-failed 와 reviewing 이 함께 있으므로 검토 중으로 본다.
    """
    for name in ("reviewed", "reviewing", "review-failed"):
        if name in labels:
            return name
    return "pending"


def confidence_from_labels(labels: list[str]) -> str:
    """이슈의 AI 자동리뷰 만족도 레이블을 정규화한다."""
    for label, value in CONFIDENCE_LABELS.items():
        if label in labels:
            return value
    return ""


def parse_model(body: str) -> str:
    """검토 댓글에서 실제 사용한 모델명을 추출한다(논문 집계와 공용)."""
    for pattern in _MODEL_RES:
        m = pattern.search(body or "")
        if m:
            return m.group(1).strip()
    return ""


def litigation_status(body: str) -> str:
    """소송 여부: '있음' / '확인 불가'(조사하지 못함) / '미발견'(CourtListener 만 조회, 없음) / '해당 없음'(웹검색, 없음).

    '근거 강도' 가 적혀 있으면 소송이 보고된 것이다. 단 값이 모두 '해당 없음'·'없음' 이면
    양식만 채운 것이므로 소송으로 세지 않는다.
    """
    if _LIT_NOT_FOUND_RE.search(body):
        return "미발견"
    values = _STRENGTH_VALUE_RE.findall(body)
    if "근거 강도" in body and not (values and all(re.match(r"(?:해당 )?없음", v) for v in values)):
        # 검색하지 않았고 결론도 '확인 불가' 인데 강도 칸만 채워진 경우는 소송으로 보지 않는다.
        if not _LIT_UNVERIFIED_RE.search(body):
            return "있음"
    if _UNSEARCHED_RE.search(body) or _LIT_UNVERIFIED_RE.search(body):
        return "확인 불가"
    return "해당 없음"


def web_search(body: str) -> str:
    """웹검색으로 확인한 검토인가: '예' / '아니오'(모델 지식과 직접 조회한 자료만 사용) / ''(결과 없음)."""
    return "" if not body else "아니오" if _UNSEARCHED_RE.search(body) else "예"


def evidence_level(body: str) -> str:
    """무엇을 보고 작성한 검토인가: '웹검색' / '공개 자료'(직접 조회) / '없음'(모델 지식만) / ''(결과 없음)."""
    if web_search(body) != "아니오":
        return "웹검색" if body else ""
    return "공개 자료" if re.search(r"\*\*검토 모델 \(PLAIN[^)\n]*1차 자료 직접 조회", body) else "없음"


# 판정의 엄격한 정도. "추가 검토 불필요" 같은 부정형은 세지 않는다.
_STRICTNESS = (("사용 비권고", re.compile(r"비권고(?!(?:\s*(?:할|될|하|대상|사유|이유|정도|수준))*\s*(?:[은는이가도지]|까지는)?\s*(?:없|아님|아니|아닌|아닙|않))")), ("추가 검토 필요", re.compile(r"추가\s*검토[가는]?\s*필요(?!(?:성|\s*(?:사항|대상|사유))?[이은는]?\s*(?:없|하지\s*않|치\s*않|아님|아니|아닙))")), ("사용 가능", None))
GAP_ITEMS = (("license", "라이선스"), ("collection", "수집·생성"), ("privacy", "개인정보"))


_CONCLUSION_RE = re.compile(r"^>?[ \t]*💬[ \t]*\*\*결론\*\*(.*)$", re.M)


def _strictest(text: str) -> str | None:
    return next((name for name, pattern in _STRICTNESS if pattern and pattern.search(text)), None)


def conclusion_verdict(body: str) -> str:
    """결론 문장이 굵게 강조한 판정(여럿이면 가장 엄격한 것). 강조하지 않은 말은 조건 설명일 수 있어 보지 않는다."""
    m = _CONCLUSION_RE.search(body or "")
    # 강조 바로 뒤의 "…대상은 아닙니다"까지 이어서 읽는다. 판정의 첫 글자가 강조 안에 있을 때만 센다.
    plain, bold = "", set()
    for i, part in enumerate(re.split(r"\*\*", m.group(1)) if m else ()):
        if i % 2:
            bold.update(range(len(plain), len(plain) + len(part)))
        plain += part
    return next((name for name, pattern in _STRICTNESS if pattern and any(hit.start() in bold for hit in pattern.finditer(plain))), "")


def verdict_gap(parsed: dict) -> str:
    """종합 판정보다 엄격하게 판단된 항목: '개인정보: 추가 검토 필요' 형태(여럿이면 ' | '). 없으면 ''."""
    levels = [name for name, _ in _STRICTNESS]
    if parsed["verdict"] not in levels:
        return ""
    out = []
    for key, label in GAP_ITEMS:
        level = _strictest(parsed[f"{key}_judgment"])
        if level and levels.index(level) < levels.index(parsed["verdict"]):
            out.append(f"{label}: {level}")
    level = parsed.get("conclusion_verdict")
    if level and levels.index(level) < levels.index(parsed["verdict"]):
        out.append(f"결론: {level}")
    return " | ".join(out)


def annotate_gap(review: str) -> str:
    """새 검토 댓글: 항목 판단이 종합 판정보다 엄격하면 판정 아래에 알린다. 판정 자체는 바꾸지 않는다."""
    gap = verdict_gap(parse_review(review))
    if not gap:
        return review
    note = f"\n> **판정 확인** &nbsp;⚠️ 종합 판정보다 엄격하게 판단된 항목이 있습니다({gap.replace(' | ', ', ')}). 사용 전에 해당 항목을 직접 확인하세요."
    return re.sub(r"^> \*\*내부 검토 결과\*\*.*$", lambda m: m.group(0) + note, review, count=1, flags=re.M)


def parse_review(body: str) -> dict:
    """검토 댓글 본문에서 구조화 필드 추출."""
    data = {k: "" for k in (
        "verdict", "model", "dataset",
        "license_check", "license_judgment", "license_basis",
        "collection_check", "collection_judgment", "collection_basis",
        "privacy_check", "privacy_judgment", "privacy_basis", "litigation",
    )}
    if not body:
        return data

    data["model"] = parse_model(body)
    data["conclusion_verdict"] = conclusion_verdict(body)
    m = _DATASET_RE.search(body)
    if m:
        data["dataset"] = m.group(1).strip()
    # 상단의 판정 줄이 최종 판정이다. 그 줄이 없는 옛 형식만 첫 등장으로 읽는다(데이터셋 이름에 '사용 가능'이 들어 있을 수 있다).
    banner = _BANNER_VERDICT_RE.search(body)
    m = _VERDICT_RE.search(banner.group(0) if banner else body)
    if m:
        data["verdict"] = m.group(1)

    def key_of(label: str) -> str | None:
        if "라이선스" in label:
            return "license"
        if "수집" in label or "생성" in label:
            return "collection"
        if "개인정보" in label:
            return "privacy"
        return None

    # (1) 불릿 형식: "- **라벨** — 확인 결과: … / 내부 판단: … / 판단 근거: …"
    for label, rest in _BULLET_RE.findall(body):
        key = key_of(label.strip())
        if not key or data[f"{key}_check"]:
            continue
        data[f"{key}_check"] = clean(_field(rest, r"확인\s*결과", r"내부\s*판단|판단\s*근거") or rest)
        data[f"{key}_judgment"] = clean(_field(rest, r"내부\s*판단", r"판단\s*근거"))
        data[f"{key}_basis"] = clean(_field(rest, r"판단\s*근거", None))

    # (2) 표 형식(구버전 요약 결론/종합의견 표): | 라벨 | 확인 결과 | 내부 판단 | 근거 |
    #     불릿에서 못 채운 항목만 보완. 셀은 파이프로 안전하게 분리한다.
    for line in body.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            continue
        cells = [c.strip() for c in _CELL_RE.split(s.strip("|"))]
        if len(cells) < 4:
            continue
        label = cells[0].replace("**", "").strip()
        if "내부 검토 결과" in label or re.match(r"^:?-{2,}:?$", cells[1]):
            continue  # 판정 행/구분선 제외
        key = key_of(label)
        if not key or data[f"{key}_check"]:
            continue
        data[f"{key}_check"] = clean(cells[1])
        data[f"{key}_judgment"] = clean(cells[2])
        if len(cells) >= 4:
            data[f"{key}_basis"] = clean(cells[3])

    data["litigation"] = litigation_status(body)
    return data


# ── 소송 상세 파싱 ──────────────────────────────────────────────────────────
# '## 3. 소송 리스크' 섹션에서 사건명·법원·사건번호·원고·피고·침해 주장 요지·
# 근거 강도·원고가 어떻게 알아냈는가(판단 기준/소장 인용) 등을 추출한다.
# 모델 출력 형식이 (1) 중첩 불릿 또는 (2) 마크다운 표로 갈리므로 양쪽을 모두 처리한다.
_LIT_SECTION_RE = re.compile(r"소송\s*리스크(.*?)(?:</details>|\n#{1,3}\s|\Z)", re.S)
_STRENGTH_RE = re.compile(r"근거\s*강도\s*[:：]?\s*(강|중|약)")


def strip_cites(s: str) -> str:
    """표시용 정리: 자동 각주 `[N](url)`·`([출처](url))`·굵게·백틱·개행을 제거."""
    if not s:
        return ""
    s = re.sub(r"\s*\[\d+\](?:\((?:https?:)?//[^)]*\))?", "", s)     # [N](grounding url) · 줄인 형태 [N]
    s = re.sub(r"\s*\(\[출처(?: · 미조회)?\]\([^)]*\)(?:\s*,\s*\[출처(?: · 미조회)?\]\([^)]*\))*\)", "", s)  # ([출처](url), …)
    s = s.replace("**", "").replace("`", "")
    s = re.sub(r"^[\-*•·]\s+", "", s.strip())  # 앞머리 목록 기호 제거
    return re.sub(r"[ \t]+", " ", s).strip()


_LIT_LABELS = r"(?:사건명|법원|사건번호|원고\s*[·・‧/]\s*피고|상태)"


def _lit_field(text: str, key: str) -> str:
    """'키: 값' 의 값. 한 줄에 다른 항목이 이어지면 그 앞에서 끊고, 값이 아래 하위 목록에 있으면 ' / ' 로 잇는다."""
    m = re.search(rf"^(?P<lead>[ \t]*(?:[-*•][ \t]*)?)[^\n]*?{key}[ \t]*[:：][ \t]*(?P<value>[^\n]*)", text, re.M)
    if not m:
        return ""
    value = re.split(rf"\s+/\s+{_LIT_LABELS}\s*[:：]", m["value"])[0].strip()
    if value:
        return value
    indent = len(m["lead"].expandtabs(4)) - len(m["lead"].lstrip())
    nested = []
    for line in text[m.end():].splitlines()[1:]:
        if not line.strip() or len(line.expandtabs(4)) - len(line.expandtabs(4).lstrip()) <= indent:
            break
        nested.append(re.sub(r"^\s*[-*•]\s*", "", line).strip())
    return " / ".join(nested)


# 사건번호: 3:23-cv-03417 · 1:2026cv05567 · 1:23-cv-11195
_DOCKET_RE = re.compile(r"\d+:\d{2,4}-?\s?[a-z]{2}-?\d+", re.I)
_CASE_NAME_RE = re.compile(r"\bvs?\.|\s대\s")
_NOT_DIRECT_RE = re.compile(r"(?:직접|자체)[^.\n]{0,60}소송[^.\n]{0,30}(?:확인되지|미확인|아니|없)"
                            r"|직접적으로 (?:연관|관련)[^.\n]{0,60}확인되지")


def _split_overview(overview: str) -> dict:
    """'사건명 / 법원 / 사건번호 / 당사자 / 상태' 처럼 한 줄로 쓴 소송 개요를 나눈다(사건번호가 확인될 때만)."""
    parts = [p.strip() for p in re.split(r"\s+/\s+", overview)]
    at = next((i for i, p in enumerate(parts) if _DOCKET_RE.search(p)), -1)
    if at < 1 or not _CASE_NAME_RE.search(parts[0]):
        return {}
    found = {"litigation_case": parts[0], "litigation_docket": parts[at]}
    if at >= 2:
        found["litigation_court"] = parts[1]
    for part in parts[at + 1:]:
        sides = re.split(r"\s+(?:vs?\.|·)\s+", part, maxsplit=1)
        if len(sides) == 2 and "litigation_plaintiff" not in found:
            found["litigation_plaintiff"], found["litigation_defendant"] = sides
        else:
            found["litigation_status"] = part
    return found


def litigation_kind(detail: dict) -> str:
    """보고된 내용이 무엇인지: '소송' / '관련 소송'(이 데이터셋의 직접 소송은 미확인) / '분쟁 이력'(경고장·삭제 요청 등, 소송 없음)."""
    text = f"{detail['litigation_overview']} {detail['litigation_case']}"
    if not _CASE_NAME_RE.search(text) and not _DOCKET_RE.search(detail["litigation_docket"]):
        return "분쟁 이력"
    return "관련 소송" if _NOT_DIRECT_RE.search(f"{text} {detail['litigation_claim']}") else "소송"


def _lit_table_row(sec: str) -> list[str] | None:
    """소송 섹션의 '근거 강도 | 판단 기준 | …' 표에서 데이터 행 셀들을 반환."""
    lines = [l.strip() for l in sec.splitlines()]
    hdr = -1
    for i, l in enumerate(lines):
        if l.startswith("|") and "근거 강도" in l and "판단 기준" in l:
            hdr = i
            break
    if hdr < 0:
        return None
    for l in lines[hdr + 1:]:
        if not l.startswith("|"):
            continue
        if re.match(r"^\|\s*:?-{2,}", l):  # 구분선
            continue
        return [c.strip() for c in _CELL_RE.split(l.strip().strip("|"))]
    return None


def parse_litigation_detail(body: str) -> dict:
    d = {k: "" for k in LITIGATION_FIELDS}
    if not body:
        return d
    m = _LIT_SECTION_RE.search(body)
    if not m:
        return d
    sec = m.group(1)
    plain = sec.replace("**", "")  # 라벨의 굵게 제거(사건명/법원 등 매칭용)

    overview = strip_cites(_lit_field(plain, r"소송\s*개요"))
    d["litigation_overview"] = "" if re.match(rf"{_LIT_LABELS}\s*[:：]", overview) else overview  # 항목별로 나눠 썼으면 아래 필드에 담긴다
    d["litigation_case"] = strip_cites(_lit_field(plain, "사건명"))
    d["litigation_court"] = strip_cites(_lit_field(plain, "법원"))
    d["litigation_docket"] = strip_cites(_lit_field(plain, "사건번호"))
    d["litigation_status"] = strip_cites(_lit_field(plain, "상태"))

    parties = _lit_field(plain, r"원고\s*[·・‧/]\s*피고")
    if parties:
        # "원고: A / 피고: B", "원고 - A, 피고 - B" 등 구분자(: - –)·분리자(/ ,) 혼용을 처리.
        pm = (re.search(r"원고\s*[:：\-–]?\s*(.+?)\s*[,/]\s*피고\s*[:：\-–]?\s*(.+)", parties)
              or re.fullmatch(r"([^/]+?)\s+/\s+([^/]+)", parties))
        if pm:
            d["litigation_plaintiff"] = strip_cites(pm.group(1))
            d["litigation_defendant"] = strip_cites(pm.group(2))
        else:
            d["litigation_plaintiff"] = strip_cites(parties)

    d["litigation_claim"] = strip_cites(
        _lit_field(plain, r"(?:문제된[^:：\n]*침해\s*주장\s*요지|침해\s*주장\s*요지)")
    )

    sm = _STRENGTH_RE.search(plain)
    if sm:
        d["litigation_strength"] = sm.group(1)

    # (1) 중첩 불릿 형식
    d["litigation_how"] = strip_cites(_lit_field(plain, r"판단\s*기준[^:：\n]*"))
    d["litigation_paragraph"] = strip_cites(_lit_field(plain, r"소장\s*항\s*번호"))
    d["litigation_quote"] = strip_cites(_lit_field(plain, r"소장\s*원문\s*인용"))
    d["litigation_summary"] = strip_cites(_lit_field(plain, r"(?<![가-힣] )요약"))

    # (2) 표 형식 폴백(불릿에서 못 찾은 경우)
    if not d["litigation_how"]:
        cells = _lit_table_row(sec)
        if cells and len(cells) >= 5:
            if not d["litigation_strength"]:
                cm = re.search(r"(강|중|약)", cells[0])
                d["litigation_strength"] = cm.group(1) if cm else ""
            d["litigation_how"] = strip_cites(cells[1])
            d["litigation_paragraph"] = strip_cites(cells[2])
            d["litigation_quote"] = strip_cites(cells[3])
            d["litigation_summary"] = strip_cites(cells[4])

    if not d["litigation_case"]:
        if _CASE_NAME_RE.search(overview) and re.search(rf"소송\s*개요[^\n]*\s/\s+{_LIT_LABELS}\s*[:：]", plain):
            d["litigation_case"] = overview  # '소송 개요: A v. B / 법원: … / 사건번호: …'
        for key, value in _split_overview(overview).items():
            d[key] = d[key] or value
    d["litigation_kind"] = litigation_kind(d)

    d["litigation_judgment"] = strip_cites(_lit_field(plain, r"내부\s*판단"))
    d["litigation_basis"] = strip_cites(_lit_field(plain, r"판단\s*근거"))
    return d


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    args = sys.argv[1:]
    if not repo and args:
        repo = args[0]
    if not token or not repo:
        print("GITHUB_TOKEN 과 GITHUB_REPOSITORY(또는 인자로 owner/repo) 가 필요합니다.", file=sys.stderr)
        return 2

    issues = list_review_issues(repo, token)
    grouped = list_comments_by_issue(repo, token)
    rows: list[dict] = []
    for it in issues:
        num = it["number"]
        labels = [l["name"] for l in it.get("labels", [])]
        comments = issue_comments(repo, it, token, grouped)
        review = latest_review(comments)
        body = review.get("body") or ""
        parsed = parse_review(body)
        # 소송 상세는 소송이 확인된('있음') 경우에만 채운다.
        lit = parse_litigation_detail(body) if parsed["litigation"] == "있음" else {
            k: "" for k in LITIGATION_FIELDS
        }
        title = it.get("title", "")
        dataset = parsed["dataset"] or re.sub(r"^\s*\[(?:데이터셋검토|검토|Dataset ?Review)\]\s*", "", title, flags=re.I).strip()
        rows.append({
            "issue": num,
            "dataset": dataset,
            "verdict": parsed["verdict"],
            "model": parsed["model"],
            "status": status_from_labels(labels),
            "review_confidence": confidence_from_labels(labels),
            "license_check": parsed["license_check"],
            "license_judgment": parsed["license_judgment"],
            "license_basis": parsed["license_basis"],
            "collection_check": parsed["collection_check"],
            "collection_judgment": parsed["collection_judgment"],
            "collection_basis": parsed["collection_basis"],
            "privacy_check": parsed["privacy_check"],
            "privacy_judgment": parsed["privacy_judgment"],
            "privacy_basis": parsed["privacy_basis"],
            "litigation": parsed["litigation"] if body else "",
            **lit,
            "author": (it.get("user") or {}).get("login", ""),
            "created_at": it.get("created_at", ""),
            "updated_at": it.get("updated_at", ""),
            "url": it.get("html_url", ""),
            "state": it.get("state", ""),
            "comments": it.get("comments", 0),
            "web_search": web_search(body),
            "evidence": evidence_level(body),
            "hf_repo": pick_repo(dataset, it.get("body") or "", body),
            "verdict_gap": verdict_gap(parsed),
            "reviewed_at": review.get("created_at", ""),
            "previous_verdict": previous_verdict(comments) if parsed["verdict"] else "",
            "verdict_since": verdict_since(comments) if parsed["verdict"] else "",
            "unseen_quotes": f"> **{QUOTE_LABEL}**" in body,
        })
    add_concerns(rows)
    for row in rows:
        del row["unseen_quotes"]  # concerns 로 옮겨 적었다

    return 0 if write_outputs("reviews", CSV_FIELDS, rows, "verdict") else 1


if __name__ == "__main__":
    raise SystemExit(main())
