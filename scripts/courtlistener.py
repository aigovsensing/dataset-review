"""CourtListener(미국 소송 기록) 검색으로 데이터셋이 언급된 소송 '후보'를 찾는다.

무료 Gemini 키로는 웹검색을 할 수 없어 소송 여부를 조사하지 못하는 빈틈을 메운다. 토큰이 없으면 아무것도
하지 않는다. API 규격: https://www.courtlistener.com/help/api/rest/search/

주의
----
- 이름이 문서에 나온다고 데이터셋이 소송 대상인 것은 아니다. 결과는 항상 '후보'로만 다룬다.
- 미국 연방 소송(PACER 중 공개된 문서) 위주라, 결과가 없어도 '소송 없음'이 아니라 '미발견'이다.
- 기본 한도가 분당 5회·시간당 50회·하루 125회(2026-12 공식 문서)라 검토당 질의를 MAX_QUERIES 로 제한한다.
"""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.parse
import urllib.request

SITE = "https://www.courtlistener.com"
SEARCH_URL = f"{SITE}/api/rest/v4/search/"
MAX_QUERIES = 2
MAX_CASES = 5
TIMEOUT = 20
MAX_BYTES = 1_500_000

Evidence = tuple[str, str, str]  # (제목, URL, 내용 요약)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """토큰이 든 Authorization 헤더가 다른 호스트로 전달되지 않게 리다이렉트를 따라가지 않는다."""

    def redirect_request(self, *args, **kwargs):
        return None


def _get_json(url: str, token: str) -> dict:
    req = urllib.request.Request(url, headers={
        "Authorization": f"Token {token}", "Accept": "application/json", "User-Agent": "dataset-review/1.0"})
    with urllib.request.build_opener(_NoRedirect).open(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read(MAX_BYTES))


def _clean(value: object, limit: int = 300) -> str:
    text = re.sub(r"<[^>]+>", "", str(value or ""))
    return re.sub(r"[\s\x00-\x1f\x7f]+", " ", text).strip()[:limit]


def search_names(name: str, related: str = "") -> list[str]:
    """검색할 데이터셋명(자신 → 원본 순). 너무 짧은 이름은 무관한 문서만 걸리므로 제외한다."""
    names: list[str] = []
    for raw in [name, *re.split(r"[,;\n]", related or "")]:
        n = re.sub(r'["\\]', " ", re.sub(r"\([^)]*\)|https?://\S+", " ", raw or ""))
        n = " ".join(n.split()).strip("-*· ")
        if 3 <= len(n) <= 80 and n.lower() not in (x.lower() for x in names):
            names.append(n)
    return names[:MAX_QUERIES]


def build_query(name: str) -> str:
    return f'"{name}" AND dataset AND (copyright OR biometric)'


def _to_evidence(row: dict, name: str) -> Evidence | None:
    path = str(row.get("docket_absolute_url") or "")
    if not path.startswith("/"):
        return None
    docs = [d for d in (row.get("recap_documents") or []) if isinstance(d, dict)]
    excerpts = " / ".join(filter(None, (_clean(d.get("snippet"), 500) for d in docs[:2])))
    facts = [
        f"법원={_clean(row.get('court'))}", f"사건번호={_clean(row.get('docketNumber'))}",
        f"제소일={_clean(row.get('dateFiled')) or '미상'}", f"종결일={_clean(row.get('dateTerminated')) or '기록 없음'}",
        f"검색어={name}", f"문서 발췌={excerpts or '없음'}",
    ]
    title = f"CourtListener 소송 후보(연관성 미확인) · {_clean(row.get('caseName'), 150) or '사건명 미상'}"
    return title, SITE + path, "; ".join(facts)


def find_lawsuits(name: str, related: str = "", token: str | None = None) -> list[Evidence] | None:
    """소송 후보 목록. [] 는 '검색했으나 없음', None 은 '조회하지 못함'(토큰 없음·이름 부적합·오류)이다."""
    token = (os.environ.get("COURTLISTENER_API_TOKEN") if token is None else token or "") or ""
    names = search_names(name, related)
    # 데이터셋 자신의 이름으로 검색하지 못하면 원본 결과만으로 '미발견'이라 할 수 없다.
    if not token.strip() or not names or names[0] not in search_names(name):
        return None
    found: list[Evidence] = []
    failed = False
    for n in names:
        query = urllib.parse.urlencode({"type": "r", "q": build_query(n), "highlight": "on"})
        try:
            rows = _get_json(f"{SEARCH_URL}?{query}", token.strip())["results"]
            items = [_to_evidence(row, n) for row in rows[:MAX_CASES]]
        except Exception as exc:  # noqa: BLE001 - 조회 실패가 검토를 막지 않게(한도 초과 429 포함)
            print(f"[diag] courtlistener 실패: {type(exc).__name__} {getattr(exc, 'code', '')}", file=sys.stderr)
            failed = True
            break
        for item in items:
            if item and all(item[1] != e[1] for e in found):
                found.append(item)
    print(f"[diag] courtlistener names={len(names)} cases={len(found)} failed={failed}", file=sys.stderr)
    if failed and not found:
        return None
    return found[:MAX_CASES]
