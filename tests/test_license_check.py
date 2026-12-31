"""검토의 라이선스와 저장소 표시의 대조(scripts/license_check.py)."""
from __future__ import annotations

import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evidence_sources as ES  # noqa: E402
import export_dataset_reviews as XD  # noqa: E402
import license_check as L  # noqa: E402

NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)


def hf(*ids: str) -> str:
    return " ".join(f"[출처](https://huggingface.co/datasets/{i})" for i in ids)


class PickRepoTest(unittest.TestCase):
    def test_the_dataset_itself_is_chosen_not_a_derivative(self) -> None:
        for dataset, repos, want in (
            ("starbench", ("internlm/STAR-Bench",), "internlm/STAR-Bench"),
            ("MMMU-PRO", ("MMMU/MMMU", "MMMU/MMMU_Pro"), "MMMU/MMMU_Pro"),
            ("MBPP (Mostly Basic Python Problems)", ("nlile/mbpp",), "nlile/mbpp"),
            ("Anthropic/hh-rlhf", ("Anthropic/hh-rlhf",), "Anthropic/hh-rlhf"),
            ("KOFFVQA", ("maum-ai/KOFFVQA_Data",), "maum-ai/KOFFVQA_Data"),
            ("MuSiQue", ("f20180301/loft-rag-musique-128k",), ""),
            ("AlpacaEval", ("HuggingFaceH4/hh-rlhf",), ""),
            ("한국어 말뭉치", ("a/b",), ""),
        ):
            self.assertEqual(L.pick_repo(dataset, hf(*repos)), want, dataset)

    def test_the_address_in_the_request_comes_first(self) -> None:
        self.assertEqual(L.pick_repo("squad", hf("official/squad") + ".", hf("copy/squad")), "official/squad")
        self.assertEqual(L.pick_repo("squad", "", None), "")


class CompareTest(unittest.TestCase):
    def test_real_cases(self) -> None:
        for review, live, want in (
            ("`Apache 2.0`", "apache-2.0", "일치"),
            ("CC BY 4.0 (Creative Commons Attribution 4.0)", "cc-by-4.0", "일치"),
            ("Creative Commons Attribution-NonCommercial-ShareAlike 4.0", "cc-by-nc-sa-4.0", "일치"),
            ("코드는 MIT, 데이터는 CC BY-NC 4.0", "cc-by-nc-4.0", "일치"),
            ("Apache 2.0", "cc-by-nc-4.0", "더 엄격"),
            ("CC BY 4.0", "cc-by-nc-4.0", "더 엄격"),
            ("CC BY 4.0", "cc-by-sa-4.0", "더 엄격"),
            ("MIT", "gpl-3.0", "더 엄격"),
            ("비영리 연구 목적으로만 허용", "cc-by-nc-4.0", "다름"),
            ("CC BY-NC-SA 4.0", "mit", "다름"),
            ("NVIDIA Open Model License Agreement", "cc-by-4.0", "다름"),
            ("라이선스 미명시", "apache-2.0", "새로 표시됨"),
            ("공식 라이선스 명시 없음", "mit", "새로 표시됨"),
            ("Apache 2.0", "other (custom)", "별도 조건"),
            ("other", "other", "일치"),
            ("별도 약관", "other", ""),
            ("CC 저작자표시 4.0 국제", "cc-by-4.0", "일치"), ("크리에이티브 커먼즈 저작자표시-비영리 4.0", "cc-by-nc-4.0", "일치"),
            ("CC 저작자표시 4.0", "cc-by-nc-4.0", "더 엄격"),
            ("MIT", "", "미표시"), ("MIT", None, "열 수 없음"), ("", "mit", ""),
        ):
            self.assertEqual(L.compare(review, live), want, (review, live))


class CompareWordingTest(unittest.TestCase):
    def test_agreement_is_claimed_only_when_the_restrictions_agree_too(self) -> None:
        for review, live, want in (
            ("소스코드는 MIT License, 데이터셋은 CC BY-NC 4.0", "mit", "다름"),
            ("CC BY-NC(데이터)와 MIT(코드)", "cc-by-nc-4.0", "일치"), ("MIT(데이터) 및 Apache 2.0(코드)", "mit", "일치"),
            ("CC BY-NC 4.0 (데이터), MIT (코드)", "mit", "다름"), ("CC BY-NC 4.0 (데이터), MIT (코드)", "cc-by-nc-4.0", "일치"),
            ("MIT (소스 코드), CC BY 4.0 (데이터셋)", "cc-by-4.0", "일치"),
            ("데이터셋은 CC BY-NC 4.0 (코드: MIT)", "cc-by-nc-4.0", "일치"),
            ("코드와 데이터 모두 MIT", "mit", "일치"),
            ("코드: Apache 2.0", "apache-2.0", "일치"),
            ("MIT 라이선스로 배포되는 코드 생성 벤치마크, 원본 문제는 CC BY-SA 4.0", "mit", "일치"),
            ("코드 스니펫은 Apache-2.0, 설명문은 CC BY 4.0", "apache-2.0", "일치"),
            ("코드 파일은 MIT, 데이터는 CC BY-NC 4.0", "mit", "다름"),
            ("code files are MIT; the data is CC BY-NC 4.0", "mit", "다름"),
            ("CC BY 4.0", "cc-by-4.0, cc-by-nc-4.0", "더 엄격"),
            ("MIT", "other (mit-modified)", "별도 조건"),
            ("CC BY 4.0", "other (cc-by-nc-4.0)", "더 엄격"),
            ("Creative Commons BY\u2011NC 4.0", "cc-by-nc-4.0", "일치"),
            ("GNU General Public License v3", "gpl-3.0", "일치"),
            ("Open Database License", "odbl", "일치"),
            ("Creative Commons Zero", "cc0-1.0", "일치"),
        ):
            self.assertEqual(L.compare(review, live), want, (review, live))


class UpdateTest(unittest.TestCase):
    rows = [{"issue": 1, "hf_repo": "o/a", "license_check": "MIT"}, {"issue": 2, "hf_repo": "o/b", "license_check": "MIT"},
            {"issue": 3, "hf_repo": "", "license_check": "MIT"}]

    def test_values_are_reused_within_a_day_and_changes_are_recorded(self) -> None:
        live = {"o/a": "mit", "o/b": "mit"}
        calls: list[str] = []

        def fetch(repo):
            calls.append(repo)
            return live[repo]
        first = L.update(self.rows, {}, NOW, fetch)
        self.assertEqual([(r["issue"], r["result"]) for r in first["rows"]], [(1, "일치"), (2, "일치")])
        live["o/a"] = "cc-by-nc-4.0"
        same = L.update(self.rows, first, NOW + timedelta(hours=1), fetch)
        self.assertEqual((len(calls), same["rows"][0]["result"]), (2, "일치"))
        # 저장된 값을 쓰는 동안에도 검토가 바뀌면 비교 결과는 바로 바뀐다.
        redone = L.update([{**self.rows[0], "license_check": "CC BY 4.0"}], first, NOW + timedelta(hours=1), fetch)
        self.assertEqual(redone["rows"][0]["result"], "다름")
        changed = L.update(self.rows, first, NOW + timedelta(days=1), fetch)["rows"][0]
        self.assertEqual((changed["result"], changed["previous"], changed["changed_at"]), ("더 엄격", "mit", "2027-01-01T00:00:00Z"))
        later = L.update(self.rows, {"repos": {"o/a": changed}}, NOW + timedelta(days=2), fetch)["rows"][0]
        self.assertEqual((later["previous"], later["changed_at"]), ("mit", "2027-01-01T00:00:00Z"))

    def test_a_temporary_failure_keeps_the_previous_value(self) -> None:
        first = L.update(self.rows, {}, NOW, lambda _repo: "mit")
        with mock.patch("sys.stderr"):
            again = L.update(self.rows, first, NOW + timedelta(days=2), mock.Mock(side_effect=RuntimeError("HTTP 503")))
            empty = L.update(self.rows, {}, NOW, mock.Mock(side_effect=RuntimeError("HTTP 503")))
        self.assertEqual((again["failed"], [r["result"] for r in again["rows"]]), (0, ["일치", "일치"]))  # 몇 건은 장애로 보지 않는다
        self.assertEqual(empty["rows"], [])

    def test_an_outage_is_recorded(self) -> None:
        rows = [{"issue": n, "hf_repo": f"o/r{n}", "license_check": "MIT"} for n in range(20)]
        for broken, failed in ((20, 20), (10, 10), (9, 0)):
            def fetch(repo, broken=broken):
                if int(repo[3:]) < broken:
                    raise RuntimeError("HTTP 503")
                return "mit"
            with mock.patch("sys.stderr"):
                self.assertEqual(L.update(rows, {}, NOW, fetch)["failed"], failed)

    def test_broken_history_is_ignored(self) -> None:
        self.assertEqual(L.update(self.rows, {"repos": {"o/a": {"checked_at": None}}}, NOW, lambda _r: None)["rows"][0]["result"], "열 수 없음")

    def test_status_codes(self) -> None:
        def get(status, card=None):
            return mock.patch.object(ES, "http_get", return_value=(status, "", json.dumps({"cardData": card})))
        for status, card, want in ((200, {"license": "mit"}, "mit"), (200, {"license": ["mit", "cc-by-4.0"]}, "mit, cc-by-4.0"),
                                   (200, None, ""), (200, {"license": "other", "license_name": "x"}, "other (x)"), (401, None, None), (404, None, None)):
            with get(status, card):
                self.assertEqual(L.fetch_license("o/a"), want)
        with get(503), self.assertRaises(RuntimeError):
            L.fetch_license("o/a")


REVIEW = ("## 🔎 오픈 데이터셋 법적 리스크 검토 결과\n\n> **대상 데이터셋** &nbsp;`starbench`\n> **내부 검토 결과** &nbsp;✅ **사용 가능**\n\n---\n\n"
          "| 검토 항목 | 확인 결과 | 내부 판단 | 판단 근거 |\n|---|---|---|---|\n| 라이선스 | Apache 2.0 | 가능 | 근거 |\n\n" + hf("internlm/STAR-Bench"))


class AnnotateTest(unittest.TestCase):
    def test_note_is_added_under_the_verdict_and_does_not_change_the_export(self) -> None:
        out = L.annotate(REVIEW, "", lambda _repo: "cc-by-nc-4.0")
        lines = out.splitlines()
        self.assertIn("내부 검토 결과", lines[3])
        self.assertIn("**`cc-by-nc-4.0`**", lines[4])
        self.assertTrue(lines[4].startswith("> **라이선스 대조**"))
        self.assertEqual(XD.parse_review(out), XD.parse_review(REVIEW))
        self.assertIn("✅", L.annotate(REVIEW, "", lambda _repo: "apache-2.0").splitlines()[4])

    def test_nothing_is_added_without_a_comparison(self) -> None:
        self.assertEqual(L.annotate(REVIEW, "", lambda _repo: ""), REVIEW)
        self.assertEqual(L.annotate("형식이 다른 본문", "", mock.Mock(side_effect=AssertionError)), "형식이 다른 본문")

    def test_large_repositories_do_not_return_their_file_list(self) -> None:
        self.assertIn("expand[]=cardData", ES.hf_api_url("o/a"))
        self.assertNotIn("siblings", ES.hf_api_url("o/a"))


if __name__ == "__main__":
    unittest.main()
