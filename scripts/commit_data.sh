#!/usr/bin/env bash
# 집계 파일(docs/data)만 커밋해 현재 브랜치로 푸시한다(export-reviews.yml 전용).
# 집계하는 동안 다른 커밋이 먼저 올라가면 푸시가 거절되므로, 원격 위로 다시 얹어 최대 5회 시도한다.
# 강제 푸시는 하지 않는다: 다른 사람의 커밋을 지우지 않기 위해서다.
set -euo pipefail

branch="${1:-main}"
wait_seconds="${COMMIT_DATA_RETRY_SECONDS:-3}"

git add docs/data/reviews.csv docs/data/reviews.json docs/data/papers.csv docs/data/papers.json
for extra in docs/data/licenses.json docs/data/sources.json docs/data/feed.xml; do
  if [ -f "$extra" ]; then git add "$extra"; fi
done
if git diff --cached --quiet; then
  echo "변경 없음 — 커밋 생략"
  exit 0
fi

# 집계 시각만 달라졌고 저장된 시각이 3시간 이내면 커밋하지 않는다. 커밋마다 홈페이지가 다시 배포되기 때문이다.
# (집계가 36시간 넘게 멈추면 점검이 경고한다. 3시간이면 예약 실행이 크게 늦어져도 그 안에 다시 저장된다.)
stamp='^[+-] *"(exported_at|checked_at)": "[^"]*",?$'
changes="$(git diff --cached -U0 | grep -E '^[+-]' | grep -vE '^(\+\+\+ b/|--- a/|(\+\+\+|---) /dev/null)' || true)"
if ! grep -qvE "$stamp" <<<"$changes"; then
  oldest="$({ grep -E '^-' <<<"$changes" || true; } | sed -E 's/.*": "([^"]*)".*/\1/' | sort | head -n 1)"
  saved="$(date -d "$oldest" +%s 2>/dev/null || echo 0)"
  if [ -n "$oldest" ] && [ $(($(date +%s) - saved)) -lt $((3 * 3600)) ]; then
    echo "집계 내용이 같고 최근에 저장했으므로 커밋 생략"
    exit 0
  fi
fi
git commit -q -m "chore: 검토 결과 CSV 자동 갱신 [skip ci]"

for i in 1 2 3 4 5; do
  if git push origin "HEAD:$branch"; then
    exit 0
  fi
  echo "::warning::푸시 거절 ($i/5) → 원격 변경을 받아 다시 시도합니다"
  sleep $((i * wait_seconds))
  git fetch -q origin "$branch" || continue # 일시적인 접속 오류로 남은 시도를 포기하지 않는다
  if ! git rebase -q FETCH_HEAD; then
    # 집계 파일 자체가 충돌하면 더 최근에 만든 이번 집계(rebase 에서는 theirs)를 쓴다.
    git checkout --theirs -- docs/data
    git add docs/data
    GIT_EDITOR=true git rebase --continue
  fi
done
echo "::error::집계 결과를 푸시하지 못했습니다."
exit 1
