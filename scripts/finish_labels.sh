#!/usr/bin/env bash
# 검토가 끝난 이슈의 상태 라벨을 정리한다(dataset-review.yml, paper-review.yml 공용).
set -uo pipefail

edit() { gh issue edit "$ISSUE_NUMBER" --repo "$GITHUB_REPOSITORY" "$@"; }

# 결과 라벨이 없으면 다음 날 자동 점검이 중단된 검토로 본다. 일시 오류와 '저장소에 라벨이 없음'에 대비해 다시 시도한다.
add_label() {
  for i in 1 2 3; do
    if edit --add-label "$1"; then return 0; fi
    gh label create "$1" --repo "$GITHUB_REPOSITORY" >/dev/null 2>&1 || true
    sleep $((i * 5))
  done
  echo "::error::'$1' 라벨을 붙이지 못했습니다."
  return 1
}

edit --remove-label reviewing || true
edit --remove-label rerun-review || true
# 검토가 성공했더라도 결과 댓글 등록이 실패했으면 reviewed 로 표시하지 않는다.
if [ "$REVIEW_OUTCOME" = success ] && [ "$COMMENT_OUTCOME" = success ]; then
  add_label reviewed || exit 1
  # 이전 실패 표시를 지운다. 남아 있으면 재검토에 성공해도 목록·대시보드에 계속 '실패'로 보인다.
  edit --remove-label review-failed || true
else
  add_label review-failed
fi
