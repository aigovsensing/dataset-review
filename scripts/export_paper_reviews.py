#!/usr/bin/env python3
"""논문 법무 검토 결과(GitHub 이슈)를 CSV/JSON 으로 내보낸다 (논문 대시보드용).

`paper-review` 라벨이 붙은 이슈들을 모아, 각 이슈의 최신 검토 댓글(## 종합의견 포함)에서
구조화 필드(실험논문 여부·데이터 유형·개인정보·저작권·요약 등)를 파싱해
docs/data/papers.csv 와 docs/data/papers.json 을 생성한다.

환경 변수
----------
GITHUB_TOKEN        : (필수) GitHub API 토큰 (Actions 의 secrets.GITHUB_TOKEN)
GITHUB_REPOSITORY   : (선택) "owner/repo". 미지정 시 --repo 인자 사용
"""
from __future__ import annotations

import os
import re
import sys

import paper_review as PR
import paper_source as PS
from export_dataset_reviews import (
    API, gh_get, is_bot_comment, issue_comments, list_comments_by_issue, parse_model, status_from_labels, write_outputs,
)

CSV_FIELDS = [
    "issue", "title", "status",
    "experiment", "data_type", "privacy", "copyright", "summary",
    "model", "author", "created_at", "updated_at", "url", "state", "comments",
    # 새 열은 기존 CSV 사용자의 열 위치가 바뀌지 않도록 항상 맨 뒤에 추가한다.
    "source_read", "paper_url",
]



def list_paper_issues(repo: str, token: str) -> list[dict]:
    issues: list[dict] = []
    page = 1
    while True:
        url = (
            f"{API}/repos/{repo}/issues?labels=paper-review&state=all"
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


def latest_result_comment(comments: list[dict]) -> str:
    """결과 댓글(‘종합의견’ 포함) 중 최신 것을 반환. '검토 시작' 안내 댓글은 제외."""
    body = ""
    for c in comments:
        b = c.get("body") or ""
        if is_bot_comment(c) and ("종합의견" in b or "**원문 판독 방식**" in b):
            body = b  # 마지막(최신) 결과 댓글 사용
    return body


def _field(body: str, key_regex: str) -> str:
    """항목 줄에서 값만 추출. '- **key: value**', '**key:** value', '**key**: value', '**key** — value', 표의 '| key | value |' 를 읽는다.

    줄의 맨 앞에 있는 항목 이름만 본다(초록 요약에 든 "개인정보: 보호 기술" 같은 말을 판정으로 읽지 않는다). 종합의견을 먼저 찾는다.
    """
    label = (rf"^[\s>*+•·-]*(?:(?:[(（]?\d{{1,2}}[.)）]|[①-⑳])\s*)?(?:[^\w\s|(（\"“]{{1,3}}\s*)?\[?(?:(?:사용|AI|이\s*논문의?)\s*)?{key_regex}(?:\s*(?:포함|사용|처리|이용|여부|이슈|위험|리스크|검토|판정|문제|결과)){{0,3}}\]?"
             r"\s*(?:[(（][^)）\n]{0,60}[)）])?\s*")
    # 값이 비어 있으면 다음 줄에서 찾되, 그 줄이 다른 항목이면 그 항목의 값을 가져오지 않는다.
    value = r"(?:[ \t]*(\S.*)|[ \t]*\n(?![\s>*+•·|\d.()-]*(?:개인정보|저작권|데이터|실험|한\s*줄|원문|Reason|Result|판정|근거|#))[ \t]*(\S.*))$"
    pattern = re.compile(rf"(?:^\s*\|{label[1:]}[:：]?\s*\||{label}(?:[:：]|[—–]|\s-\s)){value}", re.M)
    plain = re.sub(r"\*\*|__|`|(?<=\w)\*(?=\s*[:：])|(?<=[-•] )\*(?=\w)", "", body)
    summary = re.search(r"종합의견[^\n]*\n(.*?)(?=^## |\Z)", plain, re.S | re.M)
    m = (pattern.search(summary.group(1)) if summary else None) or pattern.search(plain)
    if not m:
        return ""
    val = m.group(1) or m.group(2)
    if m.group(0).lstrip().startswith("|"):
        val = val.split("|")[0]
    val = re.sub(r"\s*\[\d+\](?:\((?:https?:)?//[^)]*\))?", "", val)  # 자동 각주 제거
    val = re.sub(r"\s*\(\[출처\][^)]*\)", "", val)
    return val.strip().strip(".·-  ")


def _section_result(body: str, number: int) -> str:
    """상세 항목 '## N. …' 의 Result 값. 종합의견에 그 항목을 쓰지 않았을 때 쓴다."""
    m = re.search(rf"^[ \t]*#{{1,6}}[ \t]*(?:[^\w\s#|>(\[<]{{1,3}}[ \t]*)?(?:제[ \t]?)?[(\[]?{number}(?:[.)\]]|[ \t]?항|[ \t]*[-–—:])[^\n]*\n(.*?)(?=^[ \t]*#{{1,6}}[ \t]|\Z)", re.sub(r"\*\*|__", "", body), re.S | re.M)
    return _field(m.group(1), r"(?:Result|판정)") if m else ""


def _inline(body: str, key_regex: str) -> str:
    """항목을 한 줄에 이어 쓴 종합의견("개인정보: 포함 / 저작권: 검토 필요")의 값. 다른 방법으로 찾지 못했을 때만 쓴다."""
    summary = re.search(r"종합의견[^\n]*\n(.*?)(?=^## |\Z)", re.sub(r"\*\*|__", "", body), re.S | re.M)
    m = re.search(rf"{key_regex}\s*[:：][ \t]*([^\n/|]+)", summary.group(1)) if summary else None
    return m.group(1).strip() if m else ""


def _decide(value: str, *rules: tuple[str, str]) -> str:
    """항목 값에서 판정을 고른다. 앞에 적힌 판정이 우선이고, 거기서 정해지지 않을 때만 뒤의 설명까지 본다.

    "포함 — 얼굴 영상 (동의 절차 언급 없음)" 처럼 설명에 든 낱말이 판정을 뒤집지 않게 한다.
    """
    value = (value or "").strip()
    head = re.split(r"[(（—–:：.,;]|\s-\s", value, maxsplit=1)[0]
    for text in (head, value):
        # "정보 없음"은 모른다는 뜻이지만 "개인정보 없음"은 미포함이라는 답이다.
        if re.search(r"확인\s*불가|(?:언급|명시|기재|(?<!개인)(?<!개인 )(?<!식별)(?<!식별 )정보)[이가는]?\s*없", text):
            break
        for pattern, result in rules:
            if re.search(pattern, text):
                return result
    return "확인 불가"


def norm_experiment(s: str) -> str:
    return _decide(s, (r"아니[오요]", "아니오"), (r"(?<![가-힣])예(?![가-힣])", "예"))


def norm_data_type(s: str) -> str:
    return _decide(s, (r"혼합", "혼합"), (r"^\W*미사용", "미사용"), (r"외부|AI Dataset", "외부 Dataset"),
                   (r"자체|생성", "자체 생성"), (r"미사용|없음|미포함", "미사용"))


def norm_privacy(s: str) -> str:
    return _decide(s, (r"미포함|포함[가-힣]*\s*(?:있)?지\s*않|없", "미포함"), (r"포함", "포함"))


def norm_copyright(s: str) -> str:
    not_needed = r"필요(?:성|\s*사항|\s*여부)?[이가은는]?\s*(?:없|낮|하지\s*않|치\s*않|않)"
    if re.search(rf"(?:명시|언급|기재)[^.\n]{{0,12}}검토\s*(?!{not_needed})필요", s or ""):
        return "검토 필요"  # "라이선스 명시 없음 → 검토 필요": 적혀 있지 않아 검토하라는 결론이 분명하다
    return _decide(s, (rf"{not_needed}|불필요", "문제없음"),
                   (r"문제\s*없.*(?:수\s*없|어렵|않)", "검토 필요"), (r"문제\s*없", "문제없음"), (r"필요", "검토 필요"))


def source_read(body: str) -> str:
    """검토가 논문 원문을 읽고 작성됐는지: '전문' / '웹페이지' / '미확인'.

    '원문 확인' 줄이 없던 예전 결과는 PDF 를 직접 판독한 것만 '전문'으로 본다. 웹페이지 검토는 그때 페이지를
    실제로 읽었는지 확인하지 않았으므로 '미확인'이다.
    """
    m = re.search(r"📖 \*\*원문 확인\*\*\s*&nbsp;\s*(전문|웹페이지|미확인)", body)
    if m:
        return m.group(1)
    m = re.search(r"원문 판독 방식[^\n]*", body)
    if not m:
        return ""
    return "전문" if "PDF 원문" in m.group(0) else "미확인"


def parse_paper(body: str) -> dict:
    """검토 댓글 본문(종합의견)에서 논문 대시보드용 필드 추출."""
    data = {k: "" for k in ("experiment", "data_type", "privacy", "copyright", "summary", "model", "source_read")}
    if not body:
        return data
    data["model"] = parse_model(body)
    data["source_read"] = source_read(body)

    exp = _field(body, r"실험\s*(?:데이터셋\s*(?:을\s*)?(?:사용|이용)?(?:한)?\s*)?논문(?:인지)?\s*여부")
    # 결론 섹션의 'Dataset을 이용한 실험 논문인가?'도 보조 근거로 사용
    if not exp:
        exp = _field(body, r"(?:이\s*논문[이은]\s*)?Dataset[^:：\n]{0,40}실험\s*논문인(?:가|지)\??")
    data["experiment"] = norm_experiment(exp or _inline(body, r"실험[^:：\n/|]{0,20}논문[^:：\n/|]{0,6}"))
    find = lambda key, number: _field(body, key) or _section_result(body, number) or _inline(body, key)  # noqa: E731
    data["data_type"] = norm_data_type(find(r"데이터\s*유형", 3))
    data["privacy"] = norm_privacy(find(r"개인정보", 1))
    data["copyright"] = norm_copyright(find(r"저작권", 2))
    data["summary"] = _field(body, r"한\s*줄\s*요약")
    return data


def requested_urls(body: str) -> str:
    """요청에 적은 논문 주소들(공백으로 구분). 홈페이지가 같은 논문의 중복 요청을 알려주는 데 쓴다."""
    return " ".join(PS.input_urls(PR.parse_paper_body(body).get("paper_url") or ""))


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    args = sys.argv[1:]
    if not repo and args:
        repo = args[0]
    if not token or not repo:
        print("GITHUB_TOKEN 과 GITHUB_REPOSITORY(또는 인자로 owner/repo) 가 필요합니다.", file=sys.stderr)
        return 2

    issues = list_paper_issues(repo, token)
    # 논문 검토는 몇 건뿐이라, 이슈별 조회가 저장소 전체 댓글 조회보다 적게 호출할 때는 그대로 이슈별로 조회한다.
    grouped = list_comments_by_issue(repo, token) if len(issues) > 20 else None
    rows: list[dict] = []
    for it in issues:
        num = it["number"]
        labels = [l["name"] for l in it.get("labels", [])]
        body = latest_result_comment(issue_comments(repo, it, token, grouped))
        parsed = parse_paper(body)
        title = re.sub(r"^\s*\[(?:논문검토|Paper ?Review)\]\s*", "", it.get("title", ""), flags=re.I).strip()
        rows.append({
            "issue": num,
            "title": title,
            "status": status_from_labels(labels),
            "experiment": parsed["experiment"] if body else "",
            "data_type": parsed["data_type"] if body else "",
            "privacy": parsed["privacy"] if body else "",
            "copyright": parsed["copyright"] if body else "",
            "summary": parsed["summary"],
            "model": parsed["model"],
            "author": (it.get("user") or {}).get("login", ""),
            "created_at": it.get("created_at", ""),
            "updated_at": it.get("updated_at", ""),
            "url": it.get("html_url", ""),
            "state": it.get("state", ""),
            "comments": it.get("comments", 0),
            "source_read": parsed["source_read"],
            "paper_url": requested_urls(it.get("body") or ""),
        })

    return 0 if write_outputs("papers", CSV_FIELDS, rows, "summary") else 1


if __name__ == "__main__":
    raise SystemExit(main())
