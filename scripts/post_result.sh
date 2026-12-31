#!/usr/bin/env bash
# 검토 결과(review.md)를 이슈 댓글로 등록한다(dataset-review.yml, paper-review.yml 공용).
#
# `gh issue comment` 는 GraphQL 을 쓰는데, GitHub GraphQL 일시 오류로 검토는 끝났는데 결과 댓글만 유실된 적이 있어 REST 로 등록한다.
#  - 접속 장애가 몇 분 이어져도 끝난 검토를 버리지 않도록 약 7분 동안 다시 시도한다.
#  - 서버 오류(5xx)는 등록된 뒤에 나기도 한다. 다시 올리기 전에 같은 내용이 이미 있는지 확인해 중복 등록을 막는다.
#  - 끝내 등록하지 못하면 실행 화면의 요약에 결과를 남긴다.
set -uo pipefail

file="${1:-review.md}"
url="repos/$GITHUB_REPOSITORY/issues/$ISSUE_NUMBER/comments"
since="$(date -u -d '5 minutes ago' +%Y-%m-%dT%H:%M:%SZ)"
errors="$(mktemp)"

already_posted() {
  gh api "$url?since=$since&per_page=100" 2>/dev/null | jq -e --rawfile want "$file" \
    'def norm: gsub("\\s+"; " ") | ltrimstr(" ") | rtrimstr(" "); any(.[]; (.body // "" | norm) == ($want | norm))' >/dev/null 2>&1
}

for wait in 5 60 120 240 0; do
  # 이슈가 다른 저장소로 옮겨졌으면 등록 대신 댓글 목록이 돌아온다. 번호(.id)를 읽지 못하면 실패로 본다.
  if gh api "$url" -F "body=@$file" --jq .id >/dev/null 2>"$errors"; then
    exit 0
  fi
  cat "$errors" >&2
  if grep -qE 'HTTP (404|410|422)' "$errors"; then break; fi # 이슈가 지워졌거나 받을 수 없는 내용이다. 다시 해도 같다.
  if [ "$wait" = 0 ]; then break; fi
  echo "::warning::검토 결과 댓글 등록 실패 → ${wait}초 후 재시도"
  sleep "$wait"
  if already_posted; then
    echo "앞선 시도에서 이미 등록되었습니다."
    exit 0
  fi
done

if already_posted; then exit 0; fi # 마지막 시도가 등록된 뒤에 서버 오류로 끝났을 수 있다

if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then
  { printf '# 이슈 #%s 에 등록하지 못한 검토 결과\n\n' "$ISSUE_NUMBER"; cat "$file"; } >> "$GITHUB_STEP_SUMMARY"
fi
echo "::error::검토 결과 댓글을 등록하지 못했습니다(GitHub API 오류). 결과는 이 실행의 요약 화면에 남겼습니다."
exit 1
