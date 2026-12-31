#!/usr/bin/env python3
"""실행되지 않았거나 실패한 최근 검토 이슈를 찾아 검토 워크플로를 다시 실행한다.

라벨을 붙이는 방식은 쓸 수 없다. Actions 기본 토큰이 만든 라벨 이벤트는 다른 워크플로를
실행시키지 않기 때문이다. workflow_dispatch 는 예외적으로 허용된다.

무한 반복 방지: 만든 지 MAX_AGE 가 지나지 않은 이슈만 다루므로 이슈당 재시도는 많아야 3회이고,
한 번에 MAX_PER_RUN 건까지만 실행한다. 다시 시도해도 결과가 같은 실패(입력 누락)는 제외한다.
한 번도 시작되지 않은 이슈(라벨도 봇 댓글도 없음)는 오래됐어도 다룬다. 실행되면 댓글이 남아 다음에는 제외된다.

환경 변수: GITHUB_TOKEN(필수), GITHUB_REPOSITORY(필수), WATCHDOG_DRY_RUN=1(대상만 출력)
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

from export_dataset_reviews import API, gh_get, is_bot_comment

WORKFLOWS = {"dataset-review": "dataset-review.yml", "paper-review": "paper-review.yml"}
MAX_AGE = timedelta(days=3)
MIN_IDLE = timedelta(hours=2)  # 진행 중이거나 방금 끝난 검토는 건드리지 않는다
MAX_PER_RUN = 5
PERMANENT_FAILURES = ("검토할 데이터셋 정보가 없습니다", "검토할 논문 URL 이 없습니다")


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def is_recent(issue: dict, now: datetime) -> bool:
    return now - _time(issue["created_at"]) < MAX_AGE


def needs_retry(issue: dict, now: datetime) -> bool:
    """검토 결과가 없는 최근 이슈이거나, 상태 라벨이 하나도 없는(시작되지 않은 것으로 보이는) 이슈인가."""
    labels = {label["name"] for label in issue.get("labels", [])}
    return (
        "pull_request" not in issue
        and "reviewed" not in labels
        and (is_recent(issue, now) or not labels & {"reviewing", "review-failed"})
        and now - _time(issue["updated_at"]) > MIN_IDLE
    )


def list_open_issues(repo: str, label: str, token: str) -> list[dict]:
    issues: list[dict] = []
    for page in range(1, 51):
        batch = gh_get(
            f"{API}/repos/{repo}/issues?labels={label}&state=open&per_page=100&page={page}&sort=created&direction=desc", token)
        issues += batch
        if len(batch) < 100:
            break
    return issues


def is_permanent_failure(comments: list[dict]) -> bool:
    """마지막 실패 댓글이 입력 누락이면 True. 그 뒤 이슈 본문을 고쳤다면 사용자가 /재검토 댓글로 다시 검토한다."""
    failures = [c["body"] for c in comments if "검토 실패" in (c.get("body") or "")]
    return bool(failures) and any(text in failures[-1] for text in PERMANENT_FAILURES)


def dispatch(repo: str, workflow: str, number: int, token: str) -> None:
    request = urllib.request.Request(
        f"{API}/repos/{repo}/actions/workflows/{workflow}/dispatches",
        data=json.dumps({"ref": "main", "inputs": {"issue_number": str(number)}}).encode(),
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "dataset-review-watchdog",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30):  # noqa: S310 - 고정 api.github.com
        pass


def main() -> int:
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("GITHUB_TOKEN 과 GITHUB_REPOSITORY 가 필요합니다.", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    found: list[tuple[bool, str, str, int]] = []
    for label, workflow in WORKFLOWS.items():
        for issue in list_open_issues(repo, label, token):
            if not needs_retry(issue, now):
                continue
            comments = gh_get(f"{API}/repos/{repo}/issues/{issue['number']}/comments?per_page=100", token)
            if not is_recent(issue, now) and any(map(is_bot_comment, comments)):
                continue
            if not is_permanent_failure(comments):
                found.append((not is_recent(issue, now), issue["created_at"], workflow, issue["number"]))
    # 재시도 기한(MAX_AGE)이 먼저 끝나는 이슈부터 실행한다. 최신순이면 오래된 이슈와 논문이 기회 없이 기한을 넘긴다.
    targets = [(workflow, number) for _, _, workflow, number in sorted(found)]

    print(f"재시도 대상 {len(targets)}건: {', '.join(f'#{n}' for _, n in targets) or '없음'}")
    if os.environ.get("WATCHDOG_DRY_RUN") == "1":
        return 0
    failed = 0
    for workflow, number in targets[:MAX_PER_RUN]:
        try:
            dispatch(repo, workflow, number, token)
            print(f"#{number} 재실행 요청 완료 ({workflow})")
        except Exception as exc:  # noqa: BLE001 - 한 건의 실패가 나머지를 막지 않게 한다
            failed += 1
            print(f"::error::#{number} 재실행 요청 실패: {type(exc).__name__}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
