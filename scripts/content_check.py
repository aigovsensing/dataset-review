"""검토 내용 점검: 검토문 안에서 서로 맞지 않거나 빠진 곳을 찾아 사람에게 알린다.

판정과 본문은 바꾸지 않는다. 모델이 쓴 글만 보고 규칙으로 찾으므로 외부에 접속하지 않고, 결과는 '확인할 점'이지 오류 확정이 아니다.
규칙은 실제 검토 432건에서 되풀이된 문제로 만들었다(2026-12).
 - 원본 조건: 이용 조건이 까다로운 원본(UMLS·WebNLG 등)으로 만든 데이터셋을 그 조건에 대한 언급 없이 '사용 가능'으로 판정
 - 원본 라이선스 미기재: 다른 데이터로 만들었다면서 원본의 라이선스를 적지 않고 '사용 가능'으로 판정
 - 개인정보: 환자·음성 데이터를 '미포함'으로 적거나, 포함 여부를 확인하지 못했는데 '사용 가능'으로 판정
 - 인용문: 조회한 자료에 없는 문장을 원문 인용처럼 큰따옴표로 적음(자료를 직접 조회한 검토만 확인할 수 있다)
 - 소송 근거: 근거 강도를 '강/중'으로 적었지만 소장 인용이 없음
 - 다른 검토와 충돌: 같은 데이터셋의 다른 검토와 판정이나 라이선스가 다름

새 검토의 댓글(annotate)과 집계의 concerns 열(find_concerns·find_conflicts)이 같은 규칙을 쓴다.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

from license_check import terms

DATA = Path(__file__).resolve().parents[1] / "docs" / "data" / "reviews.json"
OK = "사용 가능"

_NC = r"비상업|비영리|non-?\s?commercial|(?<![A-Za-z])NC(?![A-Za-z])|상업적[^.\n]{0,14}(?:불가|금지|제한)"
_SA = r"(?<![A-Za-z])SA(?![A-Za-z])|동일\s*조건|share-?alike"
_CONTRACT = r"(?:이용|사용|라이선스)\s*(?:계약|협약|동의)|agreement"
# (원본 이름, 이름을 찾는 식, 실제 조건, 검토가 그 조건을 다뤘는지 보는 식). 조건은 2026-12-31 에 공식 배포처에서 확인했다.
UPSTREAM = (
    ("UMLS", r"UMLS", "별도 이용 계약 필요", _CONTRACT),
    ("SNOMED CT", r"SNOMED", "별도 이용 계약 필요", _CONTRACT),
    ("WebNLG", r"WebNLG", "비상업 조건 포함", _NC),
    ("Clotho", r"Clotho", "비상업 목적만 허용", _NC),
    ("ETT", r"ETT(?:[hm]\d?)?", "변경 금지", r"(?<![A-Za-z])ND(?![A-Za-z])|no-?\s?deriv|변경\s*금지"),
    ("ImageNet", r"ImageNet(?:-1k)?", "비상업 연구·교육 목적만 허용", _NC),
    ("Wikipedia", r"Wikipedia|위키(?:피디아|백과)", "동일 조건 공유", _SA),
    ("Stack Overflow", r"Stack\s?(?:Overflow|Exchange)", "동일 조건 공유", _SA),
)
_UPSTREAM = tuple((name, re.compile(rf"(?<![A-Za-z]){find}(?![A-Za-z])", re.I if name != "ETT" else 0), need, re.compile(seen, re.I))
                  for name, find, need, seen in UPSTREAM)

_DERIVED_RE = re.compile(r"파생|재구성|재가공|기존[^.\n]{0,24}(?:데이터|벤치마크|온톨로지)|원본\s*데이터|데이터셋[^.\n]{0,12}(?:통합|추출|가공)|데이터[^.\n]{0,8}(?:추출|통합)")
_NOT_DERIVED_RE = re.compile(r"(?:파생|원본|외부|의존)[^.\n]{0,40}(?:아님|아닌|아니|없)")
_UNUSED_RE = re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z][A-Za-z0-9 _-]{0,80}(?:은|는|을|를|데이터)?\s*(?:미사용|(?:사용|포함)하지\s*않)")  # "ImageNet 미사용"
_SYNTHETIC_RE = re.compile(r"합성|가상|시뮬레이|생성형|synthetic|simulat", re.I)
_PATIENT_RE = re.compile(r"환자|임상|병리|의무\s*기록|생체\s*(?:신호|데이터)")
_VOICE_RE = re.compile(r"음성|발화|화자|목소리|녹음|낭독")
_NOT_VOICE_RE = re.compile(r"음성(?:\s*(?:이|은|데이터))?[^.\n]{0,6}(?:없|미포함|제외|아님|아닌|포함(?:되|하|돼))|음성[^.\n]{0,12}\s등|비음성|환경음|소음|효과음|악기|음성\s*합성|TTS", re.I)
_NO_PII_RE = re.compile(r"^\W*(?:개인\s*(?:식별\s*)?정보(?:는|가)?\s*)?(?:미포함|포함(?:되어|돼|하지|되지)\s*(?:있지\s*)?않|없음)")
_NO_QUOTE_RE = re.compile(r"^\W*$|^\W*(?:확인\s*불가|없음|미확인|해당\s*없음)|모델\s*(?:의\s*)?해석|요지\)")


def find_concerns(row: dict) -> list[str]:
    """검토 하나만 보고 찾는 확인할 점. row 는 parse_review(+소송 상세)의 필드를 가진 사전."""
    # 출처 주소의 낱말(예: …/LICENSE, en.wikipedia.org)을 검토 내용으로 읽지 않게 주소는 뺀다.
    get = lambda key: re.sub(r"\]\(https?:[^)]*\)", "]", str(row.get(key) or ""))  # noqa: E731
    out: list[str] = []
    collection = " ".join(get(f"collection_{k}") for k in ("check", "judgment", "basis"))
    if get("verdict") == OK:
        whole = " ".join([collection, get("license_check"), get("license_judgment"), get("license_basis")])
        # 데이터셋 자신이 그 원본인 경우(예: ETT 자체의 검토)는 파생이 아니므로 뺀다.
        used = _UNUSED_RE.sub(" ", collection)
        sources = [s for s in _UPSTREAM if s[1].search(used) and not s[1].search(get("dataset"))]
        strict = [f"{name}({need})" for name, _, need, seen in sources if not seen.search(whole)]
        if strict:
            out.append("원본 이용 조건 확인 필요: " + ", ".join(strict))
        elif not sources and _DERIVED_RE.search(collection) and not _NOT_DERIVED_RE.search(collection) and not terms(collection)[0] and not re.search(r"라이선스|이용\s*(?:조건|약관)|license", collection, re.I):
            out.append("원본 데이터의 라이선스가 적혀 있지 않음")
        privacy, about = get("privacy_check"), f"{get('dataset')} {collection} {get('privacy_basis')}"
        if re.match(r"\W*확인\s*불가", privacy):
            out.append("개인정보 포함 여부를 확인하지 못함")
        elif _NO_PII_RE.search(privacy) and not _SYNTHETIC_RE.search(about):
            if _PATIENT_RE.search(about):
                out.append("환자·의료 데이터인데 개인정보를 ‘미포함’으로 판단함")
            elif _VOICE_RE.search(about) and not _NOT_VOICE_RE.search(about):
                out.append("사람의 음성이 있는데 개인정보를 ‘미포함’으로 판단함")
    if get("litigation") == "있음" and re.match(r"\W*[강중](?![가-힣])", get("litigation_strength")) and _NO_QUOTE_RE.search(get("litigation_quote")):
        out.append("소송 근거 강도에 비해 소장 인용이 없음")
    if get("unseen_quotes"):
        out.append("조회한 자료에 없는 인용문이 있음")
    return out


def _name_key(name: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]+", "", str(name or "").lower())


def same_dataset(a: dict, b: dict) -> bool:
    key = _name_key(a.get("dataset", ""))
    return (len(key) >= 3 and key == _name_key(b.get("dataset", ""))) or bool(
        a.get("hf_repo") and str(a["hf_repo"]).lower() == str(b.get("hf_repo") or "").lower())


def find_conflicts(row: dict, others: list[dict]) -> list[str]:
    """같은 데이터셋의 다른 검토와 어긋나는 점."""
    out = []
    for other in others:
        if other.get("issue") == row.get("issue") or not other.get("verdict") or not row.get("verdict") or not same_dataset(row, other):
            continue
        mine, theirs = terms(str(row.get("license_check") or ""))[0], terms(str(other.get("license_check") or ""))[0]
        if other["verdict"] != row["verdict"]:
            out.append(f"같은 데이터셋의 다른 검토와 판정이 다름: #{other['issue']}({other['verdict']})")
        elif mine and theirs and not mine & theirs:
            out.append(f"같은 데이터셋의 다른 검토와 라이선스가 다름: #{other['issue']}")
    return out


def add_concerns(rows: list[dict]) -> None:
    """집계 행마다 concerns 열을 채운다."""
    for row in rows:
        row["concerns"] = " | ".join(find_concerns(row) + find_conflicts(row, rows)) if row.get("verdict") else ""


# ── 인용문 확인 ────────────────────────────────────────────────────
_QUOTE_RE = re.compile(r"[\"“]([^\"“”\n]*)[\"”]")
MAX_QUOTES = 3
QUOTE_LABEL = "인용 확인"


def _plain(text: str) -> str:
    return re.sub(r"[^0-9a-z]+", " ", text.lower()).strip()


def unseen_quotes(review: str, seen: str) -> list[str]:
    """검토가 큰따옴표로 인용한 영어 문장 중 모델에게 준 자료(seen)에 없는 것. 한국어 인용은 번역일 수 있어 보지 않는다."""
    # 자료의 원문(README 등)에 섞인 링크 주소·HTML 표시는 인용문에 없으므로 같은 방식으로 뺀다.
    clean = re.sub(r"<[a-zA-Z/!][^<>]*>", " ", re.sub(r"\]\([^)\s]*\)", "]", html.unescape(seen)))
    haystack = f" {_plain(clean)} {_plain(seen)} "
    out = []
    for quote in dict.fromkeys(m.group(1).strip() for m in _QUOTE_RE.finditer(re.sub(r"\]\([^)\s]*\)", "]", review))):
        if not 20 <= len(quote) <= 600 or len(re.findall(r"[A-Za-z]", quote)) < 0.6 * len(quote):
            continue
        # 중간을 줄인 인용("A ... B")은 조각마다 찾는다. 짧은 조각은 우연히 다를 수 있어 넘어간다.
        parts = [p for part in re.split(r"\.{3,}|…|\[[^\]]*\]", quote) if len(p := _plain(part)) >= 15]
        if any(f" {p} " not in haystack for p in parts):
            out.append(quote)
    return out


# ── 새 검토 댓글 ───────────────────────────────────────────────────
_BANNER_RE = re.compile(r"^> \*\*내부 검토 결과\*\*.*$", re.M)


def _add_line(review: str, label: str, text: str) -> str:
    return _BANNER_RE.sub(lambda m: f"{m.group(0)}\n> **{label}** &nbsp;⚠️ {text}", review, count=1)


def mark_quotes(review: str, seen: str, request: str = "") -> str:
    """조회한 자료(seen)에 없는 인용문을 판정 아래에 알린다. 요청 글(request)에만 있는 문장은 따로 적는다."""
    quotes = unseen_quotes(review, seen)
    if not quotes:
        return review
    invented = [q for q in quotes if unseen_quotes(f'"{q}"', request)] if request else quotes
    parts = []
    for found, what in ((invented, "조회한 자료에서 찾지 못한 인용문"),
                        ([q for q in quotes if q not in invented], "요청 글에만 있고 조회한 자료에서는 확인되지 않은 인용문")):
        if found:
            shown = ", ".join("“" + re.sub(r"[<>*_`|\[\]]", " ", q)[:120] + ("…" if len(q) > 120 else "") + "”" for q in found[:MAX_QUOTES])
            parts.append(f"{what} {len(found)}개 — {shown}")
    return _add_line(review, QUOTE_LABEL, " / ".join(parts) + ". 원문에 있는 문장인지 직접 확인하세요.")


def annotate(review: str, issue: str = "", published: Path = DATA) -> str:
    """새 검토의 판정 아래에 확인할 점을 적는다. issue 는 지금 검토하는 이슈 번호(자신의 예전 결과와 비교하지 않는다)."""
    from export_dataset_reviews import parse_litigation_detail, parse_review  # 집계가 이 모듈을 쓰므로 순환을 피해 여기서 불러온다

    row = parse_review(review)
    row |= parse_litigation_detail(review) if row["litigation"] == "있음" else {}
    try:
        others = [r for r in json.loads(published.read_text(encoding="utf-8"))["rows"] if str(r.get("issue")) != str(issue)]
    except (OSError, ValueError, KeyError, TypeError):
        others = []
    concerns = find_concerns(row) + find_conflicts(row, others)
    return _add_line(review, "내용 점검", " / ".join(concerns) + ". 사용 전에 직접 확인하세요.") if concerns else review
