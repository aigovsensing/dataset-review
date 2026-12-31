#!/usr/bin/env python3
"""자료를 조회하지 않고 작성된 검토를 골라 다시 검토한다(수동 실행 전용).

집계(docs/data/reviews.json)의 evidence 열이 '없음'인 결과는 모델의 기억만으로 작성된 것이다. 지금의 검토는 공식 자료를
직접 조회하므로, 다시 검토하면 근거가 붙는다. Gemini 무료 한도를 쓰고 이슈마다 댓글이 달리므로 자동으로는 실행하지 않는다.

순서: '사용 가능'(잘못되면 가장 위험하다) → '추가 검토 필요' → '사용 비권고', 같은 판정 안에서는 최근 요청부터.

환경 변수: GITHUB_TOKEN·GITHUB_REPOSITORY(필수), RECHECK_LIMIT(기본 5, 최대 20), RECHECK_VERDICT(판정 하나만),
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
VERDICT_ORDER = ("사용 가능", "추가 검토 필요", "사용 비권고")
MAX_LIMIT = 20
RECENT = timedelta(hours=24)   # 방금 다시 검토했지만 집계에 아직 반영되지 않은 이슈를 또 실행하지 않는다
INTERVAL = 20                  # 초. 한꺼번에 시작하면 Gemini 분당 한도에 걸린다


def candidates(rows: list[dict], verdict: str = "") -> list[dict]:
    rank = {v: i for i, v in enumerate(VERDICT_ORDER)}
    picked = [r for r in rows if r.get("evidence") == "없음" and r.get("state") == "open"
              and (not verdict or r.get("verdict") == verdict)]
    return sorted(picked, key=lambda r: (rank.get(r.get("verdict"), len(rank)), -int(r["issue"])))


def is_ready(issue: dict, now: datetime) -> bool:
    """실제 이슈 상태로 한 번 더 확인한다: 열려 있고, 검토 중이 아니며, 최근에 바뀌지 않았다."""
    labels = {label["name"] for label in issue.get("labels", [])}
    return (issue.get("state") == "open" and "dataset-review" in labels and "reviewing" not in labels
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

    rows = candidates(json.loads(DATA.read_text(encoding="utf-8"))["rows"], verdict)
    now = datetime.now(timezone.utc)
    done = failed = 0
    print(f"조회한 자료 없이 작성된 검토 {len(rows)}건 중 최대 {limit}건을 {'확인만' if dry_run else '다시 검토'}합니다.")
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
