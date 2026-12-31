[← README](../README.md)

# 로컬 실행 / 개발 (Development)

<sub>문서: [architecture](architecture.md) · [setup](setup.md) · [usage](usage.md) · [models-and-quota](models-and-quota.md) · [litigation](litigation.md) · [troubleshooting](troubleshooting.md) · **development**</sub>

---

## 로컬 실행 / 테스트

```bash
pip install -r scripts/requirements.txt
export GEMINI_API_KEY=...           # AI Studio 키
export ISSUE_TITLE="[데이터셋검토] CelebA"
export ISSUE_BODY="### 데이터셋 명칭

CelebA

### 공식 홈페이지 / 저장소 URL

https://mmlab.ie.cuhk.edu.hk/projects/CelebA.html"
python scripts/dataset_review.py            # review.md 생성
```

## 회귀 테스트

```bash
pip install pyyaml                                   # 워크플로 단계 테스트용(없으면 건너뜀)
python3 -m unittest discover -s tests -p "test_*.py"
```

| 테스트 | 보증하는 것 |
| --- | --- |
| `test_workflow_events.py` | 워크플로 파일의 실제 조건식을 계산해, 이벤트별로 검토·집계가 의도대로 실행되거나 건너뛰는지 확인 |
| `test_paper_source.py` | 논문 원문 확보 순서, 원문을 읽지 못한 결과의 표시, 긴 댓글 축약 |
| `test_ungrounded_evidence_flow.py` | 공개 자료를 근거로 쓰는 검토와 AI 가 제안한 주소의 실제 조회, `미조회` 링크 표시 |
| `test_real_sdk_flow.py` | 실제 google-genai SDK 와 로컬 가짜 Gemini 서버로 데이터셋·논문 검토를 처음부터 끝까지 실행(SDK 가 없으면 건너뜀) |
| `test_license_check.py` | 비교할 저장소 선택, 라이선스 비교 결과, 변경 기록과 조회 실패 시 이전 값 유지 |
| `test_workflow_steps.py` | 검토 워크플로의 셸 단계를 가짜 `gh` 로 실제 실행 — 성공·실패·중단 어느 경우에도 이슈에 결과와 올바른 라벨이 남음 |
| `test_export_pipeline.py` | 댓글 일괄 조회와 대체 경로, 비정상 감소 차단, 푸시 충돌 재시도(로컬 git 원격), 자동 재시도 대상 선정 |
| `test_document_links.py` | 문서의 상대 링크가 실제 파일과 제목을 가리키는지 확인 |
| `test_color_contrast.py` | 두 테마의 글자·배경 명암비(WCAG AA) |
| `test_homepage_smoke.py` | 실제 Chrome 으로 모든 메뉴와 표의 정렬·필터·공유 링크·CSV, 휴대폰 폭에서 가로 넘침이 없는지 확인(Chrome 이 없으면 건너뜀) |

GitHub 이나 Gemini 에 접속하지 않습니다. CI(`tests.yml`)는 여기에 더해 `actionlint` 로 워크플로 문법을
검사하고, 도구가 없어 건너뛰는 테스트가 있으면 실패로 처리합니다(`REQUIRE_ALL_TESTS=1`).

검토에 쓰는 SDK 는 `scripts/requirements.txt` 에 확인된 버전으로 고정돼 있습니다. 새 버전은 Dependabot 이 매달 PR 로 제안하며,
CI 가 통과한 PR 만 병합하세요.

## 참고

- 검토 지침(시스템 프롬프트)은 `prompt-book/system_prompt_dataset_review_base.md` 에서 수정할 수 있습니다.
- Gemini의 Google 검색 그라운딩을 사용하므로 검토 결과에는 참조한 공식 출처 URL이 함께 첨부됩니다.
  그라운딩을 쓸 수 없으면(무료 키) 요청 URL·공개 API 에서 직접 조회한 자료가 근거로 첨부됩니다.
  환경변수: `GEMINI_GROUNDING=off`(그라운딩 시도 생략), `EVIDENCE_PRIMARY_SOURCES=0`(1차 자료 조회 끄기),
  `GITHUB_TOKEN`(GitHub API 한도 확보; Actions 에서는 자동 주입). 로그의 `[diag] primary_evidence` 줄에서 조회 결과를 확인합니다.
- Actions 로그의 `[diag] finish_reason=... prompt=... output=...` 줄에서 토큰 사용량과 종료 사유를
  확인할 수 있어, 응답이 비거나 잘릴 때 원인을 진단할 수 있습니다.
- API 키 동작 확인은 `tools/gemini_api_key_test.sh` 로 테스트할 수 있습니다.
- 검토 결과 맨 위에는 요청자에게 바로 복사·회신할 수 있는 **`종합의견`**(라이선스·수집방법·개인정보
  3줄 요약 + 리스크 결론)이 표시되며, 상세 분석·소송·근거 섹션은 그 아래 표준 Markdown 헤딩(`##`)으로 펼쳐 정리됩니다(접기 없음).
