[← README](../README.md)

# 구조와 동작 (Architecture)

<sub>문서: **architecture** · [setup](setup.md) · [usage](usage.md) · [models-and-quota](models-and-quota.md) · [litigation](litigation.md) · [troubleshooting](troubleshooting.md) · [development](development.md)</sub>

---

## 🧩 한눈에 보기

**사용자 입력 → GitHub 이슈 → 자동 검토(Gemini) → 결과 열람** 이 하나의 서버리스 파이프라인으로 연결됩니다.

```mermaid
flowchart LR
    U(["👤 사용자"]) -->|"정보 입력"| FORM["📝 검토 요청 폼<br/>docs/ 홈페이지"]
    FORM -->|"이슈 폼 prefill"| ISSUE["🗂️ GitHub 이슈<br/>dataset-review 라벨"]
    ISSUE -->|"생성 감지"| ACT["🤖 Actions · dataset_review.py<br/>Gemini + Google 검색 · 1회"]
    ACT -->|"검토 보고서 등록"| COMMENT["💬 이슈 댓글<br/>+ reviewed 라벨"]
    COMMENT -->|"열람"| BOARD["📋 결과 게시판<br/>검색 · 페이지네이션"]
    BOARD --> U
    classDef ai fill:#fff3cd,stroke:#e0a800,color:#111;
    classDef gh fill:#dbeafe,stroke:#3b82f6,color:#111;
    class ACT ai;
    class ISSUE,COMMENT gh;
```

| 컴포넌트 | 역할 | 한 줄 설명 |
| --- | --- | --- |
| [`docs/`](../docs/) | 🖥️ 입력·열람 | 검토 요청 폼 + 결과 게시판(검색·페이지네이션·낮밤 테마·접근 암호 게이트(기본 꺼짐)) |
| [`.github/ISSUE_TEMPLATE/`](../.github/ISSUE_TEMPLATE/dataset-review.yml) | 📨 접수 | 홈페이지가 prefill 하는 검토 요청 이슈 폼 |
| [`.github/workflows/`](../.github/workflows/dataset-review.yml) | ⚙️ 자동화 | 이슈 감지 → 검토 실행 → 결과 댓글·라벨 처리(무료 쿼터 보호 포함) |
| [`scripts/dataset_review.py`](../scripts/dataset_review.py) + [`system_prompt_dataset_review_base.md`](../prompt-book/system_prompt_dataset_review_base.md) | 🤖 검토 엔진 | Gemini **호출 1회(보통)**로 라이선스·수집방식·개인정보·소송 리스크 분석(유료 키: 구글 검색 그라운딩 / 무료 키: 1차 자료 직접 조회 근거) |
| [`scripts/evidence_sources.py`](../scripts/evidence_sources.py) | 📚 근거 수집 | 그라운딩 불가 시 요청 URL·공개 API(HF·GitHub·arXiv·Zenodo·Crossref·Wikipedia)에서 원문을 직접 조회(SSRF 차단·프롬프트 인젝션 방어 포함) |
| [`scripts/source_check.py`](../scripts/source_check.py) | 🔗 출처 확인 | 검토에 적힌 링크가 열리는지, 논문 링크가 다른 논문을 가리키지 않는지 확인(집계 때마다 새 링크와 확인할 때가 된 링크만, 실패해도 집계에는 영향 없음) |
| [`scripts/build_feed.py`](../scripts/build_feed.py) | 📡 구독 피드 | 집계에서 최근 검토 50건을 `docs/data/feed.xml`(Atom)로 만듦(집계 때마다, 외부 접속 없음, 실패해도 집계에는 영향 없음) |
| [`scripts/license_check.py`](../scripts/license_check.py) | 📜 라이선스 대조 | 검토에 적힌 라이선스를 Hugging Face 저장소의 현재 표시와 비교(집계 때마다 실행, 저장소 조회는 하루 1회, 실패해도 집계에는 영향 없음) |

## 🔄 데이터 흐름 (Data Flow)

이슈 하나가 생성되어 검토 결과가 등록되기까지의 상호작용 순서입니다.

```mermaid
sequenceDiagram
    actor U as 👤 사용자
    participant H as 📝 docs/ 홈페이지
    participant I as 🗂️ GitHub 이슈
    participant A as ⚙️ GitHub Actions
    participant G as 🤖 dataset_review.py · Gemini

    U->>H: ① 데이터셋 정보 입력 (명칭·논문·소송 URL)
    H->>I: ② 이슈 폼 prefill → 이슈 생성 (dataset-review 라벨)
    I->>A: ③ opened 이벤트로 워크플로 트리거
    Note over A: 작성자 권한 검사 없음 — 누구나 요청 가능<br/>(dataset-review 라벨 이슈면 자동 실행)
    A->>I: ④ reviewing 라벨 + "검토 시작" 댓글
    A->>G: ⑤ scripts/dataset_review.py 실행
    G->>G: ⑥ Gemini 1회 호출 (Google 검색 그라운딩)<br/>그라운딩 불가(무료 키) 시 → 1차 자료 직접 조회 + PLAIN 생성<br/>MAX_TOKENS 잘림 시 1회 자동 재생성
    alt 검토 성공
        G->>I: ⑦ 검토 보고서 댓글 등록 + reviewed 라벨
    else 검토 실패 (쿼터/오류)
        G->>I: ⑦′ 실패 안내 댓글 + review-failed 라벨
    end
    U->>I: ⑧ 결과 열람 (홈페이지 게시판 또는 이슈 댓글)
    Note over U,I: 재검토가 필요하면 /재검토 댓글을 달아 다시 실행
```

> **핵심 원칙**: *검토는 자동, 최종 판단의 책임은 사람.* 본 검토는 참고 자료이며 법률 자문을
> 대체하지 않습니다. 무료 티어 보호를 위해 검토 1건당 Gemini 호출은 **보통 1회**(재시도·폴백 때 증가)이고, 실패는
> `review-failed` 라벨로 명확히 표시되며 재검토는 `/재검토` 댓글이나 `rerun-review` 라벨로만 실행됩니다.

## ⚙️ 동작 흐름 (Operation Flow)

이슈가 생성된 뒤 **어떤 조건·분기로 검토가 실행되는지**(운영 관점)를 나타냅니다.
(컴포넌트 간 상호작용 순서는 위 **데이터 흐름** 시퀀스 다이어그램을 참고하세요.)

```mermaid
flowchart TD
    A(["이슈 생성 또는 라벨 이벤트"]) --> B{"검토 요청 라벨 있음"}
    B -->|"아니오"| X["건너뜀"]
    B -->|"예"| D{"검토 트리거 이벤트"}
    D -->|"아니오"| X3["건너뜀"]
    D -->|"예"| E["reviewing 라벨 · 검토 시작 댓글"]
    E --> F["dataset_review.py · Gemini 모델 체인 호출"]
    F --> G{"응답 성공"}
    G -->|"429 · 사용 불가"| H{"다음 모델 있음"}
    H -->|"예"| F
    H -->|"아니오"| FAIL["review-failed 라벨 · 실패 댓글"]
    G -->|"예"| I{"출력 잘림 MAX_TOKENS"}
    I -->|"예 · 1회 재생성"| F
    I -->|"아니오"| J["reviewed 라벨 · 검토 보고서 댓글"]
    J --> K(["홈페이지·이슈 열람 · CSV 집계"])
```

- **트리거 판정(누구나 사용 가능)**: ① `dataset-review` 라벨 + ② `opened`(신규)·`rerun-review` 라벨·`/재검토` 댓글(작성자·구성원) 이벤트
  — **둘 다 충족**하면 작성자 권한과 무관하게 검토를 실행합니다. 작성자 권한(`author_association`)
  검사는 하지 않으므로 외부인 이슈도 자동 검토됩니다.
- **모델 폴백**: `gemini-flash-latest` → `gemini-3.7-flash` → `gemini-3.6-flash` → `gemini-3.5-flash` → `gemini-3.5-flash-lite` → `gemini-3.1-flash-lite` → `gemini-2.5-flash` (품질 우선 → 안정성 하강).
  `429`(쿼터 소진)·사용 불가면 다음 모델로 자동 폴백합니다. 별칭 호출이 실패해도 **최신 세대(`gemini-3.7-flash`/`gemini-3.6-flash`)를 명시적으로 시도**해 2.5 로 내려가기 전 최신 세대를 최대한 유지합니다. 모두 실패하면 [검색 없는 검토](models-and-quota.md#모든-그라운딩이-실패할-때--plain-최후-폴백)로 넘어갑니다(무료 키는 대부분 이 경로).
- **잘림 대응**: 출력이 `MAX_TOKENS`로 잘리면 같은 모델로 **1회 재생성**합니다. 다시 만들지 못하면 판정이 적힌 잘린 답을 안내와 함께 씁니다.
- **판정 없는 답**: 비었거나 거절했거나 판정 전에 끊긴 답은 게시하지 않고 다음 모델로 넘어갑니다. 모든 모델이 그러면 `검토 실패`로 남겨 다음 날 다시 시도합니다(논문을 두 모델이 거절한 경우는 제외).
- **결과 분기**: 성공 → `reviewed` 라벨 + 검토 보고서 댓글 / 실패(모든 모델 쿼터 소진 등) →
  `review-failed` 라벨 + 실패 댓글(`/재검토` 댓글로 재시도).

### 설계 특징

- **백엔드 서버 없음**: 정적 홈페이지 + GitHub 이슈 폼 + GitHub Actions로만 동작합니다.
- **API 키 노출 없음**: Gemini API 키는 GitHub Secrets에만 저장됩니다.
- **완전 무료**: GitHub Pages / Actions 무료 티어 + Google AI Studio 무료 API.
- **AI 호출 최소화 설계**: 검토 1건당 Gemini 호출은 **보통 1회**이며, 그 외 모든 기능
  (이슈 파싱, 보고서 정리, 인용 링크, 결과 목록 등)은 AI 없이 일반 코드로 동작합니다.
  → 자세한 내용은 [무료 Gemini API 안정 운영](models-and-quota.md#-무료-gemini-api-안정-운영-호출-최소화-설계) 참고.
- **논문 기반 분석**: 이슈에 논문 주소(예: `arxiv.org/abs/...`)를 입력하면 Gemini 가 Google
  검색 그라운딩으로 해당 논문과 공식 자료를 찾아 라이선스·데이터 수집 방법을 분석하고, 근거
  문장을 출처와 함께 인용합니다. 논문 검토 결과에는 Abstract 기반의 **논문 초록**과 외부·자체 생성
  데이터셋별 **실험 사용 목적**(학습·검증·평가·벤치마크 등)도 근거 위치와 함께 출력합니다.
- **LLM 생성 데이터 검토**: 데이터가 LLM으로 생성되었다면 서비스명뿐 아니라 공식 자료에서 확인되는
  실제 모델명·버전을 밝히고, 제공사의 공식 이용약관과 모델 라이선스를 근거로 데이터셋 생성·상업적
  이용·재배포 조건 및 약관으로 해소되지 않는 법적 리스크까지 구분해 검토합니다.
- **⛔ 자의적 해석 금지 · 문장별 출처**: 법적 리스크 검토이므로 근거 없는 해석·추리를 사실처럼
  쓰지 않습니다. 데이터셋·논문 검토 **양쪽 시스템 프롬프트**에 강제되어 있습니다(아래 원칙 참고).

### ⛔ 자의적 해석 금지 · 문장별 출처 링크 (검토 신뢰성 핵심)

법적 리스크 판단이므로 **출처 없는 자의적 해석·추리 문구를 사실처럼 서술하는 것을 금지**합니다.
이 원칙은 **데이터셋 검토([`system_prompt_dataset_review_base.md`](../prompt-book/system_prompt_dataset_review_base.md))와
논문 검토([`system_prompt_paper_review.md`](../prompt-book/system_prompt_paper_review.md)) 프롬프트에 동일하게**
반영되어 있습니다.

- **인용 ≠ 해석**: 큰따옴표(`"..."`) 원문 인용은 **출처(데이터셋 카드·문서·논문 원문)에 그 문장이
  실제로 존재할 때만** 사용합니다. 없는 문구를 지어내 `"…로 명시되어 있습니다"`처럼 쓰지 않으며,
  모델의 종합·추정은 `추정:`으로 **해석임을 명시**합니다.
- **사용자 입력(prompt)은 근거가 아님**: `[prompt]`·"요청에 따르면" 등을 근거로 쓰지 않습니다.
  근거는 오직 Google 검색으로 확인한 공식 자료 URL(또는 논문 원문 위치)입니다.
- **출처에 없으면 지어내지 않음**: 데이터셋 카드/README·논문에 해당 설명이 없거나 비어 있으면
  "공식 설명 없음"이라고 사실 그대로 적고 **"확인 불가"**로 판정합니다.
- **문장 말미 출처 표기**: 각 항목의 `확인 결과`(논문은 `Reason`·`Result`) 등 **사실을 주장하는
  모든 문장 끝에 실제 출처 URL `([출처](URL))`(논문은 위치 `p.N/섹션` 또는 URL)을 표기**합니다.
  뒷받침 출처가 없으면 표기 대신 **"확인 불가"**로 둡니다.
- **검증 불가한 서술은 쓰지 않음**: 공식 출처로 확인되지 않는 내용은 서술 대신 "확인 불가"로 대체합니다.

> 배경: 초기에 모델이 데이터셋 카드에 없는 요약 문구를 인용처럼 서술하거나 `[prompt]`를 근거로
> 표기하는 사례가 있어, 위 규칙을 두 검토 프롬프트에 명시적으로 추가했습니다.

## 구성 요소

| 경로 | 설명 |
| --- | --- |
| `docs/` | GitHub Pages로 배포되는 입력 홈페이지 (`index.html`, `app.js`, `style.css`, `config.js`) |
| `.github/ISSUE_TEMPLATE/dataset-review.yml` | 검토 요청 이슈 폼 (홈페이지가 이 폼을 prefill) |
| `.github/workflows/dataset-review.yml` | 이슈 생성 시 검토를 실행하는 GitHub Actions 워크플로 |
| `.github/workflows/export-reviews.yml` | 검토 결과를 CSV/JSON 으로 집계·커밋하는 워크플로(검토 완료 시·라벨 변경 시·매일·수동) |
| `scripts/post_result.sh`, `scripts/finish_labels.sh` | 두 검토 워크플로가 함께 쓰는 결과 댓글 등록(재시도·중복 방지)과 상태 라벨 정리 |
| `.github/workflows/review-watchdog.yml` + `scripts/review_watchdog.py` | 실행되지 않았거나 실패한 최근 이슈를 하루 한 번 자동 재시도 |
| `.github/workflows/recheck-unsourced.yml` + `scripts/recheck_unsourced.py` | 근거가 없거나 라이선스·출처·항목 판단이 어긋나거나 내용 점검에 걸린 예전 검토를 골라 다시 검토(수동 실행은 기본 `dry_run`, 저장소 변수 `RECHECK_PER_DAY` 를 적으면 매일 자동) |
| `scripts/paper_source.py` | 논문 PDF 확보(첨부·모든 URL·페이지가 안내한 PDF·같은 제목의 arXiv)와 원문을 읽었는지 판단 |
| `scripts/gemini_health.py` | Gemini 키가 유효하고 검토용 모델이 아직 제공되는지 매일 점검(`review-watchdog.yml`). 생성 쿼터를 쓰지 않음 |
| `scripts/site_health.py` | 홈페이지가 열리고, 브라우저에서 결과 표가 실제로 그려지고, 집계가 36시간 이내인지 매일 점검(`review-watchdog.yml`). 문제가 있으면 실행이 실패로 표시됨 |
| `scripts/commit_data.sh` | 집계 파일만 커밋·푸시(다른 커밋과 겹치면 그 위에 다시 얹어 재시도, 시각만 바뀌었으면 3시간에 한 번만 저장) |
| `scripts/dataset_review.py` | Gemini 호출 + 검토 보고서 생성 스크립트 |
| `scripts/export_dataset_reviews.py` | 검토 결과 이슈를 파싱해 `docs/data/reviews.csv`·`reviews.json` 생성 |
| `.github/workflows/paper-review.yml` + `scripts/paper_review.py`, `scripts/export_paper_reviews.py` | 논문 검토 실행과 집계(`docs/data/papers.csv`·`papers.json`) |
| `scripts/content_check.py` | 검토문을 규칙으로 훑어 빠지거나 서로 맞지 않는 곳을 표시(판정은 바꾸지 않음) |
| `scripts/courtlistener.py` | 토큰이 있으면 데이터셋 이름으로 미국 소송 기록 후보를 조회 → [소송 문서](litigation.md) |
| `scripts/review_translate.py` | 영어 요청 판별과 영어 번역(기본 꺼짐) → [영어 지원](i18n.md) |
| `prompt-book/system_prompt_dataset_review_base.md` | 법적 리스크 검토 에이전트 시스템 프롬프트(검토 지침) |
| `scripts/evidence_sources.py` | 그라운딩 없이 근거를 모으는 1차 자료 직접 조회(HF·GitHub·arXiv·Zenodo·Crossref·홈페이지·Wikipedia). 긴 문서는 라이선스 절을 먼저 발췌하고, 이용 신청이 필요한 저장소는 공개 페이지를, `license: other` 는 전용 약관 원문을 읽는다. 주소가 없으면 이름이 비슷한 저장소·논문을 찾아 "공식 여부 미확인" 후보로 제공. 요청에 적힌 주소를 읽지 못하면 댓글에 📭 로 표시 |
| `tools/gemini_api_key_test.sh` | Gemini API 키 동작을 curl 로 확인하는 진단 스크립트 |
| `tools/gemini_capability_probe.py` + `.github/workflows/gemini-probe.yml` | 키×모델별 그라운딩·URL 읽기 가능 여부 실측(수동 실행, 키 값 미출력) |
