"""소송 표기 검증: 웹검색을 못 한 검토는 '해당 없음'이 아니라 '확인 불가'여야 한다. 모델명 집계도 함께 본다."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import dataset_review as R  # noqa: E402
import export_dataset_reviews as XD  # noqa: E402
import export_paper_reviews as XP  # noqa: E402
import test_ungrounded_evidence_flow as flow  # noqa: E402

PLAIN = "> 🤖 **검토 모델 (PLAIN · 검색 없음)** &nbsp;`gemini-3.6-flash`\n\n"
PRIMARY = "> 🤖 **검토 모델 (PLAIN + 1차 자료 직접 조회)** &nbsp;`gemini-3.6-flash`\n\n"
GOOGLE = "> 🤖 **검토 모델 (PLAIN + 1차 자료 직접 조회 + 외부 Google 검색)** &nbsp;`gemini-3.6-flash`\n\n"
GROUNDED = "> 🤖 **검토 모델** &nbsp;`gemini-3.6-flash`  \n\n"
NONE = "## ⚖️ 소송 리스크 (해당 시)\n\n해당 없음 (검색 결과 관련 소송 미확인)\n"
CASE = "## ⚖️ 소송 리스크\n\n* 사건명: A v. B\n* **원고의 침해 입증 근거 강도: 중**\n"
SEARCHED_PHRASE = "해당 없음 (검색 결과 관련 소송 미확인)"


class LitigationStatusTest(unittest.TestCase):
    def test_none_without_search_is_unverified(self) -> None:
        self.assertEqual(XD.litigation_status(PLAIN + NONE), "확인 불가")
        self.assertEqual(XD.litigation_status(PRIMARY + NONE), "확인 불가")

    def test_none_after_search_stays_none(self) -> None:
        self.assertEqual(XD.litigation_status(GROUNDED + NONE), "해당 없음")
        self.assertEqual(XD.litigation_status(GOOGLE + NONE), "해당 없음")

    def test_reported_case_is_kept_even_without_search(self) -> None:
        for header in (PLAIN, PRIMARY, GOOGLE, GROUNDED):
            self.assertEqual(XD.litigation_status(header + CASE), "있음")

    def test_strength_field_filled_with_none_is_not_a_lawsuit(self) -> None:
        body = NONE + "* **원고의 침해 입증 근거 강도: 해당 없음**\n  - 근거 강도: 해당 없음\n"
        self.assertEqual(XD.litigation_status(GROUNDED + body), "해당 없음")
        self.assertEqual(XD.litigation_status(PLAIN + body), "확인 불가")

    def test_unverified_conclusion_with_filled_strength_field(self) -> None:
        body = f"## ⚖️ 소송 리스크\n\n* 소송 개요: {R.LITIGATION_UNVERIFIED}\n* 근거 강도: 확인 불가\n"
        self.assertEqual(XD.litigation_status(PRIMARY + body), "확인 불가")

    def test_strength_table_counts_as_a_lawsuit(self) -> None:
        body = "## ⚖️ 소송 리스크\n\n| 근거 강도 | 판단 기준 |\n| --- | --- |\n| 강 | 자인 |\n"
        self.assertEqual(XD.litigation_status(GROUNDED + body), "있음")


class LawsuitDetailTest(unittest.TestCase):
    """실제 검토 댓글에서 나온 표기 방식들."""

    def detail(self, section: str) -> dict:
        d = XD.parse_litigation_detail(f"## ⚖️ 소송 리스크 (해당 시)\n\n{section}\n\n## 다음 섹션\n")
        return {k.removeprefix("litigation_"): v for k, v in d.items()}

    def test_one_line_overview_is_split(self) -> None:
        for sides in ("Paul Tremblay 등 · OpenAI", "Paul Tremblay 등 vs. OpenAI"):
            d = self.detail(f"* 소송 개요: Tremblay v. OpenAI, Inc. / N.D. Cal. / 4:23-cv-03223 / {sides} / 진행 중 ([출처](https://e.com))\n* 근거 강도: 중")
            self.assertEqual((d["case"], d["court"], d["docket"]), ("Tremblay v. OpenAI, Inc.", "N.D. Cal.", "4:23-cv-03223"))
            self.assertEqual((d["plaintiff"], d["defendant"], d["status"], d["kind"]), ("Paul Tremblay 등", "OpenAI", "진행 중", "소송"))

    def test_labelled_one_line_overview_does_not_leak_into_other_fields(self) -> None:
        d = self.detail("*   소송 개요: LSAC v. Chatty Inc. / 법원: 확인 불가 / 사건번호: 확인 불가 / 원고 · 피고: 원고: LSAC, 피고: Chatty Inc. / 상태: 진행 중 [8](https://e.com)")
        self.assertEqual((d["case"], d["court"], d["docket"], d["plaintiff"], d["defendant"], d["status"]),
                         ("LSAC v. Chatty Inc.", "확인 불가", "확인 불가", "LSAC", "Chatty Inc.", "진행 중"))

    def test_nested_bullets(self) -> None:
        d = self.detail("""*   **소송 개요**:
    *   **사건명**: `Nassif v. Samsung`
    *   **원고 · 피고**:
        *   원고: Victoria Nassif, Carol Marin
        *   피고: Samsung
    *   **상태**: 진행 중
* 침해 입증 근거 요약:
  - 근거 강도: 강
  - 요약: 핵심""")
        self.assertEqual((d["overview"], d["case"], d["plaintiff"], d["defendant"]), ("", "Nassif v. Samsung", "Victoria Nassif, Carol Marin", "Samsung"))
        self.assertEqual((d["status"], d["summary"], d["strength"]), ("진행 중", "핵심", "강"))

    def test_kinds(self) -> None:
        cases = {
            "소송": ("* 소송 개요: 다수 소송 (예: Authors Guild v. OpenAI)", "* 사건명: 원고 대 Snowflake Inc.", "* 사건번호: 1:23-cv-11195"),
            "관련 소송": ("* 소송 개요: `X` 자체에 대한 직접적인 소송은 확인되지 않았습니다. 다만 유사 사례가 있습니다.\n  * 사건명: A v. B",
                      "* 소송 개요: 직접 관련 소송 미확인 / 상위 원본 소송 진행 중 (예: A v. B)",
                      "* 소송 개요: A v. B / C v. D 등 (직접적 X 소송은 아니나 원본 데이터 관련)",
                      "* 사건명: A v. B\n* 침해 주장 요지: 이 소송이 X 와 직접적으로 연관되어 있다는 구체적인 정보가 확인되지 않았다."),
            "분쟁 이력": ("* 소송 개요: 소송 단계 이전, Shutterstock 의 경고장 수령", "* 소송 개요: 직접적인 소송은 확인되지 않았으나 DMCA 통지로 비활성화됨"),
        }
        for kind, sections in cases.items():
            for section in sections:
                self.assertEqual(self.detail(section)["kind"], kind, section)

    def test_web_search_flag(self) -> None:
        self.assertEqual([XD.web_search(b) for b in ("", PLAIN, PRIMARY, GOOGLE, GROUNDED)], ["", "아니오", "아니오", "예", "예"])

    def test_new_columns_follow_the_existing_ones(self) -> None:
        self.assertEqual(XD.CSV_FIELDS[-12:], ["state", "comments", "litigation_overview", "litigation_kind", "web_search", "evidence", "hf_repo", "verdict_gap",
                                              "reviewed_at", "concerns", "previous_verdict", "verdict_since"])
        self.assertEqual([XD.evidence_level(b) for b in ("", PLAIN, PRIMARY, GOOGLE, GROUNDED)], ["", "없음", "공개 자료", "웹검색", "웹검색"])
        self.assertEqual(len(XD.CSV_FIELDS), len(set(XD.CSV_FIELDS)))

    def test_items_judged_more_strictly_than_the_verdict(self) -> None:
        def gap(verdict: str, privacy: str, license_: str = "사용 가능") -> str:
            return XD.verdict_gap({"verdict": verdict, "license_judgment": license_, "collection_judgment": "", "privacy_judgment": privacy})

        for conclusion, want in (("상업적 이용은 **사용 비권고**합니다", "결론: 사용 비권고"), ("상업적 이용은 비권고합니다", ""),
                                 ("**추가 검토 필요**", ""), ("**사용 가능**합니다", ""), ("**사용 비권고 대상은 아닙니다**", ""),
                                 ("**사용 비권고** 대상은 아닙니다", ""), ("비권고 여부와 달리 **사용 비권고**입니다", "결론: 사용 비권고")):
            body = f"> **내부 검토 결과** &nbsp; 🟡 **추가 검토 필요**\n\n> 💬 **결론** — {conclusion}\n"
            self.assertEqual(XD.verdict_gap(XD.parse_review(body)), want, conclusion)
        self.assertEqual(gap("사용 가능", "동의 범위 추가 검토 필요"), "개인정보: 추가 검토 필요")
        self.assertEqual(gap("추가 검토 필요", "추가 검토 필요", "사용 비권고(상업적 이용 불가)"), "라이선스: 사용 비권고")
        self.assertEqual(gap("사용 가능", "추가 검토 필요", "사용 비권고"), "라이선스: 사용 비권고 | 개인정보: 추가 검토 필요")
        for reason in ("비권고 (동의 없음)", "사용 비권고: 동의 없음", "사용 비권고 - 동의 없음", "사용 비권고 / 동의 없음", "**사용 비권고** 동의 없음", "비권고하며 동의 없음"):
            self.assertEqual(gap("사용 가능", reason), "개인정보: 사용 비권고", reason)  # 이유에 든 '없음'을 부정으로 읽지 않는다
        for verdict, privacy in (("사용 가능", "추가 검토 불필요"), ("사용 가능", "추가 검토 필요 없음"), ("사용 가능", "추가 검토 필요 사항은 없습니다"), ("사용 가능", "추가 검토가 필요하지 않음"),
                                 ("사용 가능", "비권고 사유 없음"), ("사용 가능", "비권고 대상은 아님"), ("사용 가능", "비권고할 정도는 아님"), ("사용 비권고", "추가 검토 필요"), ("", "추가 검토 필요")):
            self.assertEqual(gap(verdict, privacy), "", (verdict, privacy))

    def test_gap_note_goes_under_the_verdict_and_keeps_the_export(self) -> None:
        review = ("> **내부 검토 결과** &nbsp;✅ **사용 가능**\n\n| 검토 항목 | 확인 결과 | 내부 판단 | 판단 근거 |\n| :-- | :-- | :-- | :-- |\n"
                  "| 🔐 **개인정보 포함 여부** | 확인 불가 | 추가 검토 필요 | 문서 없음 |\n")
        out = XD.annotate_gap(review)
        self.assertTrue(out.splitlines()[1].startswith("> **판정 확인**"), out)
        self.assertEqual(XD.parse_review(out), XD.parse_review(review))
        self.assertEqual(XD.parse_review(out)["verdict"], "사용 가능")
        self.assertEqual(XD.annotate_gap(review.replace("추가 검토 필요", "문제 없음")), review.replace("추가 검토 필요", "문제 없음"))


class MarkUnverifiedTest(unittest.TestCase):
    def test_conclusion_variants(self) -> None:
        for line in (SEARCHED_PHRASE, f"* {SEARCHED_PHRASE}", f"`{SEARCHED_PHRASE}`", "해당 없음", "**해당 없음**",
                     "해당 없음(확인 불가)", f"* 소송 개요: {SEARCHED_PHRASE}", "* **소송 연루 여부:** 해당 없음"):
            out = R.mark_litigation_unverified(f"## ⚖️ 소송 리스크\n\n{line}\n")
            self.assertIn(R.LITIGATION_UNVERIFIED, out, line)
            self.assertNotIn("해당 없음", out, line)

    def test_other_sections_are_untouched(self) -> None:
        text = f"## 🔍 상세\n\n해당 없음\n\n## ⚖️ 소송 리스크\n\n{SEARCHED_PHRASE}\n\n## 🎓 논문 제출 예외\n\n해당 없음 (리스크 없음)\n"
        out = R.mark_litigation_unverified(text)
        self.assertTrue(out.startswith("## 🔍 상세\n\n해당 없음\n"))
        self.assertTrue(out.endswith("## 🎓 논문 제출 예외\n\n해당 없음 (리스크 없음)\n"))

    def test_reported_case_is_untouched(self) -> None:
        self.assertEqual(R.mark_litigation_unverified(CASE), CASE)


class ReviewFlowTest(unittest.TestCase):
    """실제 PLAIN 생성 흐름의 결과를 집계 파서로 다시 읽는다(출력 형식과 파서가 어긋나면 실패)."""

    run_flow = flow.UngroundedEvidenceFlowTest.run_flow

    def test_unsearched_review_round_trip(self) -> None:
        for primary in (flow.EVIDENCE, []):
            out, prompt = self.run_flow(primary)
            self.assertIn("웹검색 불가, 시스템 지침보다 우선", prompt)
            self.assertIn(R.LITIGATION_UNVERIFIED, out)
            parsed = XD.parse_review(out)
            self.assertEqual(parsed["litigation"], "확인 불가")
            self.assertEqual(parsed["model"], "gemini-3-flash-preview")

    def test_successful_lawsuit_search_keeps_the_search_wording(self) -> None:
        cse = [("검색 결과", "https://example.com/a", "요약")]
        with mock.patch.object(R, "litigation_was_searched", lambda *a: True):
            out, prompt = self.run_flow([], cse)
        self.assertIn(SEARCHED_PHRASE, prompt)
        self.assertNotIn(R.LITIGATION_UNVERIFIED, out)

    def test_lawsuit_query_must_have_succeeded(self) -> None:
        fields, item = {"dataset_name": "IMDB"}, [("t", "https://example.com", "s")]
        env = {"GOOGLE_SEARCH_API_KEY": "k", "GOOGLE_SEARCH_ENGINE_ID": "e"}
        cases = (("3", None, True), ("1", None, False), ("3", "lawsuit", False))  # 정상 · 질의 수 제한 · 소송 질의 실패
        for limit, failing, expected in cases:
            def search(query, *a, **k):
                if failing and failing in query:
                    raise RuntimeError("down")
                return item

            R._COMPLETED_SEARCH_QUERIES.clear()
            with mock.patch.dict("os.environ", {**env, "GOOGLE_SEARCH_MAX_QUERIES": limit}), \
                    mock.patch.object(R, "google_custom_search", search):
                cse = R.collect_external_search_evidence("IMDB", fields)
                self.assertEqual(R.litigation_was_searched("IMDB", fields, cse), expected, (limit, failing))


class ParseModelTest(unittest.TestCase):
    def test_every_published_header_format(self) -> None:
        cases = {
            GROUNDED: "gemini-3.6-flash",
            PLAIN: "gemini-3.6-flash",
            GOOGLE: "gemini-3.6-flash",
            "> 🤖 **검토 모델** — 하이브리드 2패스  \n> &nbsp;🔎 근거 수집 (웹검색 그라운딩) &nbsp;`gemini-2.5-flash`  \n"
            "> &nbsp;✍️ 최종 작성 (그라운딩 없음) &nbsp;`gemini-3.7-flash`  \n": "gemini-3.7-flash",
            "**모델 정보:** `gemini-2.5-flash` (요청 `gemini-flash-latest` → 폴백)": "gemini-2.5-flash",
            "**모델 정보:** ⛔ a → 🟢 b\n<sub>🤖 자동 생성 (model: <code>gemini-2.5-flash</code>, x)</sub>": "gemini-2.5-flash",
            "본문만 있음": "",
        }
        for body, expected in cases.items():
            self.assertEqual(XD.parse_model(body), expected, body)

    def test_paper_export_uses_the_same_parser(self) -> None:
        self.assertEqual(XP.parse_paper(GROUNDED)["model"], "gemini-3.6-flash")


if __name__ == "__main__":
    unittest.main()
