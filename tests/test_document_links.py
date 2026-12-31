"""문서 안의 상대 링크가 실제 파일과 제목을 가리키는지 확인한다."""
from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAGES = [*ROOT.glob("*.md"), *(ROOT / "documents").glob("*.md")]


def prose(page: Path) -> str:
    """코드 블록과 `코드` 를 뺀 본문(양식 설명에 쓰인 가짜 링크를 검사하지 않는다)."""
    return re.sub(r"`[^`\n]*`", "", re.sub(r"^```.*?^```", "", page.read_text(encoding="utf-8"), flags=re.M | re.S))


def anchors(page: Path) -> set[str]:
    """GitHub 가 제목에 붙이는 주소: 소문자, 문장 부호·이모지 제거, 공백은 '-'."""
    text = re.sub(r"^```.*?^```", "", page.read_text(encoding="utf-8"), flags=re.M | re.S)
    titles = [re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", t) for t in re.findall(r"^#+\s+(.*?)\s*$", text, re.M)]
    return {re.sub(r"[^\w\- ]", "", t.lower()).replace(" ", "-") for t in titles}


class DocumentLinksTest(unittest.TestCase):
    def test_relative_links_point_to_something(self) -> None:
        broken = []
        for page in PAGES:
            for path, anchor in re.findall(r"\]\((?!https?:|mailto:)([^)#\s]*)(?:#([^)\s]*))?\)", prose(page)):
                target = page.parent / path if path else page
                if not target.exists():
                    broken.append(f"{page.name}: {path}")
                elif anchor and target.suffix == ".md" and not re.fullmatch(r"L\d+(-L\d+)?", anchor) and anchor not in anchors(target):
                    broken.append(f"{page.name}: {path}#{anchor}")
        self.assertEqual(broken, [])

    def test_pages_were_found(self) -> None:
        self.assertGreater(len(PAGES), 5)


if __name__ == "__main__":
    unittest.main()
