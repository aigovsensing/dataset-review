"""CI 에서는 도구가 없어 건너뛰는 테스트가 없어야 한다. 검증이 조용히 빠진 채 통과로 보이는 것을 막는다."""

from __future__ import annotations

import importlib.util
import os
import shutil
import unittest


@unittest.skipUnless(os.environ.get("REQUIRE_ALL_TESTS") == "1", "CI 전용")
class RequiredToolsTest(unittest.TestCase):
    def test_tools_used_by_conditional_tests_are_installed(self) -> None:
        for tool in ("bash", "git", "jq", "node"):
            self.assertIsNotNone(shutil.which(tool), tool)
        self.assertTrue(any(map(shutil.which, ("google-chrome", "google-chrome-stable", "chromium"))), "Chrome")
        self.assertIsNotNone(importlib.util.find_spec("yaml"), "PyYAML")
        self.assertIsNotNone(importlib.util.find_spec("google.genai"), "google-genai (scripts/requirements.txt)")


if __name__ == "__main__":
    unittest.main()
