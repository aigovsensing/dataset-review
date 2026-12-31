"""CourtListener 조회: 실패를 '미발견'으로 오인하지 않고, 결과가 검토·집계까지 정직하게 이어지는지 검증(네트워크 없음)."""

from __future__ import annotations

import io
import sys
import unittest
import urllib.error
import urllib.parse
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import courtlistener as CL  # noqa: E402
import dataset_review as R  # noqa: E402
import export_dataset_reviews as XD  # noqa: E402
import test_ungrounded_evidence_flow as flow  # noqa: E402

ROW = {"caseName": "Doe v. Acme", "court": "N.D. Cal.", "docketNumber": "3:26-cv-1", "dateFiled": "2026-01-02",
       "docket_absolute_url": "/docket/1/doe-v-acme/", "recap_documents": [{"snippet": "trained on <mark>IMDB</mark>"}]}
CASE = ("CourtListener 소송 후보(연관성 미확인) · Doe v. Acme", "https://www.courtlistener.com/docket/1/doe-v-acme/", "법원=X")


def http_error(code: int) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(CL.SEARCH_URL, code, "x", None, None)


class FindLawsuitsTest(unittest.TestCase):
    def find(self, responses, name="IMDB", related="", token="secret-token"):
        self.err = io.StringIO()
        with mock.patch.object(CL, "_get_json", side_effect=responses) as self.get, redirect_stderr(self.err):
            return CL.find_lawsuits(name, related, token)

    def test_case_becomes_a_candidate_with_link(self) -> None:
        (title, url, text), = self.find([{"results": [ROW]}])
        self.assertIn("연관성 미확인", title)
        self.assertEqual(url, CASE[1])
        self.assertIn("trained on IMDB", text)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(self.get.call_args.args[0]).query)
        self.assertEqual(query["type"], ["r"])
        self.assertTrue(query["q"][0].startswith('"IMDB" AND'))

    def test_empty_result_differs_from_failure(self) -> None:
        self.assertEqual(self.find([{"results": []}]), [])
        for failure in (http_error(429), http_error(401), TimeoutError(), {"detail": "x"}, {"results": ["x"]}, {"results": {"a": 1}}, ["x"]):
            self.assertIsNone(self.find([failure]))
        self.assertIsNone(self.find([{"results": []}, http_error(429)], related="LAION-5B"))  # 원본 조회만 실패
        self.assertNotIn("secret-token", self.err.getvalue())

    def test_partial_failure_keeps_found_cases(self) -> None:
        self.assertEqual(len(self.find([{"results": [ROW]}, http_error(429)], related="LAION-5B")), 1)

    def test_no_request_without_token_or_usable_name(self) -> None:
        self.assertIsNone(self.find([], token=""))
        self.assertIsNone(self.find([], name="X", related="LAION-5B"))
        self.assertEqual(self.get.call_count, 0)

    def test_names_are_limited_and_sanitized(self) -> None:
        self.assertEqual(CL.search_names('A"B" Set (v2)', "https://e.com/x, LAION-5B\nCOCO"), ["A B Set", "LAION-5B"])

    def test_redirects_are_not_followed(self) -> None:
        self.assertIsNone(CL._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example"))


class ReviewFlowTest(unittest.TestCase):
    run_flow = flow.UngroundedEvidenceFlowTest.run_flow

    def review(self, lawsuits, primary=flow.EVIDENCE):
        with mock.patch.object(R, "lookup_lawsuits", lambda *a: lawsuits):
            return self.run_flow(primary)

    def test_not_found(self) -> None:
        out, prompt = self.review([])
        self.assertIn(R.LITIGATION_NOT_FOUND, out)
        self.assertIn(R.LITIGATION_NOT_FOUND, prompt)
        self.assertIn("+ CourtListener 조회", out)
        self.assertEqual(XD.parse_review(out)["litigation"], "미발견")

    def test_candidates_are_listed_but_not_counted_as_a_lawsuit(self) -> None:
        for primary in (flow.EVIDENCE, []):
            out, prompt = self.review([CASE], primary)
            self.assertIn(CASE[1], out)
            self.assertIn("동명이인·단순 언급은 제외", prompt)
            self.assertNotIn("외부 Google 검색 결과", out)
            self.assertEqual(XD.parse_review(out)["litigation"], "확인 불가")

    def test_unavailable_lookup_keeps_unverified(self) -> None:
        out, _ = self.review(None)
        self.assertNotIn("CourtListener", out)
        self.assertEqual(XD.parse_review(out)["litigation"], "확인 불가")

    def test_lookup_runs_once_per_request(self) -> None:
        R._LAWSUIT_CACHE.clear()
        with mock.patch.object(CL, "find_lawsuits", return_value=None) as find:
            R.lookup_lawsuits("X", {})
            R.lookup_lawsuits("X", {})
        self.assertEqual(find.call_count, 1)
        R._LAWSUIT_CACHE.clear()


if __name__ == "__main__":
    unittest.main()
