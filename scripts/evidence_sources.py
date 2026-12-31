#!/usr/bin/env python3
"""1차 자료 직접 조회로 검토 '근거(evidence)'를 모은다 — Gemini 그라운딩·검색 API 없이, 무료·키 불필요.

배경
----
무료 Google AI Studio 키로는 Gemini 3.x 의 Google 검색 그라운딩을 쓸 수 없고(공식 가격표: Free tier "Not available"),
2.5 는 폐기 중이라, 검토가 '검색 없는 PLAIN 생성'으로 떨어지면 정확도가 크게 낮아진다. 그런데 데이터셋 법적 검토의
핵심 사실(라이선스·출처·개인정보 언급·논문)은 검색엔진이 아니라 **원천**(Hugging Face 카드, GitHub LICENSE,
arXiv, Zenodo, 데이터셋 홈페이지)에 직접 적혀 있다. 이 모듈은 요청에 담긴 URL(과 데이터셋 이름)로 그 원천들을
직접 읽어 (제목, URL, 내용 요약) 목록을 만들고, 검토 엔진이 이를 `[N]` 인용 근거로 사용한다.

안전
----
- 요청자가 넣은 URL 을 가져오므로 http/https 만 허용하고, 사설·루프백·링크로컬(클라우드 메타데이터 포함)·예약 주소는
  차단한다. 리다이렉트도 매 단계 재검증한다. 응답 크기·시간을 제한한다.
- 가져온 내용은 '신뢰할 수 없는 데이터'다(프롬프트 주입 가능). 엔진이 프롬프트에서 데이터 구역으로 구분한다.
- 실패한 원천은 건너뛰고(진단 로그만) 나머지로 계속한다. 키·토큰 값은 출력하지 않는다.
"""
from __future__ import annotations

import base64
import codecs
import contextlib
import html as htmllib
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
import xml.etree.ElementTree as ET
from html.parser import HTMLParser

UA = "dataset-review/1.0 (+https://github.com/aigovsensing/dataset-review)"
MAX_BYTES = 1_500_000        # 응답 본문 상한
TIMEOUT = 20
SNIPPET_MAX = 2800           # 근거 1건의 내용 상한(글자)
TOTAL_MAX = 30000            # 전체 근거 내용 상한(글자)
MAX_ITEMS = 14
MAX_SECONDS = 40             # 응답 하나를 받는 전체 시간 상한. TIMEOUT 은 '아무것도 오지 않는 시간'만 제한한다

Evidence = tuple[str, str, str]  # (제목, URL, 내용 요약)

# 쉼표로 이어 적은 두 주소는 나누고, 짝이 맞는 괄호(위키백과·DOI)와 '/' 바로 뒤의 한글 경로는 주소에 포함한다.
# 단 '/' 뒤가 조사뿐이면("https://example.com/에서") 주소가 아니라 문장이다.
_PARTICLE = r"(?:에서는|에서|에는|에도|에|으로|로|를|을|의|와|과|은|는|이|가|도|및|부터|까지)(?![\w%\-])"
URL_RE = re.compile(r"https?://(?:(?![,;]https?://)[A-Za-z0-9\-._~:/?#@!$&*+,;=%\[\]]|(?<!\])\((?!https?://)[^\s()가-힣]*\)"
                    rf"|(?<=/)(?!{_PARTICLE})[가-힣][\w%\-]*)+")
# 저장소 이름과 논문 번호에는 괄호가 없다. "…/datasets/a/b(CC-BY-4.0)" 의 괄호는 주소 뒤에 적은 설명이다. 저장소 안의 파일 이름("paper(1).pdf")은 그대로 둔다.
_NOTE_RE = re.compile(r"^(https?://(?:www\.|export\.)?(?:(?:huggingface\.co|hf\.co)/(?:datasets/)?[^/()]+/[^/()]+|github\.com/[^/()]+/[^/()]+"
                      r"|arxiv\.org/(?:abs|pdf|html)/[^/()]+)/?)\(.*", re.I)
KEYWORDS = (
    "license", "licence", "licensed", "terms of use", "terms and conditions", "copyright", "consent", "privacy",
    "personal", "pii", "biometric", "face", "ethic", "scrap", "crawl", "collected", "source", "citation",
    "라이선스", "저작권", "개인정보", "동의",
)


# ───────────────────────── 안전한 HTTP ─────────────────────────
def outage(failed: int, tried: int) -> int:
    """조회가 대부분 실패했으면 실패 건수, 아니면 0. 몇 건의 실패는 흔하므로 장애로 기록하지 않는다."""
    return failed if failed >= 10 and failed * 2 >= tried else 0


class NoSuchHost(ValueError):
    """도메인이 존재하지 않는다(DNS 장애로 확인하지 못한 것과 구분한다)."""


def _check_url(url: str) -> None:
    """http/https 와 공개 주소만 허용한다(SSRF 방지). 위반 시 ValueError."""
    p = urllib.parse.urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("허용되지 않는 URL 형식")
    if p.port not in (None, 80, 443):
        raise ValueError("허용되지 않는 포트")
    try:
        infos = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        kind = NoSuchHost if exc.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", None)) else ValueError
        raise kind("도메인 확인 실패") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.version == 6:  # IPv4 주소를 감싼 IPv6 는 안에 든 주소로 판단한다
            ip = ip.ipv4_mapped or (ipaddress.ip_address(int(ip) & 0xFFFFFFFF) if ip in _NAT64 else ip)
        if not ip.is_global or ip.is_reserved or ip.is_multicast or str(ip) == "168.63.129.16":  # 끝은 Azure 내부 주소(Actions 실행 환경)
            raise ValueError("내부/예약 주소는 조회하지 않는다")


_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_SSL = ssl.create_default_context()  # 요청마다 인증서 목록을 다시 읽지 않도록 함께 쓴다


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D401
        _check_url(newurl)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        # req.host 는 프록시를 거치면 프록시 주소가 되므로 주소에서 직접 읽는다
        if new is not None and urllib.parse.urlsplit(new.full_url).netloc.lower() != urllib.parse.urlsplit(req.full_url).netloc.lower():
            new.remove_header("Authorization")  # 다른 사이트로 옮겨 가면 토큰을 보내지 않는다
        return new


@contextlib.contextmanager
def open_url(request: urllib.request.Request, timeout: float, seconds: float):
    """응답을 연다. timeout 은 '아무것도 오지 않는 시간'만 재므로, 머리글을 조금씩 보내는 서버도 seconds 뒤에는 끊는다."""
    socks: list[socket.socket] = []
    expired = threading.Event()

    def connection(base):
        class Connection(base):
            def connect(self):
                super().connect()
                socks.append(self.sock)
                if expired.is_set():  # 연결하는 사이에 시간이 다 됐다. 이 연결은 cut() 이 끊지 못한다
                    raise TimeoutError("응답이 너무 느립니다")
        return Connection

    class Http(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(connection(http.client.HTTPConnection), req)

    class Https(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(connection(http.client.HTTPSConnection), req, context=_SSL)

    def cut() -> None:
        expired.set()
        for s in socks:
            with contextlib.suppress(OSError):
                socket.socket.shutdown(s, socket.SHUT_RDWR)

    timer = threading.Timer(seconds, cut)
    timer.daemon = True
    timer.start()
    try:
        with urllib.request.build_opener(_SafeRedirect, Http, Https).open(request, timeout=timeout) as response:
            yield response
    except (OSError, http.client.HTTPException) as exc:
        if expired.is_set() and not isinstance(exc, urllib.error.HTTPError):
            raise TimeoutError("응답이 너무 느립니다") from exc
        raise
    finally:
        timer.cancel()
    if expired.is_set():
        raise TimeoutError("응답이 너무 느립니다")


class Truncated(http.client.IncompleteRead):
    def __str__(self) -> str:
        return "전송이 중간에 끊겼습니다"


def _read(response, max_bytes: int, seconds: float = 0) -> bytes:
    """max_bytes 까지 읽는다. 조금씩 계속 보내는 서버에 붙잡히지 않도록 전체 시간도 제한한다."""
    deadline, raw = time.monotonic() + (seconds or MAX_SECONDS), bytearray()
    while len(raw) < max_bytes and (chunk := response.read1(min(65_536, max_bytes - len(raw)))):
        raw += chunk
        if time.monotonic() > deadline:
            raise TimeoutError("응답이 너무 느립니다")
    left = getattr(response, "length", None)
    if len(raw) < max_bytes and isinstance(left, int) and left > 0:  # 전송이 끊긴 문서를 전문으로 여기지 않는다
        raise Truncated(b"", left)
    return bytes(raw)


def decode(raw: bytes, ctype: str = "") -> str:
    """본문을 글자로 바꾼다. UTF-8 이 아니면 서버나 문서가 밝힌 인코딩(예: euc-kr)을 쓴다."""
    try:
        return codecs.getincrementaldecoder("utf-8")().decode(raw)  # 상한에서 글자 중간이 잘린 것은 오류가 아니다
    except UnicodeDecodeError:
        pass
    declared = re.search(r"charset=[\"']?([\w\-]+)", ctype, re.I) or re.search(rb"<meta[^>]{0,200}charset=[\"']?([\w\-]+)", raw[:4096], re.I)
    name = declared.group(1) if declared else "utf-8"
    name = (name.decode("ascii", "ignore") if isinstance(name, bytes) else name).lower()
    if name in ("euc-kr", "ks_c_5601-1987", "ksc5601"):
        name = "cp949"  # 웹에서 euc-kr 로 표시된 문서는 대개 확장 완성형까지 쓴다
    try:
        return raw.decode(name, errors="replace")
    except LookupError:
        return raw.decode("utf-8", errors="replace")


def http_get(url: str, headers: dict[str, str] | None = None, max_bytes: int = MAX_BYTES) -> tuple[int, str, str]:
    """(상태코드, content-type, 본문 텍스트). 네트워크 오류는 예외로 올린다."""
    _check_url(url)
    h = {"User-Agent": UA, "Accept": "*/*"}
    h.update(headers or {})
    try:
        with open_url(urllib.request.Request(url, headers=h), TIMEOUT, MAX_SECONDS) as r:
            raw = _read(r, max_bytes)
            if raw[:2] == b"\x1f\x8b":  # 요청하지 않아도 압축해 보내는 서버가 있다
                raw = zlib.decompressobj(31).decompress(raw, max_bytes)
            ctype = r.headers.get("Content-Type", "")
            return r.status, ctype, decode(raw, ctype)
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", "") if e.headers else "", ""


RETRY_WAIT = 2.0  # 초


_statuses: list[int] = []  # 지금 조회하는 주소에서 받은 응답 코드(collect_primary_evidence 가 주소마다 비운다)
missing_urls: set[str] = set()  # 요청에 적혔지만 존재하지 않는 주소


def get(url: str, headers: dict[str, str] | None = None, max_bytes: int = MAX_BYTES) -> tuple[int, str, str]:
    """http_get 과 같되, 잠깐의 거절(429·5xx)이나 끊김이면 한 번 더 시도한다. 근거 하나가 빠지면 검토가 달라지기 때문이다."""
    try:
        result = http_get(url, headers, max_bytes)
        if result[0] != 429 and result[0] < 500:
            _statuses.append(result[0])
            return result
    except (http.client.HTTPException, ConnectionError):
        pass
    time.sleep(RETRY_WAIT)
    result = http_get(url, headers, max_bytes)
    _statuses.append(result[0])
    return result


def _is_missing(kind: str, exc: Exception | None = None) -> bool:
    """방금 조회한 주소가 '막힌 것'이 아니라 '없는 것'인가. Hugging Face 는 없는(또는 비공개) 저장소에 401 로 답한다."""
    if exc is not None:
        reason = getattr(exc, "reason", exc)
        return isinstance(reason, socket.gaierror) and reason.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", socket.EAI_NONAME))
    return bool(_statuses) and (_statuses[0] in (404, 410) or kind == "hf" and _statuses[0] == 401)


# ───────────────────────── 텍스트 도우미 ─────────────────────────
def clean(text: str, limit: int = SNIPPET_MAX) -> str:
    """제어문자 제거 + 공백 정리 + 길이 제한(신뢰할 수 없는 입력의 최소 정화)."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", text or "")
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def strip_tags(s: str) -> str:
    return htmllib.unescape(re.sub(r"<[^>]+>", " ", s or ""))


_LICENSE_HEAD_RE = re.compile(
    r"^[ \t]*(?:#{1,6}|\*\*|<h[1-6][^>\n]{0,200}>)[^\n]{0,40}?(?:licen[cs]|terms of|라이[선센]스|이용 ?(?:약관|조건))[^\n]*", re.I | re.M)
_PEOPLE_HEAD_RE = re.compile(
    r"^[ \t]*(?:#{1,6}|\*\*|<h[1-6][^>\n]{0,200}>)[^\n]{0,40}?(?:personal|sensitive|privacy|source data|data collection|collection process|"
    r"개인 ?정보|민감 ?정보|수집)[^\n]*", re.I | re.M)
_LICENSE_RE = re.compile(r"licen[cs]e|terms of (?:use|service)|terms and conditions|라이[선센]스|이용 ?(?:약관|조건)|저작권|copyright", re.I)
_TERMS_RE = re.compile(
    r"\bCC[ -]?(?:BY|0)|creative commons|\bMIT\b|apache|\bBSD\b|\bGPL|\bODC|\bODbL|commercial|research (?:use|purpose)|redistribut|permission|"
    r"released under|licensed under|agree|비영리|상업|연구 ?목적|재배포|허락", re.I)
_KEYWORD_RE = re.compile("|".join(map(re.escape, KEYWORDS)), re.I)


def tidy_readme(text: str) -> str:
    """설명 글에서 내용이 없는 부분을 뺀다: 목차, 숨은 주석, 채우지 않은 양식("[More Information Needed]")."""
    closed = text.rfind("-->") + 3 if "-->" in text else 0  # 닫지 않은 "<!--" 때문에 뒤의 본문을 버리지 않는다
    text = re.sub(r"<!--.*?-->", " ", text[:closed], flags=re.S) + text[closed:]
    text = re.sub(r"^[ \t]*(?:[-*+]|\d{1,3}\.)[ \t]+\[[^\]\n]{1,200}\]\(#[^)\n]{0,200}\)[ \t]*$", "", text, flags=re.M)
    text = re.sub(r"^#{1,6}[ \t]*(?:Table of Contents|Contents|TOC|목차)[ \t:]*$", "", text, flags=re.I | re.M)
    text = re.sub(r"\[?(?:More Information Needed|Needs More Information)\]?(?:\([^)\n]{0,200}\))?", "", text, flags=re.I)
    return re.sub(r"^#{1,6}[^\n]*\n\s*(?=#{1,6}[ \t])", lambda m: m.group(0) if any(
        keep.search(m.group(0)) for keep in (_SECTION_KEEP_RE, _LICENSE_RE, _TERMS_RE)) else "", text, flags=re.M)


# 비어 있어도 남기는 제목: 큰 제목 바로 아래에 작은 제목이 오는 경우가 많고, 조건을 제목에 적기도 한다("### For research use only")
_SECTION_KEEP_RE = re.compile(r"^#{1,2}[ \t]|licen[cs]|personal|privacy|라이[선센]스|개인", re.I)


def keyword_windows(text: str, width: int = 240, max_windows: int = 6, limit: int = 2000, start: int = 0) -> str:
    """긴 문서의 start 뒤에서 핵심 문장만 뽑는다(앞부분은 따로 실린다). 문서 끝에 있기 쉬운 라이선스 절과 이용 조건을 먼저 담고, 남은 분량에 개인정보·출처를 담는다."""
    def around(m: re.Match) -> tuple[int, int]:
        return max(0, m.start() - width), min(len(text), m.end() + width)

    def windows():
        for m in _LICENSE_HEAD_RE.finditer(text):  # 제목 다음이 내용이다
            yield m.start(), min(len(text), m.end() + 2 * width)
        spans = [around(m) for _, m in zip(range(200), _LICENSE_RE.finditer(text))]
        score = [len({h.lower() for h in _TERMS_RE.findall(text[a:b])}) for a, b in spans]
        ranked = [spans[i] for i in sorted(range(len(spans)), key=lambda i: (-score[i], i))[:12]]
        yield from ranked[:2]
        for m in _PEOPLE_HEAD_RE.finditer(text):  # 개인정보·수집 방법을 적은 절
            yield m.start(), min(len(text), m.end() + 2 * width)
        yield from ranked[2:]
        yield from (around(m) for _, m in zip(range(200), _KEYWORD_RE.finditer(text)))

    merged: list[tuple[int, int]] = []
    for a, b in windows():
        a = max(a, start)
        if a >= b:
            continue
        rest = [(x, y) for x, y in merged if y < a or x > b]
        hit = [(x, y) for x, y in merged if not (y < a or x > b)]
        trial = sorted([*rest, (min([a, *(x for x, _ in hit)]), max([b, *(y for _, y in hit)]))])
        if len(trial) <= max_windows and sum(y - x for x, y in trial) + 3 * len(trial) <= limit:
            merged = trial
    return " … ".join(clean(text[a:b], limit) for a, b in merged)


class _Page(HTMLParser):
    """HTML 에서 제목·설명·JSON-LD·보이는 텍스트를 뽑는다."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.description = ""
        self.jsonld: list[str] = []
        self.text: list[str] = []
        self._skip = 0
        self._in_title = False
        self._in_ld = False
        self._ld_buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style", "noscript", "svg", "nav", "footer"):
            if tag == "script" and "ld+json" in (a.get("type") or ""):
                self._in_ld, self._ld_buf = True, []
            else:
                self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag == "meta" and (a.get("name") or a.get("property") or "").lower() in (
                "description", "og:description", "twitter:description") and not self.description:
            self.description = a.get("content") or ""

    def handle_endtag(self, tag):
        if tag == "script" and self._in_ld:
            self._in_ld = False
            self.jsonld.append("".join(self._ld_buf))
        elif tag in ("script", "style", "noscript", "svg", "nav", "footer") and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_ld:
            self._ld_buf.append(data)
        elif self._in_title:
            self.title += data
        elif not self._skip:
            self.text.append(data)


def parse_html(doc: str) -> dict:
    p = _Page()
    try:
        p.feed(doc)
    except Exception:  # noqa: BLE001 - 깨진 HTML 도 가능한 만큼 사용
        pass
    return {"title": clean(p.title, 200), "description": clean(p.description, 500),
            "jsonld": p.jsonld, "text": clean(" ".join(p.text), 400_000)}


def jsonld_facts(blocks: list[str]) -> str:
    """schema.org Dataset/CreativeWork JSON-LD 에서 라이선스 등 법적으로 중요한 필드만 뽑는다."""
    facts: list[str] = []

    def val(x):
        if isinstance(x, dict):
            return x.get("name") or x.get("@id") or x.get("url") or ""
        if isinstance(x, list):
            return ", ".join(str(val(i)) for i in x[:4])
        return str(x)

    def walk(node):
        if isinstance(node, list):
            for n in node:
                walk(n)
        elif isinstance(node, dict):
            if "@graph" in node:
                walk(node["@graph"])
            for key in ("name", "license", "creator", "author", "publisher", "isAccessibleForFree",
                        "datePublished", "citation", "sameAs"):
                if key in node and node[key]:
                    facts.append(f"{key}={clean(val(node[key]), 160)}")
    for b in blocks:
        try:
            walk(json.loads(b))
        except Exception:  # noqa: BLE001
            continue
    return "; ".join(dict.fromkeys(facts))[:900]


# ───────────────────────── 이름 비교 ─────────────────────────
CANDIDATE = "이름 검색 후보(공식 여부 미확인)"
MIN_RATIO = 0.6  # 이름이 이보다 덜 겹치면 파생·변형 데이터셋으로 본다(예: musique ↔ loft-rag-musique-128k)
_FILLER = ("datasets", "dataset", "data")
_DATASET_WORD_RE = re.compile(r"\b(?:data\s?-?sets?|benchmark(?:s|ing)?|corpus|corpora)\b|데이터셋|말뭉치", re.I)
_DATABASE_RE = re.compile(r"\bdatabases?\b", re.I)  # 논문·백과에서는 데이터셋을 뜻하지만 GitHub 에서는 대개 DB 도구다


def name_variants(name: str) -> list[str]:
    """검색에 쓸 이름들. 'P3M-10k - Privacy-…', 'DnR (Divide and Remaster)' 처럼 설명이 붙은 이름을 나눈다."""
    name = clean(name, 200)
    outside = clean(re.sub(r"[(\[（].*?[)\]）]", " ", name))
    parts = [name]
    for base in (outside, *re.findall(r"[(\[（](.*?)[)\]）]", name)):
        # 구분 기호 앞은 이름, 뒤는 대개 설명이다. 이름 안의 하이픈(예: Q-Bench)은 나누지 않는다.
        parts += [re.split(r"\s+[-–—|]\s+|\s*[:：]\s+", base)[0], base]
    out: list[str] = []
    for part in parts:
        part = part.strip(" -–—:|,/")
        if len(re.sub(r"[\W_]", "", part)) >= 3 and part.lower() not in [o.lower() for o in out]:
            out.append(part)
    return sorted(out, key=len)[:4]  # 짧은 이름일수록 검색에 잘 걸린다


def _norm(name: str) -> str:
    s = re.sub(r"[^a-z0-9]", "", name.lower())
    for word in _FILLER:
        if s.endswith(word) and len(s) > len(word) + 2:
            return s[: -len(word)]
    return s


def name_similarity(dataset: str, repo_id: str) -> float:
    """데이터셋 이름과 저장소 이름(소유자 제외)이 얼마나 같은가(0~1). 한쪽이 다른 쪽을 포함할 때만 0 보다 크다."""
    repo = _norm(repo_id.split("/", 1)[-1])
    best = 0.0
    for variant in {*name_variants(dataset), dataset.rsplit("/", 1)[-1]}:
        name = _norm(variant)
        if len(name) >= 3 and len(repo) >= 3 and (name in repo or repo in name):
            best = max(best, min(len(name), len(repo)) / max(len(name), len(repo)))
    return best


def _describes_dataset(text: str) -> bool:
    return bool(_DATASET_WORD_RE.search(text) or _DATABASE_RE.search(text))


def _title_mentions(name: str, title: str) -> bool:
    """논문 제목이 이 이름을 가리키는가. 흔한 낱말로 된 이름(예: Shift)은 'Shift: …' 꼴일 때만 인정한다."""
    distinctive = any(re.search(r"[A-Z].*[A-Z]|\d", word) for word in re.split(r"[\s\-]+", name))
    # 'MMLU-Pro', 'GSM8K-V' 는 MMLU, GSM8K 와 다른 데이터셋이다.
    pattern = rf"(?<![A-Za-z0-9])(?<![A-Za-z0-9][-+]){re.escape(name)}(?![A-Za-z0-9]|[-+][A-Za-z0-9]|\+)"
    if distinctive:
        return bool(re.search(pattern, title, re.I if len(name) >= 6 else 0))  # 짧은 약어는 대소문자까지 같아야 한다
    return bool(re.match(rf"{re.escape(name)}\s*[:：]", title, re.I))


# ───────────────────────── 원천별 조회 ─────────────────────────
def hf_api_url(repo_id: str) -> str:
    """메타데이터 주소. 기본 응답에는 파일 목록이 들어 있어 큰 저장소는 응답 상한을 넘으므로 필요한 항목만 요청한다."""
    fields = ("cardData", "tags", "gated", "author", "lastModified", "downloads", "description")
    return f"https://huggingface.co/api/datasets/{repo_id}?" + "&".join(f"expand[]={f}" for f in fields)


def cited_paper(tags: list[str], readme: str) -> str:
    """데이터셋 카드가 출처로 적은 논문의 arXiv 번호. 태그에는 본문에서 언급만 한 논문도 섞여 있어, 제목까지 적힌 첫 논문을 고른다."""
    flat = re.sub(r"\W+", "", readme.lower())
    for arxiv_id in [t[6:] for t in tags if re.fullmatch(r"arxiv:\d{4}\.\d{4,5}", t)][:5]:
        status, _, body = get(f"https://huggingface.co/api/papers/{arxiv_id}")
        title = re.sub(r"\W+", "", str(json.loads(body).get("title") or "").lower()) if status == 200 else ""
        if len(title) >= 10 and title in flat:
            return arxiv_id
    return ""


def license_text(repo_id: str, link: str, mark: str = "") -> list[Evidence]:
    """license=other 인 저장소가 가리키는 전용 약관의 원문."""
    page = f"https://huggingface.co/datasets/{repo_id}"
    url = link if re.match(r"https?://", link) else f"{page}/blob/main/{urllib.parse.quote(link.removeprefix('./').lstrip('/'))}"
    try:
        status, ctype, body = get(re.sub(r"^(https://huggingface\.co/.+?)/blob/", r"\1/raw/", url), max_bytes=400_000)
    except Exception as exc:  # noqa: BLE001 - 약관을 못 읽어도 카드는 근거로 쓴다
        print(f"[diag] 약관 조회 실패: {type(exc).__name__}", file=sys.stderr)
        return []
    if status != 200 or not re.search("text|html", ctype, re.I):
        return []
    text = parse_html(body)["text"] if "html" in ctype.lower() else body
    if len(clean(text)) < 40:
        return []
    return [(f"Hugging Face 저장소의 전용 약관{f' — {mark}' if mark else ''} · {repo_id}", url,
             clean(f"{clean(text, 900)} … {keyword_windows(text, limit=1000, start=900)}"))]


def hf_dataset(repo_id: str, with_readme: bool = True, candidate: bool = False, papers: list[str] | None = None) -> list[Evidence]:
    """papers 를 주면 카드가 인용한 논문의 arXiv 번호를 담아 준다."""
    page = f"https://huggingface.co/datasets/{repo_id}"
    status, _, body = get(hf_api_url(repo_id))
    if status != 200:
        return []
    d = json.loads(body)
    card = d.get("cardData") or {}
    tags = d.get("tags") or []
    pick = [t for t in tags if t.startswith(("license:", "task_categories:", "source_datasets:", "language:", "size_categories:"))]
    lic = card.get("license")
    facts = [
        f"license={lic if lic else '카드에 license 필드 없음(미명시)'}",
        f"gated={d.get('gated')}", f"author={d.get('author')}", f"lastModified={d.get('lastModified')}",
        f"downloads={d.get('downloads')}", f"tags={', '.join(pick[:12])}",
    ]
    if card.get("license_name") or card.get("license_link"):  # license=other 일 때 실제 이름과 약관 위치
        facts.append(f"license_name={card.get('license_name')}, license_link={card.get('license_link')}")
    if card.get("source_datasets"):
        facts.append(f"source_datasets={card.get('source_datasets')}")
    if card.get("pretty_name"):
        facts.append(f"pretty_name={card.get('pretty_name')}")
    desc = clean(strip_tags(d.get("description") or ""), 600)
    label = "Hugging Face 데이터셋 카드(메타데이터)" + (f" — {CANDIDATE}" if candidate else "")
    out: list[Evidence] = [(f"{label} · {repo_id}", page, clean("; ".join(facts) + (f" | 설명: {desc}" if desc else "")))]
    if "other" in str(lic) and card.get("license_link"):
        out += license_text(repo_id, str(card["license_link"]), CANDIDATE if candidate else "")
    if with_readme:
        s2, _, readme = get(f"https://huggingface.co/datasets/{repo_id}/raw/main/README.md", max_bytes=400_000)
        if s2 in (401, 403):  # 이용 신청이 필요한 저장소는 파일을 받을 수 없지만, 설명은 웹페이지에 공개돼 있다
            out += [(f"Hugging Face 데이터셋 페이지 발췌(이용 신청 필요){f' — {CANDIDATE}' if candidate else ''} · {repo_id}", page + "#readme", text)
                    for _, _, text in generic_page(page)]
        if s2 == 200 and readme:
            body_text = tidy_readme(re.sub(r"^---.*?---\s*", "", readme, count=1, flags=re.S))
            snippet = clean(body_text, 700) + " … " + keyword_windows(body_text, start=700)
            mark = f" — {CANDIDATE}" if candidate else ""
            if len(clean(body_text)) >= 40:  # 설명이 비어 있는 카드도 많다
                out.append((f"Hugging Face 데이터셋 카드(README 발췌){mark} · {repo_id}", page + "#readme", clean(snippet)))
            if papers is not None and not papers:
                try:
                    papers += [found] if (found := cited_paper(tags, body_text)) else []
                except Exception as exc:  # noqa: BLE001 - 논문을 못 찾아도 카드는 근거로 쓴다
                    print(f"[diag] 카드의 논문 확인 실패: {type(exc).__name__}", file=sys.stderr)
    return out


def _search_json(url: str, headers: dict[str, str] | None = None):
    """검색 API 응답. 거절되면(호출 한도 등) 이유를 로그에 남기고 None."""
    status, _, body = http_get(url, headers)  # 호출 한도를 아끼려고 다시 시도하지 않는다
    if status == 200:
        return json.loads(body)
    print(f"[diag] 검색 거절 HTTP {status}: {urllib.parse.urlparse(url).netloc}", file=sys.stderr)
    return None


def _rank(name: str, found: dict[str, int], min_ratio: float) -> list[str]:
    """이름이 충분히 비슷한 저장소만, 비슷한 순서(같으면 많이 쓰이는 순서)로 고른다."""
    scored = [(name_similarity(name, rid), count, rid) for rid, count in found.items()]
    return [rid for ratio, _, rid in sorted(scored, key=lambda x: (-x[0], -x[1], x[2])) if ratio >= min_ratio]


def hf_search(name: str, limit: int = 2, papers: list[str] | None = None) -> list[Evidence]:
    """이름으로 찾은 Hugging Face 데이터셋 카드. 소유자 이름만 같은 저장소는 제외한다."""
    found: dict[str, int] = {}
    for variant in name_variants(name):
        query = urllib.parse.urlencode({"search": variant, "limit": 20, "sort": "downloads", "direction": -1})
        rows = _search_json(f"https://huggingface.co/api/datasets?{query}") or []
        found.update({d["id"]: d.get("downloads") or 0 for d in rows if d.get("id")})
    out: list[Evidence] = []
    for i, rid in enumerate(_rank(name, found, MIN_RATIO)[:limit]):
        out += hf_dataset(rid, with_readme=i == 0, candidate=True, papers=papers)
    return out


def _github_headers() -> dict[str, str]:
    token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()
    hdr = {"Accept": "application/vnd.github+json"}
    if token:
        hdr["Authorization"] = f"Bearer {token}"
    return hdr


def github_search(name: str) -> list[Evidence]:
    """이름이 거의 같고 설명에 데이터셋·벤치마크라고 적힌 GitHub 저장소 1곳(이름만 같은 도구를 거르기 위해서다)."""
    found: dict[str, int] = {}
    for variant in name_variants(name)[:2]:
        query = urllib.parse.urlencode({"q": f'"{variant}" in:name', "per_page": 10})
        rows = (_search_json(f"https://api.github.com/search/repositories?{query}", _github_headers()) or {}).get("items") or []
        found.update({r["full_name"]: r.get("stargazers_count") or 0 for r in rows if not r.get("fork")
                      and _DATASET_WORD_RE.search(f"{r.get('description') or ''} {' '.join(r.get('topics') or [])}")})
    for full in _rank(name, found, 0.9)[:1]:
        return [(f"{title.split(' · ')[0]} — {CANDIDATE} · {full}", url, text)
                for title, url, text in github_repo(*full.split("/", 1))]
    return []


def github_repo(owner: str, repo: str) -> list[Evidence]:
    hdr = _github_headers()
    base = f"https://api.github.com/repos/{owner}/{repo}"
    status, _, body = get(base, hdr)
    if status != 200:
        return []
    d = json.loads(body)
    lic = d.get("license") or {}
    facts = [
        f"license={lic.get('spdx_id') or lic.get('name') or '저장소에 LICENSE 미감지'}",
        f"archived={d.get('archived')}", f"fork={d.get('fork')}", f"pushed_at={d.get('pushed_at')}",
        f"stars={d.get('stargazers_count')}", f"topics={', '.join((d.get('topics') or [])[:8])}",
    ]
    if d.get("description"):
        facts.append(f"설명: {clean(d['description'], 240)}")
    url = d.get("html_url") or f"https://github.com/{owner}/{repo}"
    out: list[Evidence] = [(f"GitHub 저장소 메타데이터 · {owner}/{repo}", url, clean("; ".join(facts)))]
    s2, _, lb = get(f"{base}/license", hdr)
    if s2 == 200:
        j = json.loads(lb)
        try:
            text = base64.b64decode(j.get("content", "")).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            text = ""
        if text:
            out.append((f"GitHub LICENSE 파일 · {owner}/{repo}", j.get("html_url") or url, clean(text, 1200)))
    s3, _, rb = get(f"{base}/readme", hdr)
    if s3 == 200:
        j = json.loads(rb)
        try:
            readme = tidy_readme(base64.b64decode(j.get("content", "")).decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001
            readme = ""
        if readme:
            out.append((f"GitHub README 발췌 · {owner}/{repo}", j.get("html_url") or url,
                        clean(clean(readme, 600) + " … " + keyword_windows(readme, start=600))))
    return out


def _arxiv_entries(xml_text: str) -> list[dict]:
    if "<!ENTITY" in xml_text:  # 엔티티 확장 공격 방지
        return []
    ns = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        return []
    out = []
    for e in root.findall("a:entry", ns):
        g = lambda tag: (e.findtext(tag, default="", namespaces=ns) or "").strip()  # noqa: E731
        out.append({
            "id": g("a:id"), "title": clean(g("a:title"), 240), "summary": clean(g("a:summary"), 900),
            "published": g("a:published")[:10], "comment": clean(g("x:comment"), 200),
            "journal": clean(g("x:journal_ref"), 200),
            "authors": ", ".join((a.findtext("a:name", default="", namespaces=ns) or "") for a in e.findall("a:author", ns)[:6]),
        })
    return out


# 논문 본문에서 찾을 내용. 항목마다 점수가 높은 단락을 골라 초록에 없는 사실(수집 방법·동의·이용 조건)을 근거로 준다.
_TOPICS = (
    ("이용 조건", re.compile(
        r"licen[sc]e[ds]?\b|terms of (?:use|service)|copyright|fair use|\b(?:non-?)?commercial (?:use|purpose)|redistribut|\bCC[ -]BY|Creative Commons|"
        r"\bApache\b|publicly (?:available|release)|research (?:use|purposes) only", re.I)),
    ("개인정보·윤리", re.compile(
        r"\bconsent|privacy|personal(?:ly)? (?:information|data|identif)|anonymi[sz]|de-?identif|\bPII\b|\bIRB\b|institutional review|"
        r"ethic(?:s|al) (?:review|approv|statement|committee|consideration|concern)|human subjects|biometric|sensitive (?:information|data|content)|"
        r"(?:blur\w*|identifiable) (?:\w+ )?faces?|faces? (?:\w+ )?blur", re.I)),
    ("수집·생성 방법", re.compile(
        r"crawl|scrap(?:e|ed|ing)\b|\b(?:we|were|was|is|are) (?:\w+ )?(?:collect|gather|sourced?\b|download|curat|recruit)|data collection|"
        r"annotators?\b|annotated by|crowd-?(?:sourc|work)|Mechanical Turk|(?:generated|written|created|translated) (?:by|using|with)\b|"
        r"Common Crawl|synthetic(?:ally)? (?:data|generat)", re.I)),
)
_USEFUL_HEAD_RE = re.compile(r"data ?set|collect|construct|curat|annotat|source|licen|ethic|privacy|consent|release|availab|limitation|impact", re.I)
_OTHER_HEAD_RE = re.compile(r"related work|background|result|conclusion|acknowledg", re.I)


class _Paper(HTMLParser):
    """arXiv 본문 HTML 을 (절 제목, 단락) 으로 나눈다. 참고문헌·메뉴는 빼고, 수식은 단순한 숫자만 남긴다."""

    BLOCKS = {"p", "figcaption", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, str]] = []
        self._heading, self._tag, self._buf = "", "", []
        self._skip = ""       # 건너뛰는 중인 태그 이름
        self._depth = 0

    def handle_starttag(self, tag, attrs):
        if self._skip:
            self._depth += tag == self._skip
            return
        a = dict(attrs)
        if tag in ("script", "style", "nav", "math") or (tag == "section" and "ltx_bibliography" in (a.get("class") or "")):
            self._skip, self._depth = tag, 1
            alt = a.get("alttext") or ""
            if tag == "math" and "\\" not in alt:
                self._buf.append(f" {alt} ")
        elif tag in self.BLOCKS:
            self._flush()
            self._tag = tag

    def handle_endtag(self, tag):
        if self._skip:
            self._depth -= tag == self._skip
            if not self._depth:
                self._skip = ""
        elif tag == self._tag:
            self._flush()

    def handle_data(self, data):
        if self._tag and not self._skip:
            self._buf.append(data)

    def _flush(self) -> None:
        text, tag = "".join(self._buf), self._tag
        self._tag, self._buf = "", []
        # 인용 번호 "[ 12 , 3 ]" 와 각주 표시 "2 2 2" 는 내용이 아니다.
        text = re.sub(r"\[ ?\d+(?: ?[,–-] ?\d+)* ?\]|\b(\d+) \1 \1\b", "", clean(text, 4000))
        text = re.sub(r"\s+([.,;:)])", r"\1", clean(text))
        if tag.startswith("h"):
            self._heading = text[:80]
        elif len(text) >= 60:
            self.blocks.append((self._heading, text))


def paper_passages(page: str, name: str = "", limit: int = SNIPPET_MAX) -> str:
    """arXiv 본문 HTML 에서 주제별로 관련이 큰 단락을 원문 그대로 뽑는다(참고문헌 제외)."""
    parser = _Paper()
    try:
        parser.feed(page)
    except Exception:  # noqa: BLE001 - 깨진 HTML 도 읽은 만큼 사용
        pass
    blocks = parser.blocks
    picked: dict[int, list[str]] = {}
    room = 0
    for label, pattern in _TOPICS:
        scored = []
        for i, (head, text) in enumerate(blocks):
            hits = {m.group(0).lower() for m in pattern.finditer(text)}
            if hits:
                own = bool(name) and name.lower() in text.lower()
                score = 2 * len(hits) + 2 * bool(_USEFUL_HEAD_RE.search(head)) - 3 * bool(_OTHER_HEAD_RE.search(head)) + own
                scored.append((-score - bool(re.search(r"\b(?:we|our)\b", text, re.I)), i))
        room += limit // len(_TOPICS) - 60  # 앞 주제에서 남은 분량은 다음 주제가 쓴다(마지막이 수집 방법)
        for _, i in sorted(scored)[:4]:
            if room < 120:
                break
            if i in picked:
                picked[i][0] += f", {label}"
                continue
            head, text = blocks[i]
            first = pattern.search(text).start()
            # 문장 중간에서 자르지 않도록 앞 문장의 끝부터 시작한다.
            size = min(room, 550)
            start = 0
            if first >= min(200, size // 3):  # 찾은 표현이 발췌 안에 들어오도록 앞부분은 발췌 길이의 절반까지만 둔다
                floor = max(first - min(300, size // 2), 0)
                stop = text.rfind(". ", floor, max(first - 60, floor))
                start = stop + 2 if stop >= 0 else floor and (text.find(" ", floor, first) + 1 or floor)
            piece = text[start:start + size]
            room -= len(piece)
            picked[i] = [label, f"{'… ' if start else ''}{piece}{' …' if start + len(piece) < len(text) else ''}"]
    return clean(" ".join(f"[{label} | {blocks[i][0] or '본문'}] {piece}" for i, (label, piece) in sorted(picked.items())), limit)


def paper_body(arxiv_id: str, title: str, name: str = "", mark: str = "") -> list[Evidence]:
    """논문 본문 발췌(있을 때만). 초록만으로는 수집 방법과 개인정보 서술을 알 수 없다."""
    url = f"https://arxiv.org/html/{arxiv_id}"
    try:
        status, _, page = get(url, max_bytes=3_000_000)
    except Exception as exc:  # noqa: BLE001 - 본문이 없어도 초록은 근거로 쓴다
        print(f"[diag] arXiv 본문 조회 실패: {type(exc).__name__}", file=sys.stderr)
        return []
    found = paper_passages(page, name) if status == 200 else ""
    return [(f"arXiv 논문 본문 발췌{mark} · {title}", url, found)] if found else []


def _arxiv_abs(page: str) -> dict:
    """초록 페이지의 색인용 정보. API 가 요청을 거절해도(공용 IP 는 429 가 잦다) 논문 근거를 잃지 않게 한다."""
    def metas(key: str) -> list[str]:
        return [htmllib.unescape(v) for v in re.findall(rf'name="citation_{key}" content="(.*?)"', page, re.S)]
    comment = re.search(r'class="tablecell comments[^>]*>(.*?)</td>', page, re.S)
    journal = re.search(r'class="tablecell jref[^>]*>(.*?)</td>', page, re.S)
    return {"title": clean(" ".join(metas("title")[:1]), 240), "summary": clean(" ".join(metas("abstract")[:1]), 900),
            "published": " ".join(metas("date")[:1]).replace("/", "-"), "authors": "; ".join(metas("author")[:6]),
            "comment": clean(strip_tags(comment.group(1)), 200) if comment else "",
            "journal": clean(strip_tags(journal.group(1)), 200) if journal else ""}


def arxiv_paper(arxiv_id: str, name: str = "", mark: str = "") -> list[Evidence]:
    status, _, page = get(f"https://arxiv.org/abs/{arxiv_id}", max_bytes=300_000)
    m = (re.search(r'abs-license"[^>]*>\s*<a[^>]*?href="([^"]+)"', page)
         or re.search(r'href="(https?://(?!info\.arxiv)[^"]*(?:licenses?|publicdomain)/[^"]*)"', page)) if status == 200 else None
    lic = m.group(1) if m else ""
    e = _arxiv_abs(page) if status == 200 else {}
    if not e.get("title"):
        status, _, xml_text = get(f"https://export.arxiv.org/api/query?id_list={urllib.parse.quote(arxiv_id)}")
        entries = _arxiv_entries(xml_text) if status == 200 else []
        if not entries or not entries[0]["title"]:
            return []
        e = entries[0]
    facts = f"저자: {e['authors']}; 게재일: {e['published']}; 논문 라이선스: {lic or '확인 불가'}"
    if e["journal"]:
        facts += f"; 게재지: {e['journal']}"
    if e["comment"]:
        facts += f"; 저자 코멘트: {e['comment']}"
    return [(f"arXiv 논문{mark} · {e['title']}", f"https://arxiv.org/abs/{arxiv_id}", clean(f"{facts} | 초록: {e['summary']}")),
            *paper_body(arxiv_id, e["title"], name, mark)]


def find_papers(phrase: str, limit: int = 10) -> list[dict]:
    """제목에 phrase 가 들어간 논문. arXiv 가 거절하면(공용 IP 는 429 가 잦다) Hugging Face 논문 검색으로 대신한다."""
    plain = re.sub(r'["\\]', " ", phrase)
    query = urllib.parse.quote(f'ti:"{plain}"')
    try:
        status, _, text = http_get(f"https://export.arxiv.org/api/query?search_query={query}&max_results={limit}")
    except Exception as exc:  # noqa: BLE001 - 시간 초과 등도 대체 경로로 넘긴다
        print(f"[diag] arXiv 검색 실패({type(exc).__name__}) → 대체 검색", file=sys.stderr)
        status, text = 0, ""
    if status == 200:
        return [{**e, "url": e["id"].replace("http://", "https://")} for e in _arxiv_entries(text) if e["title"]]
    rows = _search_json("https://huggingface.co/api/papers/search?q=" + urllib.parse.quote(plain)) or []
    papers = [r.get("paper") or {} for r in rows if isinstance(r, dict)]
    return [{"title": clean(p["title"], 240), "summary": clean(p.get("summary") or "", 900),
             "published": (p.get("publishedAt") or "")[:10], "url": f"https://arxiv.org/abs/{p['id']}",
             "authors": ", ".join(str(a.get("name") or "") for a in (p.get("authors") or [])[:6])}
            for p in papers if p.get("title") and p.get("id")]


def arxiv_search(name: str, limit: int = 2) -> list[Evidence]:
    """데이터셋을 소개한 논문으로 보이는 것만 돌려준다(제목에 이름이 있고, 제목·초록에 데이터셋·벤치마크라고 적힘)."""
    out: list[Evidence] = []
    for variant in name_variants(name)[:3]:
        hits = [p for p in find_papers(variant) if _title_mentions(variant, p["title"])
                and _describes_dataset(f"{p['title']} {p['summary']}")]
        # '이름: 설명' 꼴이 데이터셋을 처음 소개한 논문일 가능성이 가장 크다. 그다음은 먼저 나온 논문.
        hits.sort(key=lambda p: (not p["title"].lower().startswith(variant.lower()), p["published"]))
        for p in hits:
            if len(out) < limit and all(p["url"] != e[1] for e in out):
                out.append((f"arXiv 논문 — {CANDIDATE} · {p['title']}", p["url"],
                            clean(f"저자: {p['authors']}; 게재일: {p['published']} | 초록: {p['summary']}")))
        if out:
            break
    if out:
        # 가장 유력한 논문 한 편은 본문도 읽는다. 두 번째 후보는 초록만 둔다(근거 분량과 요청 수 제한).
        arxiv_id = re.sub(r"v\d+$", "", out[0][1].split("/abs/")[-1])
        out[1:1] = paper_body(arxiv_id, out[0][0].split(" · ", 1)[1], name, f" — {CANDIDATE}")
    # 제목이 '이름: … 데이터셋' 이면 바로 그 논문이므로, 이름만 같은 다른 논문은 붙이지 않는다.
    if out and _DATASET_WORD_RE.search(out[0][0]) and re.search(rf"· {re.escape(variant)}\s*:", out[0][0], re.I):
        return [e for e in out if e[1] == out[0][1] or "/html/" in e[1]]
    return out


def zenodo_record(rec_id: str) -> list[Evidence]:
    status, _, body = get(f"https://zenodo.org/api/records/{rec_id}")
    if status != 200:
        return []
    d = json.loads(body)
    md = d.get("metadata") or {}
    lic = (md.get("license") or {}).get("id") or (md.get("license") or {}).get("title") or "미명시"
    creators = ", ".join(c.get("name", "") for c in (md.get("creators") or [])[:5])
    facts = (f"license={lic}; access_right={md.get('access_right')}; publication_date={md.get('publication_date')}; "
             f"creators={creators}; doi={d.get('doi') or md.get('doi')}")
    desc = clean(strip_tags(md.get("description") or ""), 800)
    return [(f"Zenodo 레코드 · {clean(md.get('title') or rec_id, 160)}", f"https://zenodo.org/records/{rec_id}",
             clean(f"{facts} | 설명: {desc}"))]


def datacite_doi(doi: str) -> list[Evidence]:
    """데이터 저장소가 DOI 를 등록하며 공개한 정보(DataCite). 이용 조건이 함께 적혀 있다."""
    status, _, body = get(f"https://api.datacite.org/dois/{urllib.parse.quote(doi)}")
    if status != 200:
        return []
    a = (json.loads(body).get("data") or {}).get("attributes") or {}
    title = clean(" ".join(t.get("title") or "" for t in (a.get("titles") or [])[:1]) or doi, 200)
    rights = "; ".join(dict.fromkeys(" ".join(filter(None, (r.get("rights"), r.get("rightsUri")))) for r in (a.get("rightsList") or [])[:4]))
    facts = (f"license={rights or '미명시'}; publisher={a.get('publisher')}; type={(a.get('types') or {}).get('resourceTypeGeneral')}; "
             f"year={a.get('publicationYear')}; creators={', '.join(c.get('name') or '' for c in (a.get('creators') or [])[:5])}")
    about = " ".join(strip_tags(d.get("description") or "") for d in (a.get("descriptions") or [])[:3])
    text = clean(about, 700) + (f" … {kw}" if (kw := keyword_windows(about, limit=1200, start=700)) else "")
    return [(f"DataCite DOI 메타데이터 · {title}", f"https://doi.org/{doi}", clean(facts + (f" | 설명: {text}" if text else "")))]


def crossref_doi(doi: str) -> list[Evidence]:
    status, _, body = get(f"https://api.crossref.org/works/{urllib.parse.quote(doi)}")
    if status == 404:  # 논문이 아니라 데이터셋의 DOI
        return datacite_doi(doi)
    if status != 200:
        return []
    m = json.loads(body).get("message") or {}
    lic = "; ".join(l.get("URL", "") for l in (m.get("license") or [])[:3]) or "미명시"
    title = clean(" ".join(m.get("title") or [doi]), 200)
    year = ((m.get("issued") or {}).get("date-parts") or [[None]])[0][0]
    return [(f"Crossref DOI 메타데이터 · {title}", f"https://doi.org/{doi}",
             clean(f"publisher={m.get('publisher')}; type={m.get('type')}; year={year}; license={lic}"))]


# 문장(여덟 낱말 이상이 이어진 뒤 마침표)이나 이용 조건을 가리키는 말. 메뉴와 "Loading..." 만 있는 화면에는 없다.
_SENTENCE_RE = re.compile(r"(?:[\w’'\-,()\"“”]{1,40} ){7}[\w’'\-,()\"“”]{1,40}[.!?]|[가-힣]{1,20}[다요][.!?]|[\u3040-\u30ff\u4e00-\u9fff]{8}[^。\n]{0,200}。")
# 서비스를 끝내고 이름이 비슷한 다른 자료로 넘겨 버리는 곳(예: COCO → 남이 올린 COCO-AB)
_CLOSED_SITES = ("paperswithcode.com",)


_REFRESH_RE = re.compile(r"""<meta[^>]{0,80}http-equiv\s*=\s*["']?refresh[^>]{0,80}?url\s*=\s*['"]?([^"'>\s]{1,500})""", re.I)
_FRAME_RE = re.compile(r"""<frame\s[^>]{0,200}?src\s*=\s*["']?([^"'>\s]{1,500})""", re.I)


def moved_page(url: str, body: str) -> list[Evidence]:
    """내용 없이 새 주소로 안내하거나(refresh) 틀만 있는(frame) 페이지: 안내한 곳을 읽는다. 근거의 주소는 요청한 것으로 둔다."""
    targets = [m.group(1) for m in (_REFRESH_RE.search(body[:20_000]),) if m] or _FRAME_RE.findall(body[:20_000])[:3]
    best: list[Evidence] = []
    for target in targets:
        target = urllib.parse.urljoin(url, htmllib.unescape(target))
        if not target.startswith(("http://", "https://")) or target.split("#")[0] == url.split("#")[0]:
            continue
        kind, args = classify_url(target)
        found = _fetch(kind, args) if kind != "generic" else generic_page(target, follow=False)
        if found and (not best or len(found[0][2]) > len(best[0][2])):
            best = found
    return [(best[0][0], url, best[0][2]), *best[1:]] if best else []


def generic_page(url: str, follow: bool = True) -> list[Evidence]:
    if (urllib.parse.urlparse(url).hostname or "").lower().removeprefix("www.") in _CLOSED_SITES:
        return []
    # ACL Anthology 의 PDF 주소는 초록이 적힌 같은 논문의 소개 페이지로 읽는다
    status, ctype, body = get(re.sub(r"^(https?://aclanthology\.org/[\w.-]+?)(?:v\d+)?\.pdf$", r"\1/", url))
    if status != 200 or not body:
        return []
    if "html" not in ctype.lower() and "<html" not in body[:2000].lower():
        return [(f"웹 문서 · {urllib.parse.urlparse(url).netloc}", url, clean(body, 1500))] if "text" in ctype.lower() else []
    pg = parse_html(body)
    parts = []
    if pg["description"]:
        parts.append(f"설명: {pg['description']}")
    ld = jsonld_facts(pg["jsonld"])
    if ld:
        parts.append(f"구조화 메타데이터(JSON-LD): {ld}")
    if not parts and not _SENTENCE_RE.search(pg["text"][:200_000]) and not _TERMS_RE.search(pg["text"]):
        return moved_page(url, body) if follow else []  # 내용을 스크립트로 그리는 화면. 읽은 것으로 치면 다른 자료를 더 찾지 않게 된다
    room = SNIPPET_MAX - sum(map(len, parts)) - min(len(pg["text"]), 500) - 60  # 뒤에 붙는 핵심 문장이 잘리지 않게
    kw = keyword_windows(pg["text"], limit=min(room, 2000), start=500)
    parts.append(f"본문 발췌: {clean(pg['text'], 500)}" + (f" … 핵심 문장: {kw}" if kw else ""))
    return [(f"웹 문서 · {pg['title'] or urllib.parse.urlparse(url).netloc}", url, clean(" | ".join(parts)))]


def wikipedia_summary(name: str) -> list[Evidence]:
    """이름이 같은 영문 위키백과 문서. 데이터셋 문서가 아니면(같은 이름의 인물·낱말 등) 쓰지 않는다."""
    for variant in name_variants(name)[:3]:
        title = urllib.parse.quote(variant.replace(" ", "_"), safe="")
        status, _, body = get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{title}")
        if status != 200:
            continue
        d = json.loads(body)
        extract = d.get("extract") or ""
        if d.get("type") != "disambiguation" and _describes_dataset(extract):
            return [(f"Wikipedia · {d.get('title')}", (d.get("content_urls") or {}).get("desktop", {}).get("page", ""),
                     clean(extract, 900))]
    return []


# ───────────────────────── URL 분류 · 수집 ─────────────────────────
def classify_url(url: str) -> tuple[str, tuple]:
    try:
        p = urllib.parse.urlparse(url)
    except ValueError:  # "https://[미정]/terms" 처럼 주소가 아닌 글. 조회 단계에서 걸러진다
        return "generic", (url,)
    host, parts = (p.hostname or "").lower(), [x for x in p.path.split("/") if x]
    host = "huggingface.co" if host == "hf.co" else host
    if host in ("huggingface.co", "www.huggingface.co") and len(parts) >= 3 and parts[0] == "datasets":
        return "hf", (f"{parts[1]}/{parts[2]}",)
    if host in ("huggingface.co", "www.huggingface.co") and len(parts) == 2 and parts[0] == "datasets":
        return "hf", (parts[1],)
    if host in ("github.com", "www.github.com") and len(parts) >= 2:
        return "github", (parts[0], re.sub(r"\.git$", "", parts[1]))
    if host in ("arxiv.org", "www.arxiv.org", "export.arxiv.org") and len(parts) >= 2 and parts[0] in ("abs", "pdf", "html"):
        return "arxiv", (re.sub(r"(\.pdf|v\d+)$", "", "/".join(parts[1:]).removesuffix(".pdf")),)
    if host == "zenodo.org" and len(parts) >= 2 and parts[0] in ("records", "record"):
        return "zenodo", (parts[1],)
    if host == "huggingface.co" and len(parts) == 2 and parts[0] == "papers" and re.fullmatch(r"\d{4}\.\d{4,5}", parts[1]):
        return "arxiv", (parts[1],)
    if host in ("doi.org", "dx.doi.org", "www.doi.org") and parts:
        # 이 두 곳의 DOI 는 Crossref 에 없고, 원래 자료에 라이선스가 적혀 있다
        if m := re.fullmatch(r"10\.5281/zenodo\.(\d+)", "/".join(parts), re.I):
            return "zenodo", (m.group(1),)
        if m := re.fullmatch(r"10\.48550/arxiv\.(\d{4}\.\d{4,5})(?:v\d+)?", "/".join(parts), re.I):
            return "arxiv", (m.group(1),)
        return "doi", ("/".join(parts),)
    return "generic", (url,)


def find_urls(text: str) -> list[str]:
    """글에 적힌 주소들(중복 제거). 문장 부호는 떼고 한글 경로는 조회할 수 있는 꼴로 바꾼다."""
    text = re.sub(r"(?<=\.pdf)(?=https?://)", " ", text or "")  # 구분 없이 이어 붙인 두 주소
    urls = (_NOTE_RE.sub(r"\1", u).rstrip(".,;:]'\"") for u in URL_RE.findall(text or ""))
    return list(dict.fromkeys(urllib.parse.quote(u, safe="%/:?#[]@!$&'()*+,;=~") for u in urls))


def extract_urls(fields: dict[str, str]) -> list[str]:
    order = ("dataset_repo_url", "homepage_url", "paper_urls", "code_repo_url", "litigation_url",
             "related_datasets", "extra_notes")
    return list(dict.fromkeys(u for key in order for u in find_urls(_with_scheme(key, fields.get(key) or ""))))


def _with_scheme(key: str, text: str) -> str:
    """주소 칸에 https:// 없이 적은 저장소·논문 주소("huggingface.co/datasets/a/b")를 온전한 주소로 바꾼다."""
    if not key.endswith("_url") and key != "paper_urls":
        return text
    return re.sub(r"(?<![\w/.@:-])((?:www\.)?(?:huggingface\.co|hf\.co|github\.com|gitlab\.com|kaggle\.com|zenodo\.org|arxiv\.org"
                  r"|openreview\.net|courtlistener\.com)/)", r"https://\1", text, flags=re.I)


def was_read(url: str, evidence: list[Evidence]) -> bool:
    """요청한 주소의 자료가 근거에 들어 있는가. 저장소·논문은 표기가 달라도(판 번호, 하위 경로) 같은 자료로 본다."""
    kind, args = classify_url(url)
    if kind == "generic":
        return any(url.rstrip("/") == e[1].rstrip("/") for e in evidence)
    key = re.escape("/".join(args).lower())
    if kind == "github":  # 이름이 바뀐 저장소는 근거의 주소가 새 이름이다. 제목에는 요청한 이름이 남는다
        if any("github" in e[0].lower() and re.search(rf" · {key}(?:$|\s)", e[0].lower()) for e in evidence):
            return True
    # 이름이 같아도 다른 곳의 저장소는 다른 자료다(GitHub 와 Hugging Face 의 같은 '소유자/이름').
    site = {"github": "github.com/", "hf": "huggingface.co/"}.get(kind, "")
    return any(site in e[1].lower() and re.search(rf"/{key}(?:$|[/#?]|v\d)", e[1].lower()) for e in evidence)


def _fetch(kind: str, args: tuple, name: str = "", papers: list[str] | None = None) -> list[Evidence]:
    if kind == "hf":
        return hf_dataset(args[0], papers=papers)
    if kind == "github":
        return github_repo(*args)
    if kind == "arxiv":
        return arxiv_paper(args[0], name)
    if kind == "zenodo":
        return zenodo_record(args[0])
    if kind == "doi":
        return crossref_doi(args[0])
    return generic_page(args[0])


SUGGESTED_PREFIX = "AI 가 제안한 주소를 조회(공식 여부 미확인)"
MAX_SUGGESTED = 5


def has_dataset_source(evidence: list[Evidence]) -> bool:
    """데이터셋 자체를 설명하는 자료(저장소·카드·홈페이지)가 있는가. 이름만 같은 후보·논문·백과 요약은 치지 않는다."""
    return any(title.startswith(("Hugging Face", "GitHub", "Zenodo", "DataCite", "웹 문서")) and "후보" not in title
               and "//aclanthology.org/" not in url for title, url, _ in evidence)


def fetch_suggested(urls: list[str], known: list[Evidence], max_items: int = 6) -> list[Evidence]:
    """모델이 제안한 주소를 실제로 열어 읽은 것만 근거로 돌려준다(없는 주소·내부 주소는 버려진다)."""
    out: list[Evidence] = []
    seen = {e[1].rstrip("/") for e in known}
    for url in list(dict.fromkeys(urls))[:MAX_SUGGESTED]:
        kind, args = classify_url(url)
        try:
            items = _fetch(kind, args)
        except Exception as exc:  # noqa: BLE001 - 한 주소의 실패가 나머지를 막지 않게
            print(f"[diag] suggested {kind} 실패: {type(exc).__name__}", file=sys.stderr)
            continue
        for title, item_url, snippet in items:
            if item_url and item_url.rstrip("/") not in seen and len(out) < max_items:
                seen.add(item_url.rstrip("/"))
                out.append((f"{SUGGESTED_PREFIX} · {title}", item_url, snippet))
    return out


def collect_primary_evidence(name: str, fields: dict[str, str], max_items: int = MAX_ITEMS) -> list[Evidence]:
    """요청의 URL 과 데이터셋 이름으로 1차 자료를 모은다. 실패한 원천은 건너뛴다."""
    evidence: list[Evidence] = []
    used: list[str] = []

    def add(items: list[Evidence], label: str) -> None:
        if items:
            used.append(label)
        for it in items:
            if it[1] and all(it[1] != e[1] for e in evidence) and len(evidence) < max_items:
                evidence.append(it)

    name = (name or "").strip()
    urls = extract_urls(fields)[:8]
    requested = [classify_url(url) for url in urls]
    # 요청에 논문 주소가 없으면 데이터셋 카드가 인용한 논문을 찾는다.
    papers: list[str] | None = None if any(kind == "arxiv" for kind, _ in requested) else []
    for url, (kind, args) in zip(urls, requested):
        _statuses.clear()
        missing_urls.discard(url)
        try:
            found = _fetch(kind, args, name, papers)
            if not found and _is_missing(kind):
                missing_urls.add(url)
            add(found, kind)
        except Exception as exc:  # noqa: BLE001 - 한 원천의 실패가 전체를 막지 않게
            if _is_missing(kind, exc):
                missing_urls.add(url)
            print(f"[diag] evidence {kind} 실패: {type(exc).__name__}: {str(exc)[:80]}", file=sys.stderr)

    # 이름 기반 보강: 요청에 저장소·논문 주소가 없을 때만(공식 여부는 미확인으로 표시)
    searches = []
    paper_mark = " — 데이터셋 카드가 인용한 논문"
    if name and not any(u in ("hf", "zenodo") for u in used):
        paper_mark = f" — {CANDIDATE}"
        searches.append(("hf-search", lambda n: hf_search(n, papers=papers)))
        if "github" not in used:
            searches.append(("github-search", github_search))
    if "arxiv" not in used:
        # 제목에 이름이 없는 논문(MMLU, GSM8K 등)은 이름 검색으로 찾을 수 없다. 카드가 알려 준 논문을 먼저 쓴다.
        searches.append(("arxiv", lambda n: (arxiv_paper(papers[0], n, paper_mark) if papers else []) or (arxiv_search(n) if n else [])))
    if name:
        searches.append(("wikipedia", wikipedia_summary))
    for label, search in searches:
        try:
            add(search(name), label)
        except Exception as exc:  # noqa: BLE001
            print(f"[diag] evidence {label} 실패: {type(exc).__name__}", file=sys.stderr)

    # 전체 분량 제한(뒤쪽 항목부터 줄임)
    total = 0
    trimmed: list[Evidence] = []
    for t, u, s in evidence:
        room = TOTAL_MAX - total
        if room <= 200:
            break
        s = s[:room]
        total += len(s)
        trimmed.append((t, u, s))
    print(f"[diag] primary_evidence sources={used} items={len(trimmed)} chars={total}", file=sys.stderr)
    return trimmed
