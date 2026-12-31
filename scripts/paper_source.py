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

import json
import re
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser

import evidence_sources as ES

MAX_PDF_BYTES = 45 * 1024 * 1024
MAX_URLS = 6
MAX_FETCHES = 12             # 후보가 꼬리를 물어도 조회 횟수가 늘어나지 않게 하는 상한
PAGE_TEXT_LIMIT = 40_000     # 페이지 본문을 프롬프트에 넣는 상한(글자)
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


def input_urls(text: str) -> list[str]:
    """입력란의 URL 을 순서대로 모두 추출한다(중복 제거). 스킴 없이 적은 주소도 한 줄에 하나면 받아 준다."""
    found = [u.rstrip(").,;]") for u in re.findall(r"https?://[^\s<>\"']+", text or "")]
    if not found:
        for line in (text or "").splitlines():
            line = line.strip()
            if re.fullmatch(r"(?:[\w-]+\.)+[a-z]{2,}(?:/\S*)?", line, re.I):
                found.append("https://" + line)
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
    with urllib.request.build_opener(ES._SafeRedirect).open(req, timeout=60) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        data = resp.read(MAX_PDF_BYTES + 1)
    if len(data) > MAX_PDF_BYTES:
        raise RuntimeError(f"파일이 너무 큽니다(>{MAX_PDF_BYTES // (1024 * 1024)}MB)")
    return data, ctype


def looks_like_pdf(data: bytes, ctype: str = "") -> bool:
    """PDF 인지는 내용으로 판단한다. content-type 만 PDF 인 로그인·오류 화면(HTML)을 원문으로 착각하지 않게 한다."""
    return b"%PDF-" in data[:1024]


def _norm_title(s: str) -> str:
    return re.sub(r"[\W_]+", " ", s or "").strip().casefold()


def arxiv_pdf_by_title(title: str) -> str:
    """제목이 정확히 같은 arXiv 논문의 PDF 주소(없으면 ''). 비슷한 제목은 다른 논문일 수 있어 쓰지 않는다."""
    want = _norm_title(title)
    if len(want.split()) < 4:  # 짧은 제목은 우연히 같을 수 있다
        return ""
    plain = re.sub(r'["\\]', " ", title)
    query = urllib.parse.quote(f'ti:"{plain}"')
    status, _, xml_text = ES.http_get(f"https://export.arxiv.org/api/query?search_query={query}&max_results=5")
    if status == 200:
        found = [(e["title"], e["id"].replace("http://", "https://")) for e in ES._arxiv_entries(xml_text)]
    else:  # arXiv 는 공용 IP 의 호출이 많으면 429 로 거절한다 → 같은 arXiv 번호를 주는 Hugging Face 논문 검색으로 대신한다.
        status, _, text = ES.http_get("https://huggingface.co/api/papers/search?q=" + urllib.parse.quote(plain))
        rows = json.loads(text) if status == 200 else []
        papers = [r.get("paper") or {} for r in rows if isinstance(r, dict)]
        found = [(p.get("title") or "", f"https://arxiv.org/abs/{p.get('id')}") for p in papers]
    return next((to_pdf_url(url) for name, url in found if _norm_title(name) == want), "")


def collect(urls: list[str], attachments: list[str], title: str = "") -> PaperSource:
    """원문을 찾는다. 첨부 PDF → 입력 URL → 페이지가 안내하는 PDF → 같은 제목의 arXiv 논문 순서."""
    out = PaperSource()
    queue: list[tuple[str, str]] = [(u, "이슈 첨부") for u in attachments]
    queue += [(to_pdf_url(u), "URL") for u in urls]
    # PDF 주소로 바꾼 URL 이 막혀 있으면 원래 페이지라도 읽는다.
    queue += [(u, "URL") for u in urls if to_pdf_url(u) != u]
    seen: set[str] = set()
    fetches = 0
    tried_title = False
    while True:
        if not queue:
            if tried_title or not title:
                return out
            tried_title = True
            try:
                found = arxiv_pdf_by_title(title)
            except Exception as exc:  # noqa: BLE001 - 보조 경로 실패는 무시
                print(f"[diag] arXiv 제목 조회 실패({type(exc).__name__})", file=sys.stderr)
                found = ""
            if not found or found in seen:
                return out
            queue.append((found, "같은 제목의 arXiv 공개본"))
        url, via = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        fetches += 1
        if fetches > MAX_FETCHES:
            return out
        try:
            data, ctype = fetch_bytes(url)
        except Exception as exc:  # noqa: BLE001 - 다음 후보로 진행
            reason = f"HTTP {exc.code}" if getattr(exc, "code", None) else (str(exc)[:80] or type(exc).__name__)
            out.failures.append(f"{url} — {reason}")
            print(f"[diag] 논문 후보 다운로드 실패({reason}): {url[:120]}", file=sys.stderr)
            continue
        if looks_like_pdf(data, ctype):
            out.pdf, out.pdf_url, out.via = data, url, via
            return out
        if "html" not in ctype and b"<html" not in data[:4000].lower():
            out.failures.append(f"{url} — PDF 가 아닌 파일({ctype.split(';')[0] or '형식 불명'})")
            continue
        html = data[:4_000_000].decode("utf-8", errors="replace")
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
