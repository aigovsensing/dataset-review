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
