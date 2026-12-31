#!/usr/bin/env python3
"""논문 원문 확보 — 요청에 적힌 URL·첨부 파일에서 '실제로 읽을 수 있는' 논문 PDF 나 페이지 본문을 찾는다.

왜 별도 모듈인가
----------------
논문 검토는 원문을 읽었을 때만 의미가 있다. 과거에는 입력한 URL 중 첫 번째만 쓰고, 페이지를 실제로 읽었는지
확인하지 않아, 원문을 못 읽은 요청에도 '문제없음' 같은 확정 판정이 붙을 수 있었다(이슈 #34: 첫 줄은 학술지 첫 화면,
둘째 줄이 논문이었다). 이 모듈은
  1) 입력한 URL 을 모두 후보로 쓰고(arXiv·OpenReview·ACL Anthology·CVF 는 PDF 주소로 변환),
  2) 논문 소개 페이지에 적힌 PDF 주소(학술 색인용 `citation_pdf_url`)를 따라가며,
  3) 그래도 없으면 제목이 정확히 같은 arXiv 논문을 찾고,
  4) 끝내 PDF 가 없으면 내려받은 페이지의 본문이라도 근거로 돌려준다.

요청자가 넣은 URL 이므로 evidence_sources 의 주소 검사(사설·루프백 차단, 리다이렉트 재검증)를 그대로 적용한다.
"""
from __future__ import annotations

import http.client
import re
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser

import evidence_sources as ES

MAX_PDF_BYTES = 45 * 1024 * 1024
MAX_URLS = 6
MAX_FETCHES = 12             # 후보가 꼬리를 물어도 조회 횟수가 늘어나지 않게 하는 상한
PAGE_TEXT_LIMIT = 40_000     # 페이지 본문을 프롬프트에 넣는 상한(글자)
MAX_SECONDS = 600            # 원문을 찾는 데 쓰는 시간의 상한. 느린 주소가 여럿이면 정작 검토할 시간이 없어진다
RETRY_WAIT = 5               # 초. 잠깐의 장애로 받지 못한 파일을 다시 받기 전에 기다리는 시간
MIN_PAGE_TEXT = 800          # 이보다 짧으면 로그인·오류 화면으로 보고 원문으로 치지 않는다

# 원문 확인 수준 — 결과 댓글의 '원문 확인' 줄과 집계의 source_read 열에 그대로 쓰는 값.
READ_FULL = "전문"
READ_PAGE = "웹페이지"
READ_NONE = "미확인"


@dataclass
class PaperSource:
    pdf: bytes | None = None
    pdf_url: str = ""
    via: str = ""                                          # PDF 를 찾은 경로(사람이 읽는 설명)
    pages: list[tuple[str, str]] = field(default_factory=list)   # (URL, 본문 텍스트)
    failures: list[str] = field(default_factory=list)      # 'URL — 사유'
    unreadable: list[str] = field(default_factory=list)    # 받았지만 모델이 열지 못한 PDF 주소
    unused: list[str] = field(default_factory=list)        # PDF 를 먼저 찾아 열어 보지 않은 입력 URL


def input_urls(text: str) -> list[str]:
    """입력란의 URL 을 순서대로 모두 추출한다(중복 제거). 스킴 없는 주소, DOI, arXiv 번호만 적은 것도 한 줄에 하나면 받아 준다."""
    found = ES.find_urls(text)
    if not found:
        for line in (text or "").splitlines():
            line = line.strip()
            if re.fullmatch(r"(?:[\w-]+\.)+[a-z]{2,}(?:/\S*)?", line, re.I):
                found.append("https://" + line)
            elif m := re.fullmatch(r"(?:doi\s*:?\s*)?(10\.\d{4,9}/\S+)", line, re.I):
                found.append("https://doi.org/" + m.group(1).rstrip(".,;"))
            elif m := re.fullmatch(r"(?:arxiv\s*:?\s*)?(\d{4}\.\d{4,5}(?:v\d+)?)(?:\s*\[[\w.-]+\])?", line, re.I):
                found.append("https://arxiv.org/abs/" + m.group(1))
    return list(dict.fromkeys(found))[:MAX_URLS]


def to_pdf_url(url: str) -> str:
    """논문 소개 페이지 주소를 알려진 규칙으로 PDF 주소로 바꾼다(모르는 사이트는 그대로)."""
    rules = (
        (r"https?://(?:www\.|export\.)?arxiv\.org/(?:abs|html|pdf)/([\w.\-/]+?)(?:\.pdf)?/?(?:[?#].*)?",
         r"https://arxiv.org/pdf/\1"),
        (r"https?://(?:www\.)?alphaxiv\.org/(?:abs|overview)/([\w.\-/]+?)/?(?:[?#].*)?", r"https://arxiv.org/pdf/\1"),
        (r"https?://huggingface\.co/papers/(\d{4}\.\d{4,5}(?:v\d+)?)/?(?:[?#].*)?", r"https://arxiv.org/pdf/\1"),
        (r"https?://openreview\.net/(?:forum|pdf)\?(?:.*&)?id=([\w\-]+).*", r"https://openreview.net/pdf?id=\1"),
        (r"https?://(?:www\.)?aclanthology\.org/([\w.\-]+?)/?(?:[?#].*)?", None),
        # GitHub·Hugging Face 의 파일 보기 화면 → 파일
        (r"(https?://(?:www\.)?github\.com/[\w.-]+/[\w.-]+)/blob/([^?#]+\.pdf)(?:[?#].*)?", r"\1/raw/\2"),
        (r"(https?://(?:huggingface\.co|hf\.co)/[^?#]+)/blob/([^?#]+\.pdf)(?:[?#].*)?", r"\1/resolve/\2"),
        (r"https?://openaccess\.thecvf\.com/(.+)/html/(.+)\.html", r"https://openaccess.thecvf.com/\1/papers/\2.pdf"),
    )
    for pattern, repl in rules:
        m = re.fullmatch(pattern, url, re.I)
        if not m:
            continue
        if repl is None:  # ACL Anthology: 논문 ID 뒤에 .pdf
            pid = m.group(1)
            return f"https://aclanthology.org/{pid}.pdf" if re.search(r"\d", pid) and not pid.endswith(".pdf") else url
        return m.expand(repl)
    return url


class _PdfLinks(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.found: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "meta" and (a.get("name") or a.get("property") or "").lower() == "citation_pdf_url":
            self.found.append(a.get("content", ""))
        elif tag == "link" and "application/pdf" in a.get("type", "").lower():
            self.found.append(a.get("href", ""))


def pdf_links(html: str, base: str) -> list[str]:
    """학술 페이지가 색인용으로 명시한 PDF 주소. 본문 속 임의의 PDF 링크는 다른 논문일 수 있어 따라가지 않는다."""
    p = _PdfLinks()
    try:
        p.feed(html)
    except Exception:  # noqa: BLE001 - 깨진 HTML 도 가능한 만큼 사용
        pass
    return list(dict.fromkeys(urllib.parse.urljoin(base, u.strip()) for u in p.found if u.strip()))


def fetch_bytes(url: str) -> tuple[bytes, str]:
    """URL 을 내려받아 (본문 바이트, content-type) 을 반환. 실패 시 예외.

    일부 오픈액세스 서버는 기본 봇 UA 를 차단하므로 브라우저 유사 UA 를 사용한다.
    """
    ES._check_url(url)
    req = urllib.request.Request(url, headers={
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0 Safari/537.36 dataset-review-bot"
        ),
        "Accept": "application/pdf,text/html;q=0.9,*/*;q=0.8",
    })
    with ES.open_url(req, 60, 240) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        data = ES._read(resp, MAX_PDF_BYTES + 1, seconds=180)
    if len(data) > MAX_PDF_BYTES:
        raise RuntimeError(f"파일이 너무 큽니다(>{MAX_PDF_BYTES // (1024 * 1024)}MB)")
    return data, ctype


def looks_like_pdf(data: bytes, ctype: str = "") -> bool:
    """PDF 인지는 내용으로 판단한다. content-type 만 PDF 인 로그인·오류 화면(HTML)을 원문으로 착각하지 않게 한다."""
    return b"%PDF-" in data[:1024]


def fetch_again(url: str) -> tuple[bytes, str]:
    """fetch_bytes. 잠깐의 장애(연결 끊김·429·5xx)면 한 번 더 받는다. 거절(403)·없는 주소(404)와 이미 오래 기다린 시간 초과는 다시 하지 않는다."""
    try:
        return fetch_bytes(url)
    except (OSError, http.client.HTTPException) as exc:  # HTTPError·URLError 와 전송 끊김
        code = getattr(exc, "code", None)
        if code is not None and code != 429 and code < 500 or isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError):
            raise
        print(f"[diag] 논문 다운로드 재시도({code or type(exc).__name__}): {url[:120]}", file=sys.stderr)
        time.sleep(RETRY_WAIT)
        return fetch_bytes(url)


def is_locked(data: bytes) -> bool:
    """암호화된 PDF 인지. 복사·인쇄만 막은 파일도 해당하고 그런 파일은 읽을 수 있으므로, 실패했을 때 까닭을 설명하는 데만 쓴다."""
    return bool(re.search(rb"/Encrypt\s*(?:\d+\s+\d+\s+R|<<)", data))


def same_title(asked: str, found: str) -> bool | None:
    """요청한 제목과 원문의 제목이 같은 논문으로 보이는지. 언어가 다르거나 너무 짧아 견줄 수 없으면 None."""
    a, b = _norm_title(asked), _norm_title(found)
    if not a or not b:
        return None
    if a in b or b in a:
        return True
    words = lambda s: set(re.findall(r"[a-z0-9]{2,}", s)) - {"the", "of", "for", "and", "in", "on", "to", "with", "an", "is", "by", "from", "via"}  # noqa: E731
    x, y = words(a), words(b)
    if min(len(x), len(y)) < 3:
        return None
    return len(x & y) >= 0.5 * min(len(x), len(y))


def _norm_title(s: str) -> str:
    return re.sub(r"[\W_]+", " ", s or "").strip().casefold()


def arxiv_pdf_by_title(title: str) -> str:
    """제목이 정확히 같은 arXiv 논문의 PDF 주소(없으면 ''). 비슷한 제목은 다른 논문일 수 있어 쓰지 않는다."""
    want = _norm_title(title)
    if len(want.split()) < 4:  # 짧은 제목은 우연히 같을 수 있다
        return ""
    return next((to_pdf_url(p["url"]) for p in ES.find_papers(title, 5) if _norm_title(p["title"]) == want), "")


def _same_paper_key(url: str) -> str:
    return re.sub(r"(arxiv\.org/pdf/\d{4}\.\d{4,5})v\d+$", r"\1", to_pdf_url(url))


def collect(urls: list[str], attachments: list[str], title: str = "", unreadable: list[str] | None = None) -> PaperSource:
    """원문을 찾는다. 첨부 PDF → 입력 URL → 페이지가 안내하는 PDF → 같은 제목의 arXiv 논문 순서.

    unreadable: 이미 받아 보았지만 모델이 열지 못한 PDF. 건너뛰고 다음 후보를 찾는다.
    """
    out = PaperSource(unreadable=list(unreadable or []))
    out.failures += [f"{u} — 암호가 걸렸거나 손상된 PDF" for u in out.unreadable]
    deadline = time.monotonic() + MAX_SECONDS
    queue: list[tuple[str, str]] = [(u, "이슈 첨부") for u in attachments]
    queue += [(to_pdf_url(u), "URL") for u in urls]
    # PDF 주소로 바꾼 URL 이 막혀 있으면 원래 페이지라도 읽는다.
    queue += [(u, "URL") for u in urls if to_pdf_url(u) != u]
    seen: set[str] = set(out.unreadable)
    fetches = 0
    tried_title = False

    def finish() -> PaperSource:
        read = {_same_paper_key(u) for u in seen}
        out.unused = [u for u in urls if u not in seen and _same_paper_key(u) not in read] if out.pdf is not None else []
        return out

    while True:
        if not queue:
            if tried_title or not title:
                return finish()
            tried_title = True
            try:
                found = arxiv_pdf_by_title(title)
            except Exception as exc:  # noqa: BLE001 - 보조 경로 실패는 무시
                print(f"[diag] arXiv 제목 조회 실패({type(exc).__name__})", file=sys.stderr)
                found = ""
            if not found or found in seen:
                return finish()
            queue.append((found, "같은 제목의 arXiv 공개본"))
        url, via = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        fetches += 1
        if time.monotonic() > deadline:
            out.failures.append(f"{url} — 앞의 주소에서 시간을 다 써 열지 않음")
            return finish()
        if fetches > MAX_FETCHES:
            return finish()
        try:
            data, ctype = fetch_again(url)
        except Exception as exc:  # noqa: BLE001 - 다음 후보로 진행
            reason = f"HTTP {exc.code}" if getattr(exc, "code", None) else (str(exc)[:80] or type(exc).__name__)
            out.failures.append(f"{url} — {reason}")
            print(f"[diag] 논문 후보 다운로드 실패({reason}): {url[:120]}", file=sys.stderr)
            continue
        if looks_like_pdf(data, ctype):
            out.pdf, out.pdf_url, out.via = data, url, via
            return finish()
        if "html" not in ctype and b"<html" not in data[:4000].lower():
            out.failures.append(f"{url} — PDF 가 아닌 파일({ctype.split(';')[0] or '형식 불명'})")
            continue
        html = ES.decode(data[:4_000_000], ctype)
        queue[:0] = [(u, "논문 페이지에 안내된 PDF") for u in pdf_links(html, url)[:2]]
        text = ES.parse_html(html)["text"]
        if len(text) >= MIN_PAGE_TEXT:
            out.pages.append((url, text[:PAGE_TEXT_LIMIT]))
        else:
            out.failures.append(f"{url} — 페이지에서 읽을 본문이 거의 없음(로그인·동적 화면일 수 있음)")


def retrieved_urls(response) -> list[str]:
    """url_context 도구가 '성공적으로 읽었다'고 보고한 URL 목록(메타데이터가 없으면 읽지 않은 것이다)."""
    try:
        items = response.candidates[0].url_context_metadata.url_metadata or []
    except Exception:  # noqa: BLE001 - 도구를 쓰지 않은 응답
        return []
    return [str(getattr(m, "retrieved_url", "") or "") for m in items
            if "SUCCESS" in str(getattr(m, "url_retrieval_status", "") or "").upper()]
