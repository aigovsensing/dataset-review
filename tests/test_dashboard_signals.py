"""대시보드 신뢰도 표시: 재검토로 바뀐 판정과 만료된 임시 링크를 올바르게 가려내는지 검증한다(app.js 함수를 node 로 실행)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
APP = (DOCS / "app.js").read_text(encoding="utf-8")
TEMP = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AAA="


def run_js(names: list[str], expression: str):
    parts = [re.search(rf"^  function {n}\(.*?^  }}$", APP, re.S | re.M).group(0) for n in names]
    const = re.search(r"^  const TEMP_LINK_DAYS = .*$", APP, re.M).group(0)
    code = "\n".join([const, *parts, f"console.log(JSON.stringify({expression}))"])
    return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)


@unittest.skipUnless(shutil.which("node"), "node 필요")
class DashboardSignalsTest(unittest.TestCase):
    def changes(self, *rows) -> dict:
        data = [dict(zip(("issue", "dataset", "verdict", "status"), r)) for r in rows]
        expr = f"[...verdictChanges({json.dumps(data)})].map(([k, v]) => [k, [v.other.issue, v.isLatest]])"
        return {k: tuple(v) for k, v in run_js(["verdictChanges"], expr)}

    def test_changed_verdict_links_both_reviews(self) -> None:
        got = self.changes((1, "KDPII", "사용 가능", "reviewed"), (9, "kdpii ", "추가 검토 필요", "reviewed"))
        self.assertEqual(got, {9: (1, True), 1: (9, False)})

    def test_same_verdict_or_unfinished_review_is_not_flagged(self) -> None:
        self.assertEqual(self.changes((1, "A", "사용 가능", "reviewed"), (2, "A", "사용 가능", "reviewed")), {})
        self.assertEqual(self.changes((1, "A", "사용 가능", "reviewed"), (2, "A", "사용 비권고", "review-failed")), {})
        self.assertEqual(self.changes((1, "A", "사용 가능", "reviewed"), (2, "A", "", "reviewed")), {})

    def test_older_review_matching_the_latest_is_not_flagged(self) -> None:
        got = self.changes((1, "A", "사용 가능", "reviewed"), (2, "A", "사용 비권고", "reviewed"), (3, "A", "사용 가능", "reviewed"))
        self.assertEqual(got, {3: (2, True), 2: (3, False)})

    def test_only_old_temporary_links_are_expired(self) -> None:
        now = "Date.parse('2026-12-31T00:00:00Z')"
        cases = ((TEMP, "2026-09-02T00:00:00Z", True), (TEMP, "2026-12-20T00:00:00Z", False), (TEMP, "", False),
                 ("https://github.com/a/b", "2020-01-01T00:00:00Z", False))
        for href, updated, expected in cases:
            self.assertEqual(run_js(["isExpiredLink"], f"isExpiredLink({json.dumps(href)}, {json.dumps(updated)}, {now})"), expected)

    def test_hidden_pager_is_really_hidden(self) -> None:
        self.assertIn(".results-pager[hidden] { display: none; }", (DOCS / "style.css").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
