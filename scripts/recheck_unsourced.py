#!/usr/bin/env python3
"""다시 볼 필요가 있는 검토를 골라 다시 검토한다.

대상은 다음 중 하나다.
 - 근거 없음: 집계(docs/data/reviews.json)의 evidence 열이 '없음'. 모델의 기억만으로 작성된 결과다.
 - 라이선스 불일치: 저장소에 표시된 라이선스와 다른 결과(docs/data/licenses.json).
 - 출처 링크 문제: 열리지 않는 링크나 데이터셋 이름이 없는 논문을 근거로 든 결과(docs/data/sources.json).
 - 항목 판단 불일치: 종합 판정보다 엄격하게 판단된 항목이 있는 결과(집계의 verdict_gap 열).
 - 내용 점검: 검토문 안에서 서로 맞지 않거나 빠진 곳이 있는 결과(집계의 concerns 열, content_check.py).
 - 전체: 위 문제가 하나라도 있는 결과.
지금의 검토는 공식 자료를 직접 조회하므로 다시 검토하면 근거가 붙는다. Gemini 무료 한도를 쓰고 이슈마다 댓글이 달리므로
사람이 실행하거나, 저장소 변수 RECHECK_PER_DAY 로 하루 건수를 정했을 때만 실행한다.

순서: '사용 가능'(잘못되면 가장 위험하다) → '추가 검토 필요' → '사용 비권고', 같은 판정 안에서는 문제가 큰 것부터.

매일 자동 실행(RECHECK_AUTO=1)은 사람이 지켜보지 않으므로 조심스럽게 동작한다.
 - 출처·라이선스 확인이 생기기 전(SOURCES_SINCE)에 쓴 검토만, 그 뒤에 쓴 검토는 AUTO_AGE 가 지난 것만 다시 한다.
 - 최근 하루 안에 실패한 검토가 있으면(대개 한도 부족) 그날은 쉰다. 남은 한도는 새 요청이 쓰게 둔다.

환경 변수: GITHUB_TOKEN·GITHUB_REPOSITORY(필수), RECHECK_LIMIT(기본 5, 최대 20), RECHECK_VERDICT(판정 하나만),
          RECHECK_TARGET(근거 없음(기본) / 라이선스 불일치 / 출처 링크 문제 / 항목 판단 불일치 / 내용 점검 / 전체),
          RECHECK_DRY_RUN=1(대상만 출력), RECHECK_AUTO=1(매일 자동 실행. RECHECK_LIMIT 가 비었거나 0 이면 아무것도 하지 않음)
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from export_dataset_reviews import API, gh_get
from review_watchdog import WORKFLOWS, _time, dispatch

DATA = Path(__file__).resolve().parents[1] / "docs" / "data" / "reviews.json"
LICENSES = DATA.with_name("licenses.json")
SOURCES = DATA.with_name("sources.json")
TARGETS = ("근거 없음", "라이선스 불일치", "출처 링크 문제", "항목 판단 불일치", "내용 점검", "전체")
# 다시 검토하면 저장소의 표시를 읽고 고쳐 쓸 수 있는 결과. '열 수 없음'은 다시 검토해도 그대로라 제외한다.
MISMATCH = ("더 엄격", "다름", "별도 조건", "새로 표시됨")
# 문제가 큰 순서. 저장소가 더 엄격한 경우가 실제 위반으로 이어지기 가장 쉽다.
SEVERITY = ("더 엄격", "출처 링크 문제", "내용 점검", "근거 없음", "항목 판단 불일치", "다름", "별도 조건", "새로 표시됨")
VERDICT_ORDER = ("사용 가능", "추가 검토 필요", "사용 비권고")
MAX_LIMIT = 20
TRIED = timedelta(days=7)      # 이 안에 갱신된 이슈는 뒤로 미룬다. 다시 검토해도 해결되지 않는 이슈가 매번 앞자리를 차지하지 않게 한다
RECENT = timedelta(hours=24)   # 방금 다시 검토했지만 집계에 아직 반영되지 않은 이슈를 또 실행하지 않는다
SOURCES_SINCE = "2026-12-29"   # 이 날부터의 검토는 출처 링크와 저장소 라이선스 확인까지 거쳐 쓴다
AUTO_AGE = timedelta(days=90)
INTERVAL = 20                  # 초. 한꺼번에 시작하면 Gemini 분당 한도에 걸린다


def find_problems(rows: list[dict], licenses: list[dict], sources: list[dict], target: str = "전체") -> dict[int, str]:
    """이슈 번호 → 가장 큰 문제. target 이 '전체'가 아니면 그 문제만 본다."""
    found: list[tuple[int, str]] = []
    if target in (TARGETS[0], "전체"):
        found += [(r["issue"], TARGETS[0]) for r in rows if r.get("evidence") == "없음"]
    if target in (TARGETS[1], "전체"):
        found += [(r["issue"], r["result"]) for r in licenses if r.get("result") in MISMATCH]
    if target in (TARGETS[2], "전체"):
        found += [(r["issue"], TARGETS[2]) for r in sources if r.get("problems")]
    if target in (TARGETS[3], "전체"):
        found += [(r["issue"], TARGETS[3]) for r in rows if r.get("verdict_gap")]
    if target in (TARGETS[4], "전체"):
        found += [(r["issue"], TARGETS[4]) for r in rows if r.get("concerns")]
    out: dict[int, str] = {}
    for issue, problem in sorted(found, key=lambda f: SEVERITY.index(f[1])):
        out.setdefault(issue, problem)
    return out


def due_for_auto(row: dict, now: datetime) -> bool:
    """자동으로 다시 검토해도 되는가. 같은 검토를 되풀이해 한도를 낭비하지 않게 한다."""
    reviewed = str(row.get("reviewed_at") or "")
    return bool(reviewed) and (reviewed < SOURCES_SINCE or now - _time(reviewed) > AUTO_AGE)


def candidates(rows: list[dict], problems: dict[int, str], verdict: str = "", now: datetime | None = None) -> list[dict]:
    """문제가 있는(problems: 이슈 → 문제) 열린 검토를 급한 순서로 고른다."""
    rank = {v: i for i, v in enumerate(VERDICT_ORDER)}
    picked = [r for r in rows if r.get("state") == "open" and r.get("verdict") and r["issue"] in problems
              and (not verdict or r["verdict"] == verdict)]
    since = ((now or datetime.now(timezone.utc)) - TRIED).isoformat()

    def order(r: dict) -> tuple:
        updated = str(r.get("updated_at") or "")
        return (updated > since, rank.get(r.get("verdict"), len(rank)), SEVERITY.index(problems[r["issue"]]), updated, -int(r["issue"]))

    return sorted(picked, key=order)


def is_ready(issue: dict, now: datetime) -> bool:
    """실제 이슈 상태로 한 번 더 확인한다: 열려 있고 최근에 바뀌지 않았다.

    검토 중(reviewing)인 이슈는 시작할 때 갱신되므로 이 조건으로 제외된다. 하루가 지나도 라벨이 남아 있으면
    실행이 도중에 끊긴 것(제한 시간은 60분)이므로 다시 검토한다.
    """
    labels = {label["name"] for label in issue.get("labels", [])}
    return (issue.get("state") == "open" and "dataset-review" in labels
            and now - _time(issue["updated_at"]) > RECENT)


def failed_recently(repo: str, token: str, now: datetime) -> bool:
    since = (now - RECENT).strftime("%Y-%m-%dT%H:%M:%SZ")
    return bool(gh_get(f"{API}/repos/{repo}/issues?labels=review-failed&state=open&since={since}&per_page=1", token))


def write_summary(lines: list[str]) -> None:
    """Actions 실행 화면의 요약에 대상 표를 남긴다. 로그를 펼치지 않고도 무엇을 다시 검토하는지 볼 수 있다."""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")


def _records(path: Path) -> list[dict] | None:
    return json.loads(path.read_text(encoding="utf-8"))["rows"] if path.exists() else None


def main() -> int:
    auto = os.environ.get("RECHECK_AUTO") == "1"
    try:
        limit = min(MAX_LIMIT, int((os.environ.get("RECHECK_LIMIT") or "").strip() or (0 if auto else 5)))
    except ValueError:
        print("::error::다시 검토할 건수(RECHECK_LIMIT, 자동 실행은 저장소 변수 RECHECK_PER_DAY)는 숫자여야 합니다.", file=sys.stderr)
        return 2
    if limit <= 0:
        print("RECHECK_PER_DAY 가 설정되지 않아 자동 재검토를 하지 않습니다." if auto else "건수가 0 이하이므로 다시 검토하지 않습니다.")
        return 0
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("GITHUB_TOKEN 과 GITHUB_REPOSITORY 가 필요합니다.", file=sys.stderr)
        return 2
    verdict = (os.environ.get("RECHECK_VERDICT") or "").strip()
    if verdict and verdict not in VERDICT_ORDER:
        verdict = ""  # '전체'
    dry_run = os.environ.get("RECHECK_DRY_RUN") == "1"

    target = (os.environ.get("RECHECK_TARGET") or TARGETS[0]).strip()
    if target not in TARGETS:
        print(f"::error::RECHECK_TARGET 는 {' / '.join(TARGETS)} 중 하나여야 합니다.", file=sys.stderr)
        return 2
    licenses, sources = _records(LICENSES), _records(SOURCES)
    for name, records, label in ((TARGETS[1], licenses, "라이선스 대조"), (TARGETS[2], sources, "출처 확인")):
        if target == name and records is None:
            print(f"::error::{label} 기록이 없습니다. '검토 결과 CSV 내보내기'를 먼저 실행하세요.", file=sys.stderr)
            return 1

    reviews = _records(DATA) or []
    now = datetime.now(timezone.utc)
    problems = find_problems(reviews, licenses or [], sources or [], target)
    rows = candidates(reviews, problems, verdict, now)
    if auto:
        rows = [r for r in rows if due_for_auto(r, now)]
        if rows and failed_recently(repo, token, now):
            print("::notice::최근 하루 안에 실패한 검토가 있어 자동 재검토를 쉽니다(한도 부족일 수 있음). 내일 다시 확인합니다.")
            return 0
    done = failed = 0
    listed: list[str] = []
    print(f"[{target}] 검토 {len(rows)}건 중 최대 {limit}건을 {'확인만' if dry_run else '다시 검토'}합니다.")
    for row in rows:
        if done + failed >= limit:
            break
        number = row["issue"]
        try:
            if not is_ready(gh_get(f"{API}/repos/{repo}/issues/{number}", token), now):
                print(f"#{number} {row['dataset']}: 건너뜀(최근에 갱신됐거나 검토 중)")
                continue
            if not dry_run:
                if done:
                    time.sleep(INTERVAL)
                dispatch(repo, WORKFLOWS["dataset-review"], number, token)
            done += 1
            name = str(row["dataset"]).replace("|", "\\|").replace("\n", " ")
            listed.append(f"| [#{number}](https://github.com/{repo}/issues/{number}) | {name} | {row['verdict']} | {problems[number]} |")
            print(f"#{number} {row['dataset']} ({row['verdict']} · {problems[number]}): {'대상' if dry_run else '재검토 요청 완료'}")
        except Exception as exc:  # noqa: BLE001 - 한 건의 실패가 나머지를 막지 않게 한다
            failed += 1
            print(f"::error::#{number} 재검토 요청 실패: {type(exc).__name__}", file=sys.stderr)
    print(f"{'대상' if dry_run else '요청'} {done}건, 실패 {failed}건, 남은 대상 약 {max(len(rows) - done, 0)}건")
    write_summary([f"### {target}: {'대상' if dry_run else '재검토 요청'} {done}건 (남은 대상 약 {max(len(rows) - done, 0)}건)", "",
                   *(["| 이슈 | 데이터셋 | 지금 판정 | 다시 검토하는 이유 |", "|---|---|---|---|", *listed] if listed else ["조건에 맞는 검토가 없습니다."]),
                   *(["", "`dry_run` 을 끄고 다시 실행하면 위 검토를 다시 작성합니다."] if dry_run and listed else [])])
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
