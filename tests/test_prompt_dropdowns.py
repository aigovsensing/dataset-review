"""Regression checks for the system-prompt dropdowns and their prompt-file mapping.

- GitHub ignores `default:` on a dropdown whose options contain "None" or "N/A",
  so the default (Base) silently stops being preselected. Guard against that.
- Each option must resolve to a prompt file that exists.
- paper review used to call an undefined get_paper_prompt_path(), crashing every run.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dataset_review as R  # noqa: E402
import paper_review as P  # noqa: E402

TEMPLATES = (
    ROOT / ".github" / "ISSUE_TEMPLATE" / "dataset-review.yml",
    ROOT / ".github" / "ISSUE_TEMPLATE" / "dataset-review-en.yml",
    ROOT / ".github" / "ISSUE_TEMPLATE" / "paper-review.yml",
    ROOT / ".github" / "ISSUE_TEMPLATE" / "paper-review-en.yml",
)


def _system_prompt_dropdown(path: Path) -> tuple[list[str], int]:
    """Return (options, default) of the system-prompt dropdown in an issue form."""
    text = path.read_text(encoding="utf-8")
    for block in re.split(r"^\s*- type: ", text, flags=re.MULTILINE):
        if not block.startswith("dropdown") or "id: system-prompt" not in block:
            continue
        options = re.findall(r'^\s+- "(.*)"\s*$', block, flags=re.MULTILINE)
        default = re.search(r"^\s+default:\s*(\d+)\s*$", block, flags=re.MULTILINE)
        return options, int(default.group(1)) if default else -1
    raise AssertionError(f"system-prompt dropdown not found in {path.name}")


class DropdownOptionTest(unittest.TestCase):
    def test_default_is_not_blocked_by_none_or_na_tokens(self) -> None:
        for path in TEMPLATES:
            options, default = _system_prompt_dropdown(path)
            with self.subTest(template=path.name):
                self.assertGreaterEqual(default, 0)
                self.assertGreaterEqual(len(options), 2)
                for option in options:
                    self.assertNotRegex(option, r"(?i)\bnone\b")
                    self.assertNotRegex(option, r"(?i)\bn/a\b")

    def test_default_option_is_base(self) -> None:
        for path in TEMPLATES:
            options, default = _system_prompt_dropdown(path)
            with self.subTest(template=path.name):
                self.assertRegex(options[default], r"기본 \(Base\)|Base")


class DatasetPromptMappingTest(unittest.TestCase):
    def test_every_dataset_option_resolves_to_an_existing_file(self) -> None:
        for path in TEMPLATES:
            if "dataset-review" not in path.name:
                continue
            options, _ = _system_prompt_dropdown(path)
            for option in options:
                with self.subTest(template=path.name, option=option):
                    resolved = R.get_system_prompt_path({"system_prompt": option})
                    self.assertTrue(resolved.exists(), resolved)

    def test_named_dataset_options_pick_their_own_file(self) -> None:
        self.assertEqual(
            R.get_system_prompt_path({"system_prompt": "Heejin — system_prompt_dataset_review_heejin.md"}).name,
            "system_prompt_dataset_review_heejin.md",
        )
        self.assertEqual(
            R.get_system_prompt_path({"system_prompt": "Base — system_prompt_dataset_review_base.md"}).name,
            "system_prompt_dataset_review_base.md",
        )


class PaperPromptMappingTest(unittest.TestCase):
    def test_get_paper_prompt_path_is_defined_and_exists(self) -> None:
        self.assertTrue(callable(getattr(P, "get_paper_prompt_path", None)))
        self.assertTrue(P.PAPER_PROMPT_PATH.exists())

    def test_every_paper_option_resolves_to_the_paper_prompt(self) -> None:
        for path in TEMPLATES:
            if "paper-review" not in path.name:
                continue
            options, _ = _system_prompt_dropdown(path)
            for option in options:
                with self.subTest(template=path.name, option=option):
                    self.assertEqual(P.get_paper_prompt_path({"system_prompt": option}), P.PAPER_PROMPT_PATH)

    def test_missing_choice_falls_back_to_paper_prompt(self) -> None:
        self.assertEqual(P.get_paper_prompt_path({}), P.PAPER_PROMPT_PATH)

    def test_issue_body_system_prompt_is_parsed(self) -> None:
        body = (
            "### 논문 제목\n\nSome paper\n\n"
            "### 시스템 프롬프트 선택\n\nHeejin (전용 파일 없음, 기본 파일 사용)\n"
        )
        fields = P.parse_paper_body(body)
        self.assertEqual(fields.get("paper_title"), "Some paper")
        self.assertEqual(fields.get("system_prompt"), "Heejin (전용 파일 없음, 기본 파일 사용)")

    def test_english_body_system_prompt_is_parsed(self) -> None:
        body = "### Select system prompt\n\nSkip (Base is used)\n"
        fields = P.parse_paper_body(body)
        self.assertEqual(fields.get("system_prompt"), "Skip (Base is used)")


if __name__ == "__main__":
    unittest.main()
