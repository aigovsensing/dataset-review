"""검토에 적힌 출처 링크 확인(scripts/source_check.py) 테스트. 네트워크는 쓰지 않는다."""

from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import export_dataset_reviews as XD  # noqa: E402
import source_check as C  # noqa: E402

NOW = datetime(2026, 12, 31, 9, tzinfo=timezone.utc)
MRI = "https://arxiv.org/abs/2406.04318"
REVIEW = f"""# 오픈 데이터셋 법적 리스크 검토

> **대상 데이터셋** &nbsp;`VideoPhy`
> **내부 검토 결과** &nbsp; 🟡 추가 검토 필요

| 항목 | 확인 결과 | 내부 판단 | 판단 근거 |
|---|---|---|---|
| 라이선스 | MIT | 가능 | [출처]({MRI}) [저장소](https://github.com/a/videophy) |
"""


def row(issue: int, dataset: str, basis: str) -> dict:
    return {"issue": issue, "dataset": dataset, "license_basis": basis, "url": f"https://github.com/o/dataset-review/issues/{issue}"}


class LinkTest(unittest.TestCase):
    def test_links_are_cut_at_the_right_place(self) -> None:
        text = ("([출처](https://a.com/x)). 참고: https://b.com/y에서 확인, <https://c.com/z>, https://en.wikipedia.org/wiki/A_(b) "
                "[검색](https://vertexaisearch.cloud.google.com/grounding-api-redirect/q) https://github.com/o/dataset-review/issues/1 https://a.com/x")
        self.assertEqual(C.extract_links(text), ["https://a.com/x", "https://b.com/y", "https://c.com/z", "https://en.wikipedia.org/wiki/A_(b)"])

    def test_paper_is_matched_by_name_or_its_distinctive_words(self) -> None:
        for dataset, text, same in (
            ("VideoPhy", "Adaptive Sampling of k-Space in Magnetic Resonance", False),
            ("DCASE 2022 Challenge Task 2 Dataset", "A dataset for a challenge in 2022: Foggy Scene Understanding", False),
            ("smollm-corpus", "SmolLM2: When Smol Goes Big", True), ("LIBERO-plus", "LIBERO: Benchmarking Knowledge Transfer", True),
            ("RDT-ft-data", "RDT-1B: a Diffusion Foundation Model", True), ("TRAM", "Tramway noise", False),
            ("Spec-Bench: A Comprehensive Benchmark", "We introduce Spec-Bench.", True), ("한국어 말뭉치", "새로운 한국어 말뭉치 구축", True),
            ("MMLU", "Measuring Massive Multitask Language Understanding", True), ("GQA", "Go Quickly Again", False),
        ):
            self.assertIs(C.mentions(dataset, text), same, dataset)


class CheckTest(unittest.TestCase):
    def check(self, url: str, routes: dict, datasets=("VideoPhy",)) -> dict:
        def get(target, headers=None, max_bytes=0):
            result = next((r for key, r in routes.items() if key in target), (404, "", ""))
            if isinstance(result, Exception):
                raise result
            return result
        with mock.patch.object(C.es, "http_get", get):
            return C.check(url, list(datasets))

    def test_only_certain_failures_count_as_dead(self) -> None:
        url = "https://example.com/data"
        for status, expected in ((200, "ok"), (404, "dead"), (410, "dead"), (401, "unknown"), (403, "unknown"), (429, "unknown"), (503, "unknown")):
            self.assertEqual(self.check(url, {url: (status, "", "x")}), {"s": expected}, status)
        self.assertEqual(self.check(url, {url: TimeoutError()}), {"s": "unknown"})
        self.assertEqual(self.check("https://huggingface.co/datasets/a/b", {"/api/datasets/a/b": (401, "", "")}), {"s": "dead"})

    def test_a_file_in_a_repository_is_checked_itself(self) -> None:
        """저장소가 있어도 지어낸 LICENSE 파일 주소는 열리지 않는다."""
        routes = {"/api/datasets/a/b": (200, "", "{}"), "/blob/main/README.md": (200, "", "x")}
        for url, expected in (("https://huggingface.co/datasets/a/b", "ok"), ("https://huggingface.co/datasets/a/b/?x=1#y", "ok"),
                              ("https://huggingface.co/datasets/a/b/blob/main/README.md", "ok"),
                              ("https://huggingface.co/datasets/a/b/blob/main/NO_SUCH_LICENSE", "dead")):
            self.assertEqual(self.check(url, routes), {"s": expected}, url)

    def test_an_invented_domain_is_dead_unless_our_own_dns_is_down(self) -> None:
        url = "https://no-such-host.example/x"
        for works, expected in ((True, "dead"), (False, "unknown")):
            with mock.patch.object(C, "_dns_works", return_value=works):
                self.assertEqual(self.check(url, {url: C.es.NoSuchHost()}), {"s": expected})
        for code, kind in ((C.socket.EAI_NONAME, C.es.NoSuchHost), (C.socket.EAI_AGAIN, ValueError)):
            with mock.patch.object(C.es.socket, "getaddrinfo", side_effect=C.socket.gaierror(code, "x")), self.assertRaises(ValueError) as caught:
                C.es._check_url(url)
            self.assertIs(type(caught.exception), kind)

    def test_paper_title_is_compared_with_every_dataset_that_cites_it(self) -> None:
        listed = {"huggingface.co/api/papers/2406.04318": (200, "", json.dumps({"title": "k-Space in MRI", "summary": "FastMRI data."}))}
        self.assertEqual(self.check(MRI, listed, ("VideoPhy", "FastMRI")),
                         {"s": "ok", "title": "k-Space in MRI", "seen": ["FastMRI", "VideoPhy"], "no": ["VideoPhy"]})
        page = '<meta name="citation_title" content="A &amp; B"/><meta name="citation_abstract" content="VideoPhy is new."/>'
        self.assertEqual(self.check(MRI + "v2", {"arxiv.org/abs/2406.04318": (200, "", page)})["no"], [])  # HF 에 없으면 arXiv 를 읽는다
        self.assertEqual(self.check(MRI, {}), {"s": "dead"})
        self.assertEqual(self.check(MRI, {"arxiv.org": (429, "", "")}), {"s": "unknown"})


class UpdateTest(unittest.TestCase):
    ROWS = [row(1, "VideoPhy", f"[출처]({MRI}) https://dead.example/x"), row(2, "Good", "https://ok.example/")]

    @staticmethod
    def fake(url: str, datasets: list[str]) -> dict:
        if url == MRI:
            return {"s": "ok", "title": "k-Space", "seen": sorted(datasets), "no": [d for d in datasets if d != "FastMRI"]}
        return {"s": "dead" if "dead" in url else "ok"}

    def test_records_only_reviews_with_a_problem(self) -> None:
        out = C.update(self.ROWS, {}, NOW, self.fake)
        self.assertEqual(out["rows"], [{"issue": 1, "problems": [
            {"url": MRI, "kind": C.PAPER, "title": "k-Space"}, {"url": "https://dead.example/x", "kind": C.DEAD}]}])
        self.assertEqual((len(out["links"]), out["left"]), (3, 0))

    def test_checked_links_are_not_opened_again_until_due(self) -> None:
        first = C.update(self.ROWS, {}, NOW, self.fake)
        never = mock.Mock(side_effect=AssertionError)
        self.assertEqual(C.update(self.ROWS, first, NOW + timedelta(hours=10), never)["rows"], first["rows"])
        seen = []
        C.update(self.ROWS, first, NOW + timedelta(days=3), lambda u, d: seen.append(u) or self.fake(u, d))
        self.assertEqual(seen, ["https://dead.example/x"])  # 문제가 있는 링크를 더 자주 본다
        seen.clear()
        out = C.update([*self.ROWS, row(3, "FastMRI", MRI)], first, NOW, lambda u, d: seen.append(u) or self.fake(u, d))
        self.assertEqual((seen, [r["issue"] for r in out["rows"]]), ([MRI], [1]))  # 새 데이터셋 이름으로 다시 비교

    def test_a_temporary_failure_keeps_the_previous_result(self) -> None:
        first = C.update(self.ROWS, {}, NOW, self.fake)
        out = C.update(self.ROWS, first, NOW + timedelta(days=30), lambda *_: {"s": "unknown"})
        self.assertEqual((out["rows"], out["failed"]), (first["rows"], 0))

    def test_an_outage_is_recorded(self) -> None:
        rows = [row(n, "Good", f"https://ok{n}.example/") for n in range(12)]
        first = C.update(rows, {}, NOW, self.fake)
        self.assertEqual(first["failed"], 0)
        self.assertEqual(C.update(rows, first, NOW + timedelta(days=30), lambda *_: {"s": "unknown"})["failed"], 12)

    def test_a_slow_outage_is_recorded_even_when_most_links_were_not_opened(self) -> None:
        rows = [row(n, "Good", f"https://ok{n}.example/") for n in range(200)]
        first = C.update(rows, {}, NOW, self.fake)
        def slow(*_a):
            time.sleep(0.05)
            return {"s": "unknown"}
        out = C.update(rows, first, NOW + timedelta(days=30), slow, budget=0.15)
        self.assertGreater(out["left"], 100)
        self.assertGreaterEqual(out["failed"], 10)

    def test_time_limit_leaves_the_rest_for_the_next_run(self) -> None:
        out = C.update(self.ROWS, {}, NOW, self.fake, budget=-1)
        self.assertEqual((out["left"], out["links"], out["rows"]), (3, {}, []))

    def test_file_is_valid_and_has_one_link_per_line(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for rows in (self.ROWS, [row(1, "X", "링크 없음")]):
                (Path(tmp) / "reviews.json").write_text(json.dumps({"rows": rows}), encoding="utf-8")
                with mock.patch.object(C, "DATA", Path(tmp)), mock.patch.object(C, "check", self.fake), \
                        mock.patch.object(C.update, "__defaults__", (self.fake, 5)):
                    self.assertEqual(C.main(), 0)
                text = (Path(tmp) / "sources.json").read_text(encoding="utf-8")
                self.assertEqual(json.loads(text)["left"], 0)
                self.assertEqual(sum(line.startswith('  "http') for line in text.splitlines()), len(json.loads(text)["links"]))


class AnnotateTest(unittest.TestCase):
    def test_problems_are_shown_under_the_verdict_without_changing_the_export(self) -> None:
        out = C.annotate(REVIEW, UpdateTest.fake)
        line = out.splitlines()[4]
        self.assertTrue(line.startswith("> **출처 확인**"), line)
        self.assertIn(f"<{MRI}> 의 실제 제목은 “k-Space”", line)
        self.assertEqual(XD.parse_review(out), XD.parse_review(REVIEW))
        self.assertIn("열리지 않는 링크 1개 — <https://dead.example/x>", C.annotate(REVIEW + "https://dead.example/x", UpdateTest.fake))

    def test_papers_are_not_compared_when_the_dataset_name_is_unknown(self) -> None:
        for name in ("확인 불가", ""):
            self.assertNotIn("실제 제목", C.annotate(REVIEW.replace("`VideoPhy`", f"`{name}`"), UpdateTest.fake))

    def test_working_links_are_counted(self) -> None:
        ok = lambda url, _d: {"s": "ok" if "github" in url else "unknown"}  # noqa: E731
        self.assertIn("✅ 링크 2개 중 1개가 열리는", C.annotate(REVIEW, ok))
        self.assertEqual(C.annotate(REVIEW, lambda *_: {"s": "unknown"}), REVIEW)
        self.assertEqual(C.annotate("형식이 다른 본문 https://a.com", mock.Mock(side_effect=AssertionError)), "형식이 다른 본문 https://a.com")

    def test_only_links_the_review_itself_cites_are_checked(self) -> None:
        opened = []
        paper = "[1](https://arxiv.org/abs/2009.03300) [2](https://arxiv.org/pdf/2009.03300v3) [3](https://arxiv.org/html/2009.03300)"
        extra = ("\n> 📭 **읽지 못한 곳:** `https://unread.example/a`\n" + paper +
                 "\n\n## 📚 직접 조회한 근거 자료 — 1건\n\n1. [후보](https://candidate.example/b)\n")
        C.annotate(REVIEW + extra, lambda url, _d: opened.append(url) or {"s": "ok"})
        self.assertFalse([u for u in opened if "unread.example" in u or "candidate.example" in u], opened)
        self.assertEqual(sum("2009.03300" in u for u in opened), 1, opened)

    def test_slow_sites_do_not_hold_up_the_review(self) -> None:
        def slow(url, _d):
            if "github" in url:
                time.sleep(0.6)
            return {"s": "dead"}
        with mock.patch.object(C, "REVIEW_SECONDS", 0.1):
            start = time.monotonic()
            self.assertIn("열리지 않는 링크 1개", C.annotate(REVIEW, slow))
            self.assertLess(time.monotonic() - start, 0.5)


if __name__ == "__main__":
    unittest.main()
