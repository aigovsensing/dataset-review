#!/usr/bin/env bash
# 집계 파일(docs/data)만 커밋해 현재 브랜치로 푸시한다(export-reviews.yml 전용).
# 집계하는 동안 다른 커밋이 먼저 올라가면 푸시가 거절되므로, 원격 위로 다시 얹어 최대 5회 시도한다.
# 강제 푸시는 하지 않는다: 다른 사람의 커밋을 지우지 않기 위해서다.
set -euo pipefail

branch="${1:-main}"
wait_seconds="${COMMIT_DATA_RETRY_SECONDS:-3}"

git add docs/data/reviews.csv docs/data/reviews.json docs/data/papers.csv docs/data/papers.json
if [ -f docs/data/licenses.json ]; then git add docs/data/licenses.json; fi
if git diff --cached --quiet; then
  echo "변경 없음 — 커밋 생략"
  exit 0
fi
git commit -q -m "chore: 검토 결과 CSV 자동 갱신 [skip ci]"

for i in 1 2 3 4 5; do
  if git push origin "HEAD:$branch"; then
    exit 0
  fi
  echo "::warning::푸시 거절 ($i/5) → 원격 변경을 받아 다시 시도합니다"
  sleep $((i * wait_seconds))
  git fetch -q origin "$branch"
  if ! git rebase -q FETCH_HEAD; then
    # 집계 파일 자체가 충돌하면 더 최근에 만든 이번 집계(rebase 에서는 theirs)를 쓴다.
    git checkout --theirs -- docs/data
    git add docs/data
    GIT_EDITOR=true git rebase --continue
  fi
done
echo "::error::집계 결과를 푸시하지 못했습니다."
exit 1
