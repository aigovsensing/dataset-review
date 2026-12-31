#!/usr/bin/env python3
"""검토에 적힌 출처 링크가 실제로 열리는지, 논문 링크가 엉뚱한 논문을 가리키지 않는지 확인한다(Gemini 불필요).

자료를 조회하지 않고 작성된 검토에는 모델이 지어낸 주소가 섞일 수 있다. 특히 arXiv 번호는 아무 숫자나 적어도 다른 논문이
열리므로, 링크가 열리는 것만으로는 맞는 출처인지 알 수 없다. 그래서 논문의 실제 제목·초록에 데이터셋 이름이 있는지 본다.

 - 집계(export-reviews.yml)가 끝날 때: 모든 검토의 링크를 확인해 docs/data/sources.json 에 기록(홈페이지 표시용)
 - 새 검토를 등록할 때: 판정 바로 아래에 확인 결과를 한 줄로 추가(annotate)

확실할 때만 문제로 본다. 접속 거부(403·429)나 시간 초과는 '확인하지 못함'으로 두고 다음에 다시 확인한다.
kind 값: '열리지 않음' / '논문 확인 필요'(제목·초록에 데이터셋 이름이 없음. 맞는 논문인데 이름만 없을 수도 있어 단정하지 않고
          실제 제목을 함께 보여 준다)
"""
from __future__ import annotations

import html
import json
import os
import re
import socket
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date, datetime, timezone
from pathlib import Path

import evidence_sources as es
from license_check import load

DATA = Path(__file__).resolve().parent.parent / "docs" / "data"
WORKERS = 12
BUDGET = 150        # 초. 집계 한 번에 쓰는 시간. 남은 링크는 다음 집계에서 이어서 확인한다.
RECHECK_DAYS = {"ok": 14, "dead": 2, "unknown": 1}
DEAD, PAPER = "열리지 않음", "논문 확인 필요"

# 주소 안의 짝이 맞는 괄호(예: 위키백과)는 포함하고, 마크다운 링크를 닫는 괄호와 뒤따르는 한글은 제외한다.
_LINK_RE = re.compile(r"https?://(?:[^\s<>()\[\]\"'`|*가-힣]|\([^\s()<>]*\))+")
# 검색 결과 이동 주소는 며칠 뒤 만료되므로(홈페이지가 따로 표시) 확인하지 않는다.
_SKIP_RE = re.compile(r"vertexaisearch\.cloud\.google\.com|github\.com/[^/]+/dataset-review(?:/|$)")
_GENERIC = {"dataset", "datasets", "data", "benchmark", "challenge", "task", "corpus", "test", "train", "training", "development",
            "evaluation", "large", "scale", "open", "with", "from", "for", "the", "and", "new", "subset", "version", "bench", "model"}


def extract_links(text: str) -> list[str]:
    links = (u.rstrip(".,;:!?") for u in _LINK_RE.findall(text or ""))
    return list(dict.fromkeys(u for u in links if not _SKIP_RE.search(u)))


def mentions(dataset: str, text: str) -> bool:
    """논문 제목·초록이 데이터셋을 가리키는가. 이름 전체 또는 이름을 이루는 특징적인 낱말이 하나라도 있으면 그렇다고 본다."""
    squeeze = lambda s: re.sub(r"[^a-z0-9가-힣]", "", s.lower())  # noqa: E731
    body = squeeze(text)
    low = text.lower()
    for name in (dataset, *es.name_variants(dataset)):
        key = squeeze(name)
        if len(key) >= 6 and key in body:
            return True
        # 짧은 이름은 다른 낱말의 일부로 우연히 들어갈 수 있어(TRAM ↔ tramway) 독립된 낱말일 때만 인정한다.
        if 3 <= len(key) < 6 and re.search(rf"(?<![a-z0-9]){re.escape(name.lower())}(?![a-z])", low):
            return True
    words = re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|[가-힣]+", dataset)
    if any(len(w) >= 4 and w.lower() not in _GENERIC and re.search(rf"(?<![a-z0-9]){w.lower()}(?![a-z])", low) for w in words):
        return True
    # RDT-ft-data ↔ RDT-1B 처럼 짧은 약어는 대소문자까지 같은 낱말로 있을 때만 인정한다.
    short = re.findall(r"(?<![A-Za-z])[A-Z]{3,}(?![A-Za-z])", dataset)
    # MMLU ↔ Measuring Massive Multitask Language Understanding 처럼 머리글자로 만든 이름
    initials = "".join(w[0] for w in re.findall(r"[A-Za-z]+", text[:300])).upper()
    return any(re.search(rf"(?<![A-Za-z]){w}(?![A-Za-z])", text) or (len(w) >= 4 and w in initials) for w in short)


_arxiv_gate = threading.Semaphore(3)  # arXiv 는 한꺼번에 많이 요청하면 거절한다


def _paper(arxiv_id: str) -> tuple[int, str, str]:
    """(상태, 제목, 초록). Hugging Face 논문 목록에 없으면 arXiv 페이지를 직접 읽는다."""
    arxiv_id = re.sub(r"v\d+$", "", arxiv_id)
    status, _, body = es.http_get(f"https://huggingface.co/api/papers/{arxiv_id}")
    if status == 200:
        d = json.loads(body)
        return 200, es.clean(d.get("title") or "", 200), d.get("summary") or ""
    with _arxiv_gate:
        status, _, body = es.http_get(f"https://arxiv.org/abs/{arxiv_id}", max_bytes=120_000)
    title, abstract = (re.search(rf'name="citation_{k}" content="(.*?)"', body, re.S) for k in ("title", "abstract"))
    return status, es.clean(html.unescape(title.group(1)) if title else "", 200), html.unescape(abstract.group(1)) if abstract else ""


def _dns_works() -> bool:
    try:
        return bool(socket.getaddrinfo("huggingface.co", 443))
    except OSError:
        return False


def check(url: str, datasets: list[str]) -> dict:
    """링크 하나를 확인한다. {"s": ok|dead|unknown, "title": 논문 제목, "no": [제목·초록에 이름이 없는 데이터셋]}"""
    kind, args = es.classify_url(url)
    try:
        if kind == "arxiv":
            status, title, abstract = _paper(args[0])
            if status == 200 and title:
                return {"s": "ok", "title": title, "seen": sorted(datasets),
                        "no": sorted(d for d in datasets if not mentions(d, f"{title} {abstract}"))}
        else:  # Hugging Face 는 웹페이지보다 API 의 호출 한도가 넉넉하다. 저장소 안의 파일 주소는 그 파일을 확인해야 한다
            card = kind == "hf" and re.sub(r"[?#].*$", "", url).rstrip("/").endswith("/" + args[0])
            target = f"https://huggingface.co/api/datasets/{args[0]}?expand[]=gated" if card else url
            status, _, _ = es.http_get(target, max_bytes=2_000)
    except es.NoSuchHost:  # 지어낸 주소. 이쪽 DNS 가 통째로 고장 난 경우와 구분하려고 확실한 주소도 확인한다
        return {"s": "dead" if _dns_works() else "unknown"}
    except Exception:  # noqa: BLE001 - 시간 초과·접속 끊김은 링크가 틀렸다는 뜻이 아니다
        return {"s": "unknown"}
    # Hugging Face 는 없는 저장소와 비공개 저장소에 모두 401 을 준다. 어느 쪽이든 독자가 근거를 확인할 수 없다.
    if status in (404, 410) or (status == 401 and "huggingface.co/" in url):
        return {"s": "dead"}
    return {"s": "ok" if status == 200 else "unknown"}


def problems(links: list[str], dataset: str, known: dict[str, dict]) -> list[dict]:
    out = []
    for url in links:
        entry = known.get(url) or {}
        if entry.get("s") == "dead":
            out.append({"url": url, "kind": DEAD})
        elif dataset and dataset in (entry.get("no") or ()):
            out.append({"url": url, "kind": PAPER, "title": entry["title"]})
    return out


# ── 집계 기록 ──────────────────────────────────────────────────────
def update(rows: list[dict], old: dict, now: datetime, check=check, budget: float = BUDGET) -> dict:
    known: dict[str, dict] = dict(old.get("links") or {})
    today = now.date().isoformat()
    by_issue = {r["issue"]: extract_links("\n".join(str(v) for k, v in r.items() if k != "url" and isinstance(v, str))) for r in rows}
    datasets: dict[str, set[str]] = {}
    for r in rows:
        for url in by_issue[r["issue"]]:
            datasets.setdefault(url, set()).add(r["dataset"])

    def age(url: str) -> int:
        try:
            return (now.date() - date.fromisoformat(known[url]["at"])).days
        except (KeyError, ValueError, TypeError):
            return 10_000

    def is_due(url: str) -> bool:
        entry = known.get(url) or {}
        # 같은 논문을 새 데이터셋이 인용하면 그 이름으로 다시 비교한다.
        return age(url) >= RECHECK_DAYS.get(entry.get("s"), 0) or ("seen" in entry and not datasets[url] <= set(entry["seen"]))

    due = sorted((u for u in datasets if is_due(u)), key=lambda u: -age(u))  # 처음 보는 링크, 오래된 링크 순서
    deadline = time.monotonic() + budget

    def one(url: str):
        return (url, check(url, sorted(datasets[url]))) if time.monotonic() < deadline else (url, None)

    left = lost = tried = 0
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for url, entry in pool.map(one, due):
            # 시간이 모자라 열어 보지 못한 링크는 세지 않는다. 함께 세면 느린 장애에서 실패 비율이 낮게 나온다.
            tried += entry is not None and (known.get(url) or {}).get("s") in ("ok", "dead")
            if entry is None:
                left += 1
            elif entry["s"] == "unknown" and (known.get(url) or {}).get("s") in ("ok", "dead"):
                lost += 1  # 이번에만 확인하지 못했다 → 이전 결과를 유지하고 다음 집계에서 다시 본다
            else:
                known[url] = entry | {"at": today}
    found = [{"issue": r["issue"], "problems": p} for r in rows if (p := problems(by_issue[r["issue"]], r["dataset"], known))]
    return {"checked_at": now.isoformat(timespec="seconds").replace("+00:00", "Z"), "left": left, "failed": es.outage(lost, tried), "rows": found,
            "links": {u: known[u] for u in sorted(datasets) if u in known}}


# ── 새 검토 댓글 ───────────────────────────────────────────────────
_BANNER_RE = re.compile(r"^> \*\*내부 검토 결과\*\*.*$", re.M)
MAX_IN_REVIEW, REVIEW_SECONDS = 30, 45


def written_links(review: str) -> list[str]:
    """검토 본문에 적힌 링크. 자동으로 붙인 근거 자료 목록과 읽지 못한 주소 안내는 검토가 근거로 든 것이 아니므로 뺀다."""
    body = re.split(r"^## 📚", review, maxsplit=1, flags=re.M)[0]
    links = extract_links("\n".join(line for line in body.splitlines() if "📭" not in line))
    same: dict[tuple, str] = {}
    for url in links:  # 같은 논문의 소개·본문·PDF 주소는 한 번만 센다
        kind, args = es.classify_url(url)
        same.setdefault((kind, args) if kind == "arxiv" else ("url", url), url)
    return list(same.values())


def annotate(review: str, check=check) -> str:
    """검토 본문의 판정 아래에 출처 확인 결과를 한 줄 넣는다. 확인할 링크가 없으면 본문을 그대로 돌려준다."""
    from export_dataset_reviews import parse_review  # 집계 모듈과의 순환을 피해 여기서 불러온다

    dataset = parse_review(review)["dataset"].replace("확인 불가", "")
    links = written_links(review)[:MAX_IN_REVIEW]
    if not links or not _BANNER_RE.search(review):
        return review
    pool = ThreadPoolExecutor(max_workers=8)
    jobs = {pool.submit(check, url, [dataset]): url for url in links}
    done, _ = wait(jobs, timeout=REVIEW_SECONDS)
    pool.shutdown(wait=False, cancel_futures=True)
    known = {jobs[j]: j.result() for j in done if not j.exception()}
    bad = problems(links, dataset, known)
    opened = sum(e["s"] == "ok" for e in known.values()) - sum(p["kind"] == PAPER for p in bad)
    if bad:
        def text(p: dict) -> str:
            title = re.sub(r"[<>*_`|\[\]]", " ", p["title"])[:120]
            return f"<{p['url']}> 의 실제 제목은 “{title}”"
        dead, papers = ([p for p in bad if p["kind"] == k] for k in (DEAD, PAPER))
        parts = []
        if dead:
            parts.append(f"⚠️ 열리지 않는 링크 {len(dead)}개 — " + ", ".join(f"<{p['url']}>" for p in dead[:5]))
        if papers:
            parts.append(f"⚠️ 데이터셋 이름이 제목·초록에 없는 논문 {len(papers)}개(맞는 논문인지 확인하세요) — "
                         + ", ".join(text(p) for p in papers[:5]))
        note = " / ".join(parts)
    elif opened:
        note = f"✅ 링크 {len(links)}개 중 {opened}개가 열리는 것을 확인했습니다." + (
            f" 나머지 {len(links) - opened}개는 접속이 제한돼 확인하지 못했습니다." if opened < len(links) else "")
    else:
        return review
    return _BANNER_RE.sub(lambda m: m.group(0) + "\n> **출처 확인** &nbsp;" + note, review, count=1)


def main() -> int:
    rows = load(DATA / "reviews.json").get("rows") or []
    if not rows:
        print("::error::reviews.json 을 읽을 수 없습니다.", file=sys.stderr)
        return 1
    path = DATA / "sources.json"
    data = update(rows, load(path), datetime.now(timezone.utc))
    tmp = path.with_suffix(".json.tmp")
    lines = ",\n".join(f"  {json.dumps(u, ensure_ascii=False)}: {json.dumps(e, ensure_ascii=False)}" for u, e in data.pop("links").items())
    head = json.dumps(data, ensure_ascii=False, indent=1)
    tmp.write_text(f'{head[:-2]},\n "links": {{\n{lines}\n }}\n}}\n', encoding="utf-8")  # 링크마다 한 줄 → 변경 내역이 작다
    json.loads(tmp.read_text(encoding="utf-8"))
    os.replace(tmp, path)
    kinds = [p["kind"] for r in data["rows"] for p in r["problems"]]
    print(f"출처 확인: 문제 있는 검토 {len(data['rows'])}건(열리지 않음 {kinds.count(DEAD)}, 논문 확인 필요 {kinds.count(PAPER)}), "
          f"다음에 이어서 확인할 링크 {data['left']}개")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
