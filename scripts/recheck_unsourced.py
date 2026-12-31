#!/usr/bin/env python3
"""다시 볼 필요가 있는 검토를 골라 다시 검토한다(수동 실행 전용).

대상은 넷 중 하나다.
 - 근거 없음: 집계(docs/data/reviews.json)의 evidence 열이 '없음'. 모델의 기억만으로 작성된 결과다.
 - 라이선스 불일치: 저장소에 표시된 라이선스와 다른 결과(docs/data/licenses.json).
 - 출처 링크 문제: 열리지 않는 링크나 데이터셋 이름이 없는 논문을 근거로 든 결과(docs/data/sources.json).
 - 항목 판단 불일치: 종합 판정보다 엄격하게 판단된 항목이 있는 결과(집계의 verdict_gap 열).
지금의 검토는 공식 자료를 직접 조회하므로 다시 검토하면 근거가 붙는다. Gemini 무료 한도를 쓰고 이슈마다 댓글이 달리므로
자동으로는 실행하지 않는다.

순서: '사용 가능'(잘못되면 가장 위험하다) → '추가 검토 필요' → '사용 비권고', 같은 판정 안에서는 최근 요청부터.

환경 변수: GITHUB_TOKEN·GITHUB_REPOSITORY(필수), RECHECK_LIMIT(기본 5, 최대 20), RECHECK_VERDICT(판정 하나만),
          RECHECK_TARGET(근거 없음(기본) / 라이선스 불일치 / 출처 링크 문제 / 항목 판단 불일치),
          RECHECK_DRY_RUN=1(대상만 출력)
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
TARGETS = ("근거 없음", "라이선스 불일치", "출처 링크 문제", "항목 판단 불일치")
# 다시 검토하면 저장소의 표시를 읽고 고쳐 쓸 수 있는 결과. '열 수 없음'은 다시 검토해도 그대로라 제외한다.
MISMATCH = ("더 엄격", "다름", "별도 조건", "새로 표시됨")
VERDICT_ORDER = ("사용 가능", "추가 검토 필요", "사용 비권고")
MAX_LIMIT = 20
TRIED = timedelta(days=7)      # 이 안에 갱신된 이슈는 뒤로 미룬다. 다시 검토해도 해결되지 않는 이슈가 매번 앞자리를 차지하지 않게 한다
RECENT = timedelta(hours=24)   # 방금 다시 검토했지만 집계에 아직 반영되지 않은 이슈를 또 실행하지 않는다
INTERVAL = 20                  # 초. 한꺼번에 시작하면 Gemini 분당 한도에 걸린다


def candidates(rows: list[dict], verdict: str = "", mismatch: dict[int, str] | None = None,
               now: datetime | None = None) -> list[dict]:
    """mismatch(이슈 → 확인 결과)를 주면 라이선스·출처·판정에 문제가 있는 검토를, 없으면 근거 없이 작성된 검토를 고른다."""
    rank = {v: i for i, v in enumerate(VERDICT_ORDER)}
    picked = [r for r in rows if r.get("state") == "open" and (not verdict or r.get("verdict") == verdict)
              and (r.get("evidence") == "없음" if mismatch is None else mismatch.get(r["issue"]) in (*MISMATCH, *TARGETS[2:]))]
    since = ((now or datetime.now(timezone.utc)) - TRIED).isoformat()

    def order(r: dict) -> tuple:
        updated = str(r.get("updated_at") or "")
        return (updated > since, rank.get(r.get("verdict"), len(rank)), (mismatch or {}).get(r["issue"]) != "더 엄격",
                updated, -int(r["issue"]))

    return sorted(picked, key=order)


def is_ready(issue: dict, now: datetime) -> bool:
    """실제 이슈 상태로 한 번 더 확인한다: 열려 있고 최근에 바뀌지 않았다.

    검토 중(reviewing)인 이슈는 시작할 때 갱신되므로 이 조건으로 제외된다. 하루가 지나도 라벨이 남아 있으면
    실행이 도중에 끊긴 것(제한 시간은 60분)이므로 다시 검토한다.
    """
    labels = {label["name"] for label in issue.get("labels", [])}
    return (issue.get("state") == "open" and "dataset-review" in labels
            and now - _time(issue["updated_at"]) > RECENT)


def main() -> int:
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("GITHUB_TOKEN 과 GITHUB_REPOSITORY 가 필요합니다.", file=sys.stderr)
        return 2
    try:
        limit = max(1, min(MAX_LIMIT, int(os.environ.get("RECHECK_LIMIT") or 5)))
    except ValueError:
        print("::error::RECHECK_LIMIT 는 숫자여야 합니다.", file=sys.stderr)
        return 2
    verdict = (os.environ.get("RECHECK_VERDICT") or "").strip()
    if verdict and verdict not in VERDICT_ORDER:
        verdict = ""  # '전체'
    dry_run = os.environ.get("RECHECK_DRY_RUN") == "1"

    target = (os.environ.get("RECHECK_TARGET") or TARGETS[0]).strip()
    if target not in TARGETS:
        print(f"::error::RECHECK_TARGET 는 {' / '.join(TARGETS)} 중 하나여야 합니다.", file=sys.stderr)
        return 2
    mismatch = None
    if target == TARGETS[1]:
        if not LICENSES.exists():
            print("::error::라이선스 대조 기록이 없습니다. '검토 결과 CSV 내보내기'를 먼저 실행하세요.", file=sys.stderr)
            return 1
        mismatch = {r["issue"]: r["result"] for r in json.loads(LICENSES.read_text(encoding="utf-8"))["rows"]}

    if target == TARGETS[2]:
        if not SOURCES.exists():
            print("::error::출처 확인 기록이 없습니다. '검토 결과 CSV 내보내기'를 먼저 실행하세요.", file=sys.stderr)
            return 1
        mismatch = {r["issue"]: target for r in json.loads(SOURCES.read_text(encoding="utf-8"))["rows"]}

    reviews = json.loads(DATA.read_text(encoding="utf-8"))["rows"]
    if target == TARGETS[3]:
        mismatch = {r["issue"]: target for r in reviews if r.get("verdict_gap")}
    now = datetime.now(timezone.utc)
    rows = candidates(reviews, verdict, mismatch, now)
    done = failed = 0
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
            print(f"#{number} {row['dataset']} ({row['verdict']}): {'대상' if dry_run else '재검토 요청 완료'}")
        except Exception as exc:  # noqa: BLE001 - 한 건의 실패가 나머지를 막지 않게 한다
            failed += 1
            print(f"::error::#{number} 재검토 요청 실패: {type(exc).__name__}", file=sys.stderr)
    print(f"{'대상' if dry_run else '요청'} {done}건, 실패 {failed}건, 남은 대상 약 {max(len(rows) - done, 0)}건")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
