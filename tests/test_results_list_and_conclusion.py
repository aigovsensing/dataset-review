"""결과 목록이 100건에서 잘리지 않는지, 결론 문장에 구분선이 섞이지 않는지 검증한다."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dataset_review as R  # noqa: E402

TEXT = ("## 종합의견\n\n1. **라이선스**: MIT ([출처](https://e.com))\n2. **데이터 생성·수집 방식**: 합성\n"
        "3. **개인정보 포함 여부**: 미포함\n\n따라서 A --- B 는 **사용 가능**합니다.\n\n{rule}\n\n"
        "## 1. 요약 결론\n\n- **라이선스** — 확인 결과: MIT / 내부 판단: 가능 / 판단 근거: 명시\n\n"
        "## 2. 항목별 상세 분석\n\n상세\n")


class ConclusionTest(unittest.TestCase):
    def test_horizontal_rule_is_not_part_of_the_conclusion(self) -> None:
        for rule in ("---", "***", "-----", ""):
            out = R.restructure_review(TEXT.format(rule=rule), "X")
            line = next(ln for ln in out.splitlines() if "💬 **결론**" in ln)
            self.assertTrue(line.endswith("A --- B 는 **사용 가능**합니다."), line)  # 문장 안의 --- 는 유지


@unittest.skipUnless(shutil.which("node"), "node 필요")
class MergeOlderIssuesTest(unittest.TestCase):
    def merge(self, live: list[dict], older: list[dict]) -> list[dict]:
        src = (ROOT / "docs" / "app.js").read_text(encoding="utf-8")
        fn = re.search(r"^  function mergeOlderIssues.*?^  }$", src, re.S | re.M).group(0)
        code = f"{fn}\nconsole.log(JSON.stringify(mergeOlderIssues({json.dumps(live)}, {json.dumps(older)})))"
        return json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)

    def test_older_rows_follow_and_live_state_wins(self) -> None:
        live = [{"number": n, "src": "live"} for n in (9, 8, 6)]
        older = [{"number": n, "src": "json"} for n in (2, 8, 7, 5, 9)]  # 7 은 라이브에 없음 = 삭제·라벨 해제된 이슈
        out = self.merge(live, older)
        self.assertEqual([i["number"] for i in out], [9, 8, 6, 5, 2])
        self.assertEqual([i["src"] for i in out], ["live"] * 3 + ["json"] * 2)


if __name__ == "__main__":
    unittest.main()
