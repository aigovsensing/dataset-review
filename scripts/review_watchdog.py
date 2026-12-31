#!/usr/bin/env python3
"""실행되지 않았거나 실패한 최근 검토 이슈를 찾아 검토 워크플로를 다시 실행한다.

라벨을 붙이는 방식은 쓸 수 없다. Actions 기본 토큰이 만든 라벨 이벤트는 다른 워크플로를
실행시키지 않기 때문이다. workflow_dispatch 는 예외적으로 허용된다.

무한 반복 방지: 만든 지 MAX_AGE 가 지나지 않은 이슈만 다루므로 이슈당 재시도는 많아야 3회이고,
한 번에 MAX_PER_RUN 건까지만 실행한다. 다시 시도해도 결과가 같은 실패(입력 누락)는 제외한다.
오래된 이슈는 두 경우만 다룬다.
 - 한 번도 시작되지 않은 이슈(라벨도 봇 댓글도 없음). 실행되면 댓글이 남아 다음에는 제외된다.
 - '검토 중'인 채로 멈춘 이슈(재검토가 도중에 끊긴 경우). 결과 없이 MAX_STARTS 번 끊기면 더 시도하지 않는다.
결과 댓글은 있는데 상태 라벨만 잘못 남은 이슈는 다시 검토하지 않고 라벨을 바로잡는다.

환경 변수: GITHUB_TOKEN(필수), GITHUB_REPOSITORY(필수), WATCHDOG_DRY_RUN=1(대상만 출력)
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import datetime, timedelta, timezone

from export_dataset_reviews import API, REVIEW_MARKER, gh_get, is_bot_comment

WORKFLOWS = {"dataset-review": "dataset-review.yml", "paper-review": "paper-review.yml"}
MAX_AGE = timedelta(days=3)
MIN_IDLE = timedelta(hours=2)  # 진행 중이거나 방금 끝난 검토는 건드리지 않는다
MAX_PER_RUN = 5
MAX_STARTS = 3
RESULT_MARKERS = {"dataset-review": REVIEW_MARKER, "paper-review": "종합의견"}
START_NOTICES = ("검토를 시작합니다", "review has started")
PERMANENT_FAILURES = ("검토할 데이터셋 정보가 없습니다", "검토할 논문 URL 이 없습니다", "논문 PDF 를 열 수 없습니다",
                      "모델이 검토를 거절했거나")


def _time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def is_recent(issue: dict, now: datetime) -> bool:
    return now - _time(issue["created_at"]) < MAX_AGE


def label_names(issue: dict) -> set[str]:
    return {label["name"] for label in issue.get("labels", [])}


def needs_check(issue: dict, now: datetime) -> bool:
    """댓글까지 확인해 볼 이슈인가: 결과 라벨이 없는 최근 이슈, 상태 라벨이 하나도 없는 이슈, '검토 중'인 채로 멈춘 이슈."""
    labels = label_names(issue)
    if "pull_request" in issue or now - _time(issue["updated_at"]) <= MIN_IDLE:
        return False
    if "reviewing" in labels:
        return True
    return "reviewed" not in labels and (is_recent(issue, now) or "review-failed" not in labels)


def _last(comments: list[dict], *texts: str) -> int:
    """봇 댓글 가운데 texts 중 하나가 든 마지막 댓글의 위치. 없으면 -1."""
    return max((i for i, c in enumerate(comments) if is_bot_comment(c) and any(t in (c.get("body") or "") for t in texts)), default=-1)


def decide(issue: dict, label: str, comments: list[dict], now: datetime) -> str:
    """'retry'(다시 검토) / 'label'(라벨만 바로잡음) / 'stuck'(반복해서 끊김) / ''(그대로 둠)."""
    labels = label_names(issue)
    result, failure = _last(comments, RESULT_MARKERS[label]), _last(comments, "검토 실패", "Review Failed")
    started = _last(comments, *START_NOTICES)
    if "reviewing" in labels:
        if result > max(started, failure):
            return "label"
        ended = max(result, failure)
        if sum(_last([c], *START_NOTICES) == 0 for c in comments[ended + 1:]) >= MAX_STARTS:
            return "stuck"
        return "" if is_permanent_failure(comments[max(result, 0):]) and failure > started else "retry"
    if result > failure:
        return "label"
    if (not is_recent(issue, now) and any(map(is_bot_comment, comments))) or is_permanent_failure(comments):
        return ""
    return "retry"


def list_comments(repo: str, number: int, token: str) -> list[dict]:
    comments: list[dict] = []
    for page in range(1, 11):
        batch = gh_get(f"{API}/repos/{repo}/issues/{number}/comments?per_page=100&page={page}", token)
        comments += batch
        if len(batch) < 100:
            break
    return comments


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


def send(method: str, url: str, token: str, payload: dict | None = None) -> None:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode() if payload is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "dataset-review-watchdog",
        },
        method=method,
    )
    with urllib.request.urlopen(request, timeout=30):  # noqa: S310 - 고정 api.github.com
        pass


def dispatch(repo: str, workflow: str, number: int, token: str) -> None:
    send("POST", f"{API}/repos/{repo}/actions/workflows/{workflow}/dispatches", token,
         {"ref": "main", "inputs": {"issue_number": str(number)}})


def mark_reviewed(repo: str, issue: dict, token: str) -> None:
    url = f"{API}/repos/{repo}/issues/{issue['number']}/labels"
    send("POST", url, token, {"labels": ["reviewed"]})
    for name in sorted(label_names(issue) & {"reviewing", "review-failed", "rerun-review"}):
        send("DELETE", f"{url}/{name}", token)


def main() -> int:
    token, repo = os.environ.get("GITHUB_TOKEN"), os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        print("GITHUB_TOKEN 과 GITHUB_REPOSITORY 가 필요합니다.", file=sys.stderr)
        return 2
    now = datetime.now(timezone.utc)
    dry_run = os.environ.get("WATCHDOG_DRY_RUN") == "1"
    found: list[tuple[bool, int, str, str, int]] = []
    failed = 0
    for label, workflow in WORKFLOWS.items():
        for issue in list_open_issues(repo, label, token):
            if not needs_check(issue, now):
                continue
            number = issue["number"]
            try:
                comments = list_comments(repo, number, token)
                action = decide(issue, label, comments, now)
                if action == "label":
                    print(f"#{number} 결과 댓글이 있어 라벨만 바로잡습니다.")
                    if not dry_run:
                        mark_reviewed(repo, issue, token)
            except Exception as exc:  # noqa: BLE001 - 한 건의 실패가 나머지를 막지 않게 한다
                failed += 1
                print(f"::error::#{number} 확인 실패: {type(exc).__name__}", file=sys.stderr)
                continue
            if action == "stuck":
                print(f"::warning::#{number} 검토가 {MAX_STARTS}번 연속 도중에 끊겨 더 시도하지 않습니다. 실행 기록을 확인하세요.")
            if action == "retry":
                fresh = is_recent(issue, now) or "reviewing" in label_names(issue)
                tries = sum(_last([c], *START_NOTICES) == 0 for c in comments)
                found.append((not fresh, tries, issue["created_at"], workflow, number))
    # 덜 시도한 이슈부터, 그 안에서는 재시도 기한(MAX_AGE)이 먼저 끝나는 이슈부터 실행한다.
    # 오래된 순서로만 고르면 계속 실패하는 몇 건이 매일 자리를 차지해 나머지가 기회 없이 기한을 넘긴다.
    targets = [(workflow, number) for *_, workflow, number in sorted(found)]

    print(f"재시도 대상 {len(targets)}건: {', '.join(f'#{n}' for _, n in targets) or '없음'}")
    if len(targets) > MAX_PER_RUN:
        rest = ", ".join(f"#{n}" for _, n in targets[MAX_PER_RUN:])
        print(f"::warning::한 번에 {MAX_PER_RUN}건까지만 실행합니다. 이번에 실행하지 않은 이슈: {rest}")
    if dry_run:
        return 1 if failed else 0
    for workflow, number in targets[:MAX_PER_RUN]:
        try:
            dispatch(repo, workflow, number, token)
            print(f"#{number} 재실행 요청 완료 ({workflow})")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"::error::#{number} 재실행 요청 실패: {type(exc).__name__}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
