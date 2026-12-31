<div align="center">

<img src="docs/beagle-sniff.gif" alt="똘똘이 비글(Beagle) 마스코트" width="150" height="150" />

# 🐶 똘똘이 비글 · Beagle

**오픈 데이터셋 법적 리스크 검토 에이전트**

**한국어** · [English](README.en.md)

<em>데이터셋을 <b>킁킁</b>대며 라이선스·수집방식·개인정보·소송 <b>리스크를 찾아내는 탐지견</b> 🔍</em>

</div>

오픈 데이터셋의 **라이선스 · 데이터 생성/수집 방식 · 개인정보 포함 여부 · 소송 리스크**를
GitHub 이슈로 요청하면 **Gemini** 가 자동 검토해 결과를 이슈 댓글로 등록합니다. 검색 그라운딩은 유료 키에서만 가능하며, 무료 키에서는 공식 URL·공개 API 를 직접 조회한 1차 자료를 근거로 사용합니다([상세](documents/models-and-quota.md#-무료-키로-웹검색-그라운딩이-가능한가-2026-11-실측)).
백엔드 서버 없이 **GitHub Pages + Actions + Google AI Studio 무료 API** 만으로 동작합니다.

> 본 검토는 **회사 내부의 사전 리스크 검토용 참고 자료**이며, 법률 자문이나 법적 판단을 대체하지 않습니다.

---

## 🚀 빠른 시작 (Getting Started)

배포·운영에 필요한 최소 단계입니다. 각 단계의 상세·확인 방법은 **[설정 가이드](documents/setup.md)** 를 보세요.

### 1. Gemini API 키 등록
[AI Studio](https://aistudio.google.com/apikey) 에서 무료 키를 발급받아(카드 등록 불필요),
저장소 **Settings → Secrets and variables → Actions → Secrets** 에 등록합니다.
- Name: `GEMINI_API_KEY` / Value: 발급받은 키

무료 쿼터 자동 전환을 위해 추가 키를 `GEMINI_API_KEY_<이름>` 형식(예:
`GEMINI_API_KEY_AIGOVSENSING`, `GEMINI_API_KEY_LEEMGS`)으로 등록할 수 있습니다. 시도 순서는
[`prompt-book/gemini-api-keys.json`](prompt-book/gemini-api-keys.json)의 `order` 목록이
**단일 출처**이며, Actions는 이 순서로 시도하고 한 키의 쿼터가 소진되면 다음 키로 자동 전환합니다.
실패 댓글에는 **Secret 변수명만** 남기며 API 키 값은 노출하지 않습니다.
같은 키 값이 여러 Secret 이름에 등록되어 있어도 설정된 슬롯을 빠짐없이 점검할 수 있도록
각 이름을 순서대로 시도합니다.

> **키를 새로 추가하려면 아래를 함께 갱신하세요.** ① 저장소 Secret 에 `GEMINI_API_KEY_<이름>` 등록 →
> ② `prompt-book/gemini-api-keys.json` 의 `order` 에 그 이름 추가 → ③ 키를 쓰는 네 워크플로 yml
> (`dataset-review.yml`, `paper-review.yml`, `review-watchdog.yml`, `gemini-probe.yml`)의 `env:` 에 `<이름>: ${{ secrets.<이름> }}` 한 줄 추가.
> (GitHub 는 secret 값을 동적 이름으로 주입하지 못하므로 ③의 yml 매핑이 반드시 필요합니다.)

> 모델은 기본값 `gemini-flash-latest`(최신 Flash)로 자동 동작합니다. 그 외 변수는 전부 **선택**입니다 →
> [모델·쿼터 가이드](documents/models-and-quota.md). 무료 티어에서 3.x 결과를 받는
> [하이브리드 2패스](documents/models-and-quota.md#무료로-3x-결과-받기--하이브리드-2패스-gemini_writer_model)도 여기 있습니다.

#### Gemini 검색 그라운딩을 쓸 수 없을 때 (무료 키 기본 동작)

무료 키로는 Google Search 그라운딩을 쓸 수 없습니다(2026-11 실측: 3.x 무료 한도 0, 2.5 신규 퇴역).
이때 검토를 중단하거나 근거 없이 쓰지 않고, 프로그램이 **요청에 포함된 URL과 공개 API
(Hugging Face · GitHub LICENSE/README · arXiv · Zenodo · Crossref · 홈페이지 · Wikipedia)에서 1차 자료를
직접 조회**해 `[N]` 근거로 모델에 제공합니다(`scripts/evidence_sources.py`, 키 불필요). 결과 하단에
"📚 직접 조회한 근거 자료" 목록이 붙고, 조회하지 못한 사항(특히 소송·최신 논란)은 "확인 불가"로 표시됩니다.
무료 키 환경에서는 저장소 변수 `GEMINI_GROUNDING=off` 를 지정하면 429만 소모하는 그라운딩 시도를 건너뛰어
더 빨라집니다(유료 키를 쓰면 지정하지 마세요). 상세·실측표는
[모델·쿼터 가이드](documents/models-and-quota.md#-무료-키로-웹검색-그라운딩이-가능한가-2026-11-실측).

**(선택) 외부 검색 보강** — 모든 Gemini 검색 그라운딩 호출이 실패해도 검토를 중단하지 않습니다.
기존 Google Programmable Search 사용자는 Actions에 `GOOGLE_SEARCH_API_KEY` Secret과
`GOOGLE_SEARCH_ENGINE_ID` Variable을 등록해 두면, 프로그램이 **Google Custom Search JSON API로
라이선스·개인정보·최신 소송/논란을 별도 검색**하고 그 결과의 제목·요약·URL만 PLAIN Gemini 모델에
근거로 제공합니다. `GOOGLE_SEARCH_MAX_QUERIES`(기본 `3`, 범위 `1`~`3`)로 검토당 검색량도 제한할 수
있습니다.

> 이 경로는 검색 결과 요약을 이용하는 최후 폴백이며 원문 전체 검증을 대체하지 않습니다. 결과에도
> `PLAIN + 외부 Google 검색` 경고와 실제 출처 링크가 표시됩니다. Google의 신규 사용자 제한·종료
> 일정과 설정 절차는 [외부 Google 검색 보강 설정](documents/setup.md#1-1-외부-google-검색-보강-설정-선택기존-사용자-전용)을
> 반드시 확인하세요.

### 2. 라벨 생성 (필수 ⚠️)
이슈 폼은 **이미 존재하는 라벨만** 자동 적용합니다. `dataset-review` 라벨이 없으면 워크플로가 `Skipped` 됩니다.
`gh` CLI로 한 번에 생성:

```bash
R=<owner>/<repo>
gh label create dataset-review --repo $R --color 1d76db --description "데이터셋 검토 요청 (트리거)" --force
gh label create paper-review   --repo $R --color 8250df --description "연구논문 검토 요청 (트리거)" --force
gh label create reviewing      --repo $R --color fbca04 --description "검토 진행 중" --force
gh label create reviewed       --repo $R --color 0e8a16 --description "검토 완료" --force
gh label create review-failed  --repo $R --color d73a4a --description "검토 실패" --force
gh label create rerun-review   --repo $R --color 5319e7 --description "재검토 강제 실행" --force
```

### 3. Pages · Actions 권한
- **Settings → Pages → Deploy from a branch → `main` / `/docs`** (입력·결과 홈페이지 배포)
- **Settings → Actions → General → Workflow permissions → Read and write** (이슈 댓글·라벨용)

### 4. 검토 요청 → 자동 검토
배포된 홈페이지(`https://<owner>.github.io/<repo>/`)의 **검토 요청** 탭에서 데이터셋 정보를 입력하면
GitHub 이슈가 생성되고, Actions 가 **1~3분 내** 검토 보고서를 이슈 댓글로 등록합니다.
→ 자세한 사용법·결과 열람·재검토는 **[사용 가이드](documents/usage.md)**.

### 로컬에서 한 번 실행해 보기

```bash
pip install -r scripts/requirements.txt
export GEMINI_API_KEY=...            # AI Studio 키
export ISSUE_TITLE="[데이터셋검토] CelebA"
export ISSUE_BODY="### 데이터셋 명칭

CelebA

### 공식 홈페이지 / 저장소 URL

https://mmlab.ie.cuhk.edu.hk/projects/CelebA.html"
python scripts/dataset_review.py     # review.md 생성
```

키가 정상인지 먼저 확인: `./tools/gemini_api_key_test.sh <API_KEY>` → 초록색 ✓.
키×모델별 도구(그라운딩·URL 읽기) 사용 가능 여부는 Actions 의 **Gemini 도구 사용 가능 여부 진단**(수동 실행,
`tools/gemini_capability_probe.py`)으로 실측할 수 있습니다(키 값은 출력하지 않음).

---

## 📚 문서 (Documentation)

세부 내용은 [`documents/`](documents/) 폴더로 분리했습니다.

| 문서 | 내용 |
| --- | --- |
| [설정 (Setup)](documents/setup.md) | API 키·라벨·Pages·Actions 권한·접근 암호·재배포 등 1회 설정 상세 |
| [사용 (Usage)](documents/usage.md) | 검토 요청·결과 열람·대시보드·재검토, 입력 팁, 논문(arXiv) 분석 방식, CSV 내보내기, **다른 Markdown 페이지로 옮기기(명령줄 변환)**, 라벨 |
| [구조와 동작 (Architecture)](documents/architecture.md) | 데이터 흐름·동작 흐름 다이어그램, 설계 특징, 자의적 해석 금지 원칙, 구성 요소 |
| [모델·무료 쿼터·비용 (Models & Quota)](documents/models-and-quota.md) | 무료 운영 설계, 모델 선택/폴백, 무료 티어 모델, 503 자동 복구, **하이브리드 2패스**, 예상 비용 |
| [소송 리스크 검토](documents/litigation.md) | AI 학습 데이터 무단 활용 소송 조사·근거 강도 분류 방식 |
| [트러블슈팅](documents/troubleshooting.md) | 검토 미실행·`review-failed`·GitHub API 403 등 문제 해결 |
| [로컬 실행 / 개발](documents/development.md) | 로컬 실행법, 시스템 프롬프트 수정, 진단 로그 |
| [영어 지원 (English)](documents/i18n.md) | 홈페이지 `한국어 \| English` 전환, 영어 이슈 양식, 번역 사전 관리 (영어 검토 결과 출력은 기본 꺼짐 — 결과는 한국어만 게시, `REVIEW_ENGLISH_OUTPUT=1` 로 활성화) |

**검토 유형 2가지:** 데이터셋 검토(`dataset-review` 라벨)와 연구논문 법무 검토(`paper-review` 라벨)를
제공하며, 홈페이지 상단의 **🗂️ 데이터셋 / 📄 논문** 전환 버튼으로 각 요청 폼·결과 목록을 이용합니다.

## 🔗 링크

- 공식 홈페이지(데모): <https://aigovsensing.github.io/dataset-review/>
- 저장소: <https://github.com/aigovsensing/dataset-review>

## 라이선스

이 프로젝트는 [Apache License 2.0](LICENSE) 하에 배포됩니다.

> 🍺 **The Beer Clause (선택 사항, 법적 효력 없음):**
> 이 프로젝트가 마음에 들고 언젠가 제작자를 만나게 된다면, 맥주 한잔 사주셔도 좋습니다.
> 물론 의무는 아닙니다 — 정식 라이선스는 위의 Apache 2.0 입니다. 🍻
> _("법적 리스크 검토" 도구가 법적으로 모호한 Beerware를 쓸 수는 없어, 안전한 Apache 2.0 에 재미만 얹었습니다.)_
