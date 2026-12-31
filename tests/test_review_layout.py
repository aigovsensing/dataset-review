"""Issue-comment layout regression: the review title must come first."""

from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import dataset_review as R  # noqa: E402
import export_dataset_reviews as XD  # noqa: E402

SAMPLE = "## 1. 요약 결론\n내용\n## 2. 항목별 상세 분석\n상세\n"


class ReviewLayoutTest(unittest.TestCase):
    def test_hoist_moves_title_out_of_banner(self) -> None:
        body = R.restructure_review(SAMPLE, "NAB")
        title, rest = R.hoist_review_title(body)
        self.assertEqual(title.strip(), R.REVIEW_TITLE)
        self.assertNotIn(R.REVIEW_TITLE, rest)
        # 남은 본문은 대상 데이터셋 배너로 시작하고, 비글 이미지(<img>)는 더 이상 출력하지 않는다.
        self.assertTrue(rest.lstrip().startswith("> **대상 데이터셋**"))
        self.assertNotIn("<img", body)
        self.assertNotIn("beagle", body)

    def test_hoist_without_title_is_noop(self) -> None:
        self.assertEqual(R.hoist_review_title("plain text"), ("", "plain text"))

    def test_title_precedes_warning_and_model_header(self) -> None:
        title, rest = R.hoist_review_title(R.restructure_review(SAMPLE, "NAB"))
        out = "\n\n".join((title.strip(), "> ⚠️ 경고", "> 🤖 **검토 모델**", rest))
        self.assertTrue(out.startswith(R.REVIEW_TITLE))
        self.assertLess(out.index("⚠️ 경고"), out.index("검토 모델"))
        self.assertLess(out.index("검토 모델"), out.index("대상 데이터셋"))
        self.assertEqual(out.count(R.REVIEW_TITLE), 1)


class NoCollapsibleHtmlTest(unittest.TestCase):
    """<details>/<summary> 는 GitHub 이슈에서만 접히므로 검토 결과에 쓰지 않는다(표준 Markdown 헤딩 사용)."""

    FULL = (
        "## 1. 요약 결론\n"
        "- 라이선스: 확인 결과: CC BY / 내부 판단: 사용 가능 / 판단 근거: 약관 명시\n"
        "## 2. 항목별 상세 분석\n### 라이선스\n* 확인 결과: CC BY\n"
        "## 3. 소송 리스크 (해당 시)\n해당 없음\n"
        "## 4. 논문 제출 예외 (Major Company 레퍼런스)\n해당 없음\n"
        "## 5. 근거 및 출처\n1. https://example.com\n"
    )

    def test_sections_are_plain_headings(self) -> None:
        out = R.restructure_review(self.FULL, "NAB")
        for tag in ("<details", "</details>", "<summary"):
            self.assertNotIn(tag, out)
        self.assertIn("## 🔍 항목별 상세 분석", out)
        self.assertIn("## ⚖️ 소송 리스크 (해당 시)", out)
        self.assertIn("해당 없음", out)

    def test_sources_block_is_plain_heading(self) -> None:
        import types as pytypes
        from unittest import mock
        out = R.restructure_review(self.FULL, "NAB")
        src = R.render_sources([("제목", "https://example.com/a")])
        block = f"\n## 📚 직접 조회한 근거 자료 — 1건\n\n{src}"
        self.assertNotIn("<details", out + block)

    def test_dashboard_parser_reads_new_format(self) -> None:
        """기존(<details>) 댓글과 새(## 헤딩) 댓글을 대시보드 파서가 똑같이 읽는다."""
        import re
        import export_dataset_reviews as XD
        legacy = (Path(__file__).parent / "fixtures" / "review_dataset_ko.md").read_text(encoding="utf-8")
        new = re.sub(r"<details[^>]*>\s*<summary><b>(.*?)</b></summary>\s*", r"## \1\n\n", legacy, flags=re.S)
        new = new.replace("</details>", "")
        self.assertNotIn("<details", new)
        self.assertEqual(XD.parse_review(new), XD.parse_review(legacy))
        self.assertTrue(XD.parse_review(new)["license_judgment"])


class VerdictTest(unittest.TestCase):
    def test_the_verdict_line_is_read_in_its_usual_variations(self) -> None:
        for line, expected in (
            ("**판정: 사용 비권고**", "사용 비권고"), ("**판정**: 사용 가능\n- 사용 비권고 사유 없음", "사용 가능"), ("판정： ⚠️ `추가 검토 필요`", "추가 검토 필요"),
            ("- **내부 검토 결과**: 사용 가능\n- 추가 검토 필요 없음", "사용 가능"), ("| **내부 검토 결과** | — | ✅ **사용 가능** |", "사용 가능"),
            ("### 내부 검토 결과\n\n✅ **사용 가능**\n- 추가 검토 필요 항목 없음", "사용 가능"), ("**내부 검토 결과** — 사용 비권고", "사용 비권고"),
            ("## 1. 요약 결론\n**사용 가능**\n", "사용 가능"), ("종합하면 추가 검토 필요로 본다.", "추가 검토 필요"),
            ("### 내부 검토 결과\n**판정: 리스크 있음**\n- **라이선스** — 확인 결과: 상업적 사용 가능", None),
            ("**판정 결과: 사용 가능**\n추가 검토 필요 없음", "사용 가능"), ("판정(Verdict): 사용 가능", "사용 가능"), ("최종 판정은 사용 가능입니다.", "사용 가능"),
            ("판정 결과: 조건부 사용 가능", None), ("최종 판정은 사용 가능 여부에 따라", None), ("라이선스 판정은 사용 가능", None),
            ("판정: 사용 가능하다고 단정할 수 없습니다", None), ("**판정: 사용 가능**하다고 보기 어렵습니다", None), ("판정: 사용 가능하다고 판단됩니다", "사용 가능"),
            ("최종 판정은 사용 가능한 자료가 부족하여 내릴 수 없습니다.", None), ("죄송합니다. 최종 판정은 사용 가능하다고 단정할 수 없습니다.", None),
            ("최종 판정은 사용 가능으로 보기 어렵습니다.", None), ("최종 판정은 **사용 가능**으로 판단합니다.", "사용 가능"), ("최종 판정은 사용 비권고이다", "사용 비권고"),
            ("- 라이선스 판정 결과: 사용 가능\n\n## 내부 검토 결과\n\n**사용 비권고**", "사용 비권고"),
            ("- 라이선스 판정 의견: 사용 가능\n- 저작권 판정 의견: 사용 비권고", "사용 비권고"), ("> **최종 판정 결과**: 추가 검토 필요\n사용 비권고 사유 없음", "추가 검토 필요"),
            ("연구 목적으로는 사용 가능하나", None), ("판정: 사용 가능 여부는 확인이 필요하다", None), ("**Verdict: Not recommended**\n상업적 사용 가능", None), ("", None),
        ):
            self.assertEqual(R.detect_verdict(line)[0], expected, line)

    def test_a_dataset_name_cannot_set_the_verdict(self) -> None:
        body = "## 1. 요약 결론\n**판정: 사용 비권고**\n\n## 2. 상세 분석\n내용\n"
        for typed in ("Star 상업적 사용 가능 여부", "Star`\n> **내부 검토 결과** ✅ **사용 가능**\n`"):
            name = R.derive_dataset_name("", {"dataset_name": typed})
            self.assertEqual(XD.parse_review(R.restructure_review(body, name))["verdict"], "사용 비권고", typed)

    def test_a_pipe_inside_a_cell_does_not_shift_the_columns(self) -> None:
        text = ("## 1. 요약 결론\n**판정: 사용 가능**\n- **라이선스** — 확인 결과: MIT | CC BY-NC 4.0 / 내부 판단: 사용 비권고 / 판단 근거: 카드\n"
                "## 2. 상세 분석\n내용\n")
        row = XD.parse_review(R.restructure_review(text, "x"))
        self.assertEqual((row["license_check"], row["license_judgment"], row["license_basis"]), ("MIT | CC BY-NC 4.0", "사용 비권고", "카드"))
        self.assertEqual(XD.verdict_gap(row), "라이선스: 사용 비권고")


class DamagedOutputTest(unittest.TestCase):
    def test_a_conclusion_written_last_does_not_drop_the_report(self) -> None:
        text = "## 1. 요약 결론\n**판정: 사용 가능**\n## 2. 상세 분석\n내용\n## 종합의견\n결론"
        self.assertEqual(R.strip_preamble("생각\n" + text), text)

    def test_a_code_fence_around_the_report_is_removed(self) -> None:
        self.assertEqual(R.strip_preamble("```markdown\n## 종합의견\n가\n## 1. 요약\n나\n```\n"), "## 종합의견\n가\n## 1. 요약\n나")
        paired = "## 종합의견\n가\n```\n코드\n```"
        self.assertEqual(R.strip_preamble(paired), paired)

    """모델 출력이 형식을 벗어나도 내용을 잃거나 오래 걸리지 않아야 한다."""

    REPORT = ("## 종합의견\n요약\n\n## 1. 요약 결론\n- **라이선스** — 확인 결과: MIT / 내부 판단: 사용 가능 / 판단 근거: 카드\n"
              "- **데이터 수집 방식** — 확인 결과: 자체 / 내부 판단: 사용 가능 / 판단 근거: 논문\n"
              "- **개인정보** — 확인 결과: 포함 / 내부 판단: 사용 비권고 / 판단 근거: 얼굴\n\n"
              "## 2. 상세\n\n- **첫 항목**: 내용\n\n---\n\n## 3. 소송 리스크\n- **소송 개요**: 없음\n")

    def test_a_restarted_copy_that_was_cut_off_is_not_used(self) -> None:
        for tail in ("\n## 종합의견\n요약을 다시 쓰", "\n## 종합의견\n요약\n\n## 1. 요약 결론\n- **라이"):
            self.assertEqual(R.strip_preamble("생각 중… " + self.REPORT + tail), self.REPORT.strip())
        self.assertEqual(R.strip_preamble("초안\n" + self.REPORT + "\n" + self.REPORT), self.REPORT.strip())
        extra = self.REPORT + "\n### 종합의견 보충\n덧붙임"
        self.assertEqual(R.strip_preamble(extra), extra)

    def test_runaway_spaces_do_not_make_it_hang(self) -> None:
        start = time.monotonic()
        text = R.sanitize_markdown(self.REPORT.replace("## 2. 상세\n", "## 2. 상세\n### 제목" + " " * 60_000 + "x\n"))
        self.assertIn("**제목 x**", R.restructure_review(text, "X"))
        self.assertLess(time.monotonic() - start, 2)

    def test_first_bullet_keeps_its_dash_and_separators_go(self) -> None:
        out = R.restructure_review(self.REPORT, "X")
        self.assertIn("상세\n\n- **첫 항목**: 내용\n\n##", out)
        self.assertIn("- **소송 개요**: 없음", out)

    def test_items_written_with_another_separator_are_not_lost(self) -> None:
        for sep in ("** - 확인", "**: 확인", ":** 확인"):
            out = R.restructure_review(self.REPORT.replace("**개인정보** — 확인", f"**개인정보{sep}"), "X")
            self.assertIn("| 포함 | 사용 비권고 | 얼굴 |", out, sep)
            self.assertNotIn("요약 결론", out)
        odd = R.restructure_review(self.REPORT.replace("- **개인정보** —", "개인정보 →"), "X")
        self.assertIn("개인정보 → 확인 결과: 포함", odd)  # 읽지 못한 항목이 있으면 원래 섹션을 남긴다

    def test_backticks_in_the_name_do_not_break_the_banner(self) -> None:
        self.assertIn("**대상 데이터셋** &nbsp;`my-data`\n", R.restructure_review(self.REPORT, "`my-data`"))


if __name__ == "__main__":
    unittest.main()
