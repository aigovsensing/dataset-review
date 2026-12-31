[← README](../README.md)

# 사용 방법 · 결과 내보내기 · 라벨 (Usage)

<sub>문서: [architecture](architecture.md) · [setup](setup.md) · **usage** · [models-and-quota](models-and-quota.md) · [litigation](litigation.md) · [troubleshooting](troubleshooting.md) · [development](development.md)</sub>

---

## 사용 방법

1. **검토 요청** — 홈페이지(GitHub Pages)의 **검토 요청** 탭에서 데이터셋 명칭(필수)과
   논문 주소, 공식 홈페이지, 관련 소송 URL 등을 입력하고 **"검토 요청 (GitHub 이슈 생성)"**
   버튼을 누릅니다. 폼 내용이 미리 채워진 GitHub 이슈 작성 페이지가 열리며, 여기서
   **Create issue** 를 눌러야 이슈가 실제로 생성됩니다. (GitHub 로그인 필요)
   - ♻️ **중복 방지**: 같은 데이터셋 명칭이 이미 검토되어 이슈로 등록되어 있으면, 홈페이지가
     신규 이슈 작성 페이지를 열지 않고 **기존 이슈 주소**를 안내합니다. 다시 검토하려면
     안내된 이슈에 `/재검토` 댓글을 다세요(중복 검토·쿼터 낭비 방지).
     동명의 다른 데이터셋이라면 안내창의 **‘그래도 새 이슈로 요청’** 으로 새로 등록할 수 있습니다.
2. **자동 검토** — 이슈가 생성되면 GitHub Actions 가 즉시 실행됩니다. 별도의 승인 절차나
   작성자 권한 제한이 **없으며**, 누구나 연 이슈가 자동으로 검토됩니다. 보통 1~3분 뒤
   검토 보고서가 이슈 댓글로 등록되고 `reviewed` 라벨이 붙습니다.
   - ⚠️ 개방형 운영이므로 외부인의 무분별한 이슈가 Gemini 무료 쿼터를 소진할 수 있습니다.
     제한이 필요하면 워크플로의 `author_association` 게이트를 복구하세요.
3. **결과 열람** — 홈페이지의 **검토 결과** 탭 또는 GitHub 이슈에서 직접 확인합니다.
   보고서 최상단의 **종합의견**은 요청자에게 그대로 복사·회신할 수 있는 요약문입니다.
   - 🔍 **검색**: 데이터셋 명칭·제목으로 목록을 필터링할 수 있습니다.
   - 📄 **게시판/페이지네이션**: 기본 한 페이지 10건씩 보이며, **페이지당 개수**를
     5·10·15·20·30·50·100 중에서 고르고 이전/다음으로 페이지를 넘길 수 있습니다.
   - 🏷️ **판정·상태**: 목록에서 판정을 바로 확인하고, 상태(완료·검토 중·대기·실패)로 거를 수 있습니다.
   - ⚖️ **소송 미확인**: "사용 가능" 판정이지만 소송 여부를 조사하지 못한 검토에 붙는 표시입니다. 사용 전에 관련 소송을
     따로 확인하세요.
   - 📊 **대시보드**: **대시보드** 탭에서 검토 현황을 한눈에 봅니다. 판정별 건수(사용 가능/
     추가 검토 필요/사용 비권고), **내부 판단 분포 도넛**, **검토 항목별(라이선스·수집·개인정보)
     리스크 스택 막대**, **검토 추이**, 그리고 데이터셋별 표에서 행을 펼치면 종합의견의
     **확인 결과 · 내부 판단 · 판단 근거**를 열람할 수 있습니다(판정 필터·검색·게시판 지원,
     기본 5건/페이지, 5·10·15·30·50·70·100 선택). 집계 데이터(`docs/data/reviews.json`)는
     만족도 레이블 변경 시 자동 반영되며, 매일 정기 갱신도 실행됩니다.
   - ⚖️ **소송·분쟁이 보고된 데이터셋 현황**: **소송**(이 데이터셋의 이용이 문제된 소송), **관련 소송**(직접 소송은
     미확인, 원본·유사 데이터나 모델의 소송), **분쟁 이력**(경고장·삭제 요청 등)을 구분해 표시하며 종류로 거를 수 있습니다.
     "웹검색으로 확인되지 않음" 표시가 있으면 사건이 실제로 있는지 직접 확인하세요. 대시보드 상단에 소송·법적 분쟁 이력이 확인된
     데이터셋을 **사건명 · 사건번호 · 원고 · 피고 · 침해 입증 근거 강도(강/중/약)** 표로 모아
     보여줍니다. 행을 펼치면 **법원 · 사건 상태 · 침해 주장 요지 · 원고가 어떻게 알아냈는가(판단
     기준) · 소장 항 번호 · 소장 원문 인용 · 내부 판단 · 판단 근거**까지 열람할 수 있습니다.
     이 정보는 검토 보고서의 「3. 소송 리스크」 섹션에서 자동 파싱되어 집계됩니다.
   - 🔗 **메뉴별 공유 링크**: 탭 우측의 **🔗 공유** 버튼을 누르면 각 메뉴로 바로 열리는
     주소를 복사할 수 있습니다. 주소 끝의 해시로 메뉴가 결정됩니다 —
     `…/#request`(검토 요청) · `…/#results`(검토 결과) · `…/#dashboard`(대시보드) ·
     `…/#how`(이용 안내). 예: `https://aigovsensing.github.io/dataset-review/#dashboard`
   - 🔎 **이미 검토된 데이터셋 안내**: 검토 요청에서 명칭을 입력하면 비슷한 기존 검토와 판정이 바로 표시됩니다
     (`HH RLHF` 와 `hh-rlhf` 처럼 공백·하이픈만 다른 이름은 같은 것으로 봅니다).
4. **재검토** — 입력을 수정했거나 결과가 미흡하면 이슈에 `/재검토`(또는 `/rerun`) 라고 댓글을 다세요. 이슈를 등록한 사람과
   저장소 구성원이 쓸 수 있습니다. 라벨을 붙일 권한이 있으면 `rerun-review` 라벨로도 됩니다.
   해당 이슈만 다시 검토됩니다. (Gemini 호출이 1회 추가되므로 필요할 때만 사용)

### 입력 팁: 논문·공식 URL 을 함께 입력하면 정확도가 올라갑니다

논문 주소(예: `https://arxiv.org/abs/xxxx.xxxxx`), 공식 홈페이지, LICENSE/Terms, GitHub·
Hugging Face 주소를 입력하면 Gemini 가 Google 검색 그라운딩으로 그 자료들을 우선적으로
찾아 라이선스 조항·데이터 수집 방법·개인정보 처리 서술을 원문 근거와 함께 인용합니다.
URL 이 구체적일수록 검토 품질이 올라갑니다. 여러 개는 줄바꿈으로 구분해 입력합니다.

### 논문 검토는 원문을 어떻게 읽나?

논문 검토(`paper-review`)는 [`scripts/paper_source.py`](../scripts/paper_source.py) 가 아래 순서로 PDF 를 찾아 **전문**을 읽습니다.

1. 이슈 본문에 첨부한 PDF
2. 입력란의 **모든 URL**(한 줄에 하나씩, 최대 6개). arXiv·OpenReview·ACL Anthology·CVF 는 PDF 주소로 바꿉니다.
3. 논문 페이지가 안내하는 PDF(`citation_pdf_url`) — Nature·NeurIPS·PMLR 등은 논문 페이지 주소만 넣어도 됩니다.
4. **제목이 정확히 같은** arXiv 공개본(제목을 입력한 경우). 게재본과 판본이 다를 수 있어 결과에 그 경로를 표시합니다.

결과 위쪽의 **📖 원문 확인** 과 집계의 `source_read` 열은 무엇을 읽었는지 나타냅니다.

| 값 | 뜻 |
|---|---|
| `전문` | 논문 PDF 를 읽고 작성 |
| `웹페이지` | PDF 는 없고 페이지에 공개된 내용(초록 등)만 읽고 작성 |
| `미확인` | 원문을 읽었는지 확인되지 않음. 판정을 확정된 것으로 쓰지 말고, 이슈 본문에 PDF 를 첨부한 뒤 `/재검토` 하세요. |

### 데이터셋 검토에서 논문 주소(arXiv)는 어떻게 분석되나?

> **결론부터**: 코드가 arXiv PDF 를 직접 다운로드·파싱하지는 **않습니다.** 그 URL 을 Gemini 에
> 넘겨, **Gemini 가 Google 검색 그라운딩으로 논문을 찾아 분석·인용**하도록 되어 있습니다.

**처리 흐름 (arXiv 주소 입력 시)**

1. **폼에서 URL 추출 (코드, AI 아님)** — [`parse_issue_body()`](../scripts/dataset_review.py#L31)가 이슈 본문의
   `### 논문 주소 (URL)` 섹션을 정규식으로 파싱해 `fields["paper_urls"]` 에 담습니다.
2. **프롬프트에 URL 그대로 삽입** — [`build_user_prompt()`](../scripts/dataset_review.py#L82):
   ```python
   if fields.get("paper_urls"):
       lines.append(f"- 논문 주소: {fields['paper_urls']}")
   ```
   arXiv 전용 처리(PDF 변환·다운로드)는 없습니다. URL 을 텍스트로 넣고, "Google 검색 도구로 논문 등
   공식 자료를 직접 확인 · 이 URL 을 우선 근거로 활용 · 인용 시 출처 URL 함께 제시"라고 지시합니다.
3. **시스템 지침이 논문 활용 방식을 규정** — [`system_prompt_dataset_review.md`](../prompt-book/system_prompt_dataset_review.md#L27):
   *"논문·공식 홈페이지·LICENSE… URL 이 제공되면 Google 검색 도구로 해당 자료를 우선적으로 찾아,
   라이선스 조항·데이터 수집 방법(크롤링·출처·필터링)·개인정보 서술을 원문에서 확인하고 그 문장을
   그대로 인용한다."* → 논문에서 **라이선스 / 데이터 수집 방식 / 개인정보** 3대 항목의 근거를 찾습니다.
4. **Gemini 1회 호출 (google_search 그라운딩)** — [`dataset_review.py`](../scripts/dataset_review.py#L478):
   ```python
   tools = [types.Tool(google_search=types.GoogleSearch())]
   ```
   Gemini 가 이 도구로 arXiv 논문(및 관련 공식 자료)을 **실제 검색·열람해 분석**합니다. 논문 내용을
   이해하는 "분석"은 여기서 일어납니다.
5. **후처리로 인용을 링크화 (코드, AI 아님)** — Gemini 가 근거 문장 끝에 `[cite: N]` 을 붙이면
   ([`system_prompt_dataset_review.md`](../prompt-book/system_prompt_dataset_review.md#L54)), `linkify_citations()` 가 그 번호를 실제
   출처 URL 링크로 변환하고 그라운딩 출처 목록을 결과 하단에 첨부합니다.

**참고 (이력):** 과거 두 방식을 시도했다가 무료 티어 안정성 문제로 되돌렸습니다.
- `url_context` 도구(모델이 PDF 원문을 직접 읽기) → 대용량 논문 PDF 에서 **빈 응답 실패**
- arXiv API 로 초록을 코드로 가져와 주입 → 모델이 초록을 출력에 되풀이하는 **무한 반복 루프**

그래서 현재는 가장 안정적인 **google_search 그라운딩 단독** 방식입니다. 정리하면 — arXiv URL 은
"Gemini 에게 이 논문을 찾아 근거로 쓰라"는 **지시의 입력**으로 쓰이고, 실제 논문 읽기·분석은
Gemini 의 Google 검색 그라운딩이 수행하며, 코드는 그 앞뒤(URL 추출·인용 링크화·출처 첨부)를 담당합니다.

> **무료 키(그라운딩 불가) 경로:** Google Search 그라운딩을 쓸 수 없으면, 위 방식 대신 코드가 입력한 URL(arXiv·
> Hugging Face·GitHub·Zenodo·DOI·홈페이지)과 공개 API 에서 원문 발췌를 직접 가져와 `[N]` 근거로 모델에 제공하고
> (`scripts/evidence_sources.py`), 결과 하단에 "📚 직접 조회한 근거 자료"를 첨부합니다. 위에서 언급한 arXiv 초록 주입
> 루프 문제는 이 경로에서 '신뢰할 수 없는 데이터' 프레이밍과 분량 제한(자료당 2,800자·전체 30,000자)으로 방지합니다.

## 검토 결과 내보내기 (CSV · 대시보드/집계용)

모든 검토 결과를 **CSV/JSON 으로 집계**할 수 있습니다. [`scripts/export_dataset_reviews.py`](../scripts/export_dataset_reviews.py)
가 `dataset-review` 이슈들을 모아 각 검토 댓글에서 구조화 필드를 파싱해
`docs/data/reviews.csv` (Excel 한글 호환 UTF-8 BOM) 와 `docs/data/reviews.json` 을 생성합니다.
JSON에는 실제 집계 완료 시각인 `exported_at`과 검토 결과 배열 `rows`가 저장됩니다.

**컬럼**: `issue, dataset, verdict(판정), model, status, review_confidence(자동리뷰 만족도), license_check/judgment,
collection_check/judgment, privacy_check/judgment, litigation(소송 여부: 있음/해당 없음/미발견/확인 불가), author, created_at, updated_at, url`

- **자동 갱신**: [`export-reviews.yml`](../.github/workflows/export-reviews.yml) 워크플로가 **검토 완료 시 · 이슈 레이블 변경 시 · 매일**(및 수동
  `Run workflow`) 실행되어 CSV 를 커밋합니다. 집계 건수가 갑자기 10% 넘게 줄면 저장하지 않고 기존 데이터를 유지합니다.
- **조건별 다운로드·공유**: 대시보드 **데이터셋별 결과** 표에서 검색·판정·만족도·소송 여부로 거르고 열 제목을 눌러 정렬한 뒤,
  **⬇️ 이 목록 CSV**(보이는 쪽이 아닌 조건에 맞는 전체)나 **🔗 이 화면 링크 복사**(같은 조건으로 열리는 주소)를 사용하세요.
- **다운로드**: 홈페이지 **검토 결과** 탭의 **⬇️ CSV** 버튼(= `data/reviews.csv`) 또는 저장소에서 직접 받습니다.
- **로컬 실행**:
  ```bash
  GITHUB_TOKEN=$(gh auth token) GITHUB_REPOSITORY=<owner>/<repo> python scripts/export_dataset_reviews.py
  ```
- 최신 형식(불릿·4열 표)과 구버전(파이프 표) 검토 댓글을 모두 파싱합니다. 매우 오래된 일부 형식은
  판정·데이터셋만 채워질 수 있으며, 해당 이슈를 재검토하면 항목 필드까지 채워집니다.

## 검토 결과를 다른 Markdown 페이지에 옮기기 (명령줄 변환)

> **2026-11 변경:** 새 검토 결과 댓글은 `<details>`·`<summary>` 접기를 쓰지 않고 표준 Markdown 헤딩(`## ⚖️ 소송 리스크` 등)으로
> 펼쳐 출력합니다(다른 Markdown 뷰어에서도 그대로 보임). 아래 설명은 **이전에 게시된 댓글**을 옮길 때 해당합니다.

이슈 댓글의 검토 결과는 GitHub 이 허용하는 일부 HTML(`<details>`·`<summary>`·`<sub>`·`<code>`·
`<b>`·`<br>`, `&nbsp;`)을 써서 접기·작은 글씨를 표현합니다. 이 원문을 그대로 복사해 다른 웹페이지에
붙여 넣으면 `<details>…</details>` 가 **글자 그대로** 보이는 일이 있습니다. 텍스트로 붙이면 편집기가
태그를 해석하지 않기 때문이고, GitHub 이 렌더링한 HTML 을 붙이더라도 일부 편집기(SunEditor 등)는
`---` 가 만드는 `<hr>` 뒤의 내용을 통째로 버립니다.

옮길 때는 아래 변환기로 **HTML 이 전혀 없는 순수 Markdown** 으로 바꿔 붙여 넣으세요.

```bash
# 이슈의 최신 검토 결과 댓글을 받아 바로 변환 (공개 저장소는 토큰 불필요)
python scripts/portable_markdown.py --issue 350 -o 350.md

# 이미 복사해 둔 파일/클립보드 내용 변환
python scripts/portable_markdown.py review.md > portable.md
pbpaste | python scripts/portable_markdown.py -        # macOS 클립보드
```

| GitHub 댓글(HTML) | 변환 결과(순수 Markdown) |
| --- | --- |
| `<img src="…" alt="…">` | `![…](…)` |
| `<details><summary>⚖️ 소송 리스크</summary> … </details>` | `### ⚖️ 소송 리스크` + 본문 (접기 대신 펼친 제목) |
| `<sub>…</sub>` | `*…*` (기울임) |
| `<code>…</code>` / `<b>…</b>` | `` `…` `` / `**…**` |
| `<br>` / `&nbsp;` | 줄바꿈(인용문 `>` 유지) / 공백 |

- 태그 안의 둥근 따옴표(`“ ” ‘ ’`)는 자동으로 곧은 따옴표로 고친 뒤 변환합니다(본문 문장은 그대로).
- 표·링크·인용문·목록 등 순수 Markdown 부분은 바꾸지 않습니다.
- GitHub 이슈 댓글 자체는 그대로 두므로, GitHub 에서는 지금처럼 접기·작은 글씨가 유지됩니다.

## 라벨

| 라벨 | 의미 |
| --- | --- |
| `dataset-review` | 검토 요청 이슈 (트리거). **사전 생성 필요** — 이슈 폼이 이 라벨을 부여 |
| `reviewing` | 검토 진행 중 (워크플로가 자동 부여/제거) |
| `reviewed` | 검토 완료 (워크플로가 자동 부여) |
| `review-failed` | 검토 실패 — API 키/쿼터 등 확인 필요 (워크플로가 자동 부여) |
| `rerun-review` | 이 라벨을 추가하면 재검토를 강제 실행 (라벨 권한이 없으면 `/재검토` 댓글) |
