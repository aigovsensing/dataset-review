"""검토문 안에서 서로 맞지 않거나 빠진 곳을 찾는 규칙(scripts/content_check.py)."""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import content_check as C  # noqa: E402
import export_dataset_reviews as XD  # noqa: E402


def row(issue: int = 1, dataset: str = "X", verdict: str = "사용 가능", **fields) -> dict:
    return {"issue": issue, "dataset": dataset, "verdict": verdict, **fields}


class ConcernTest(unittest.TestCase):
    def one(self, **fields) -> list[str]:
        return C.find_concerns(row(**fields))

    def test_strict_sources_must_be_discussed(self) -> None:
        note = "원본 이용 조건 확인 필요: "
        self.assertEqual(self.one(collection_check="기존 온톨로지(GeoNames, UMLS 등) 추출"), [note + "UMLS(별도 이용 계약 필요)"])
        self.assertEqual(self.one(collection_basis="ETTh1, ETTm1, Electricity 를 재구성"), [note + "ETT(변경 금지)"])
        self.assertEqual(self.one(collection_check="DBpedia-WebNLG와 Clotho를 재구성"), [note + "WebNLG(비상업 조건 포함), Clotho(비상업 목적만 허용)"])
        for fine in ({"collection_check": "WebNLG 재구성", "collection_judgment": "원본은 비상업 조건이나 별도 허가를 받음"},
                     {"collection_check": "Wikipedia 추출", "license_check": "CC BY-SA 4.0"},
                     {"dataset": "ETTh1", "collection_check": "ETT 원 데이터를 직접 수집"},
                     {"verdict": "추가 검토 필요", "collection_check": "UMLS 추출"},
                     {"collection_check": "연구자가 직접 촬영 ([출처](https://en.wikipedia.org/wiki/CIFAR-10))"},
                     {"collection_check": "WebNLG 재구성, 원본은 Attribution-NonCommercial 4.0"},
                     {"collection_check": "ETT 를 재구성, 원본은 CC BY-NoDerivatives"},
                     {"collection_check": "ImageNet 미사용, 자체 촬영"}, {"collection_check": "직접 수집한 데이터이며 ImageNet 미사용"}, {"collection_check": "ImageNet은 사용하지 않고 자체 촬영"},
                     {"collection_check": "PETTING 동물원 영상을 직접 촬영"}):
            self.assertEqual(self.one(**fine), [], fine)

    def test_derived_data_without_a_source_license(self) -> None:
        note = ["원본 데이터의 라이선스가 적혀 있지 않음"]
        self.assertEqual(self.one(collection_check="기존 시계열 벤치마크 데이터셋의 재구성(파생)"), note)
        self.assertEqual(self.one(collection_check="기존 데이터셋을 재구성 ([출처](https://github.com/o/r/blob/main/LICENSE))"), note)
        for fine in ("기존 데이터셋을 통합했고 원본은 모두 MIT", "원본 데이터의 이용약관을 확인함", "직접 생성 데이터로, 파생 데이터셋 아님",
                     "저작권이 있는 원본 데이터를 가공한 것이 아닌 환경", "연구자가 직접 촬영"):
            self.assertEqual(self.one(collection_check=fine), [], fine)

    def test_personal_information(self) -> None:
        self.assertEqual(self.one(privacy_check="미포함 (익명화 완료)", collection_basis="수술 환자 6,388명의 생체 신호"), ["환자·의료 데이터인데 개인정보를 ‘미포함’으로 판단함"])
        self.assertEqual(self.one(privacy_check="미포함", collection_check="전문 성우가 문장을 녹음"), ["사람의 음성이 있는데 개인정보를 ‘미포함’으로 판단함"])
        self.assertEqual(self.one(privacy_check="확인 불가(데이터셋별 상이)"), ["개인정보 포함 여부를 확인하지 못함"])
        for check, basis in (("미포함", "패션 상품 이미지이며 개인을 식별할 정보(얼굴, 음성 등)는 없음"), ("미포함", "키보드 소리를 녹음한 환경음"),
                             ("미포함", "음성은 포함되지 않음"), ("포함(음성)", "성우 녹음"), ("미포함", "가상 환자를 시뮬레이션한 합성 데이터"), ("미포함", "수학 문제")):
            self.assertEqual(self.one(privacy_check=check, privacy_basis=basis), [], basis)

    def test_lawsuit_strength_needs_a_quote(self) -> None:
        note = ["소송 근거 강도에 비해 소장 인용이 없음"]
        for quote in ("", '"확인 불가"', '"They used it." (모델 해석 요약)'):
            self.assertEqual(self.one(verdict="추가 검토 필요", litigation="있음", litigation_strength="강 · 직접 자백", litigation_quote=quote), note, quote)
        self.assertEqual(self.one(litigation="있음", litigation_strength="강", litigation_quote='"Defendants copied the dataset."'), [])
        self.assertEqual(self.one(litigation="있음", litigation_strength="약", litigation_quote=""), [])
        self.assertEqual(self.one(litigation="미발견", litigation_strength="강", litigation_quote=""), [])

    def test_reviews_of_the_same_dataset_are_compared(self) -> None:
        rows = [row(1, "KDP-II"), row(2, "kdpii", "추가 검토 필요"), row(3, "NAB", license_check="AGPL-3.0"), row(4, "nab", license_check="MIT"),
                row(5, "가나다"), row(6, "라마바", "사용 비권고"), row(7, "a", hf_repo="O/r"), row(8, "b", "사용 비권고", hf_repo="o/R"), row(9, "KDPII", "")]
        C.add_concerns(rows)
        self.assertEqual([r["concerns"] for r in rows], [
            "같은 데이터셋의 다른 검토와 판정이 다름: #2(추가 검토 필요)", "같은 데이터셋의 다른 검토와 판정이 다름: #1(사용 가능)",
            "같은 데이터셋의 다른 검토와 라이선스가 다름: #4", "같은 데이터셋의 다른 검토와 라이선스가 다름: #3", "", "",
            "같은 데이터셋의 다른 검토와 판정이 다름: #8(사용 비권고)", "같은 데이터셋의 다른 검토와 판정이 다름: #7(사용 가능)", ""])

    def test_the_whole_export_is_checked_quickly(self) -> None:
        rows = json.loads((ROOT / "docs/data/reviews.json").read_text(encoding="utf-8"))["rows"]
        started = time.monotonic()
        C.add_concerns(rows)
        self.assertLess(time.monotonic() - started, 5)
        self.assertLess(sum(bool(r["concerns"]) for r in rows), len(rows) / 4)  # 대부분에 붙는 경고는 아무도 읽지 않는다

    def test_every_message_has_an_english_translation(self) -> None:
        source = Path(C.__file__).read_text(encoding="utf-8")
        dictionary = (ROOT / "docs/i18n-en.js").read_text(encoding="utf-8")
        messages = re.findall(r'out\.append\(f?"([^":]+)', source) + [need for _, _, need, _ in C.UPSTREAM]
        self.assertGreaterEqual(len(messages), 14)
        self.assertEqual([m for m in messages if f'"{m}": ' not in dictionary], [])


REVIEW = """# 🐶 똘똘이 비글 · 오픈 데이터셋 법적 리스크 검토 결과

> **대상 데이터셋** &nbsp;`KDPII`
> **내부 검토 결과** &nbsp;✅ **사용 가능**

| 검토 항목 | 확인 결과 | 내부 판단 | 판단 근거 |
| :-- | :-- | :-- | :-- |
| ⚖️ **라이선스** | MIT | 리스크 없음 | README |
| 🛠️ **데이터 생성·수집 방식** | WebNLG 재구성 | 리스크 없음 | README |
| 🔐 **개인정보 포함 여부** | 미포함 | 리스크 없음 | README |
"""


class CommentTest(unittest.TestCase):
    def published(self, rows: list[dict]) -> Path:
        path = Path(tempfile.mkstemp(suffix=".json")[1])
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        path.write_text(json.dumps({"rows": rows}), encoding="utf-8")
        return path

    def test_note_goes_under_the_verdict_and_keeps_the_export(self) -> None:
        out = C.annotate(REVIEW, "7", self.published([row(5, "KDPII", "추가 검토 필요"), row(7, "KDPII", "사용 비권고")]))
        line = out.splitlines()[4]
        self.assertTrue(line.startswith("> **내용 점검**"), out)
        self.assertIn("WebNLG(비상업 조건 포함)", line)
        self.assertIn("#5(추가 검토 필요)", line)
        self.assertNotIn("#7", line)  # 다시 검토할 때 자신의 예전 결과와 비교하지 않는다
        self.assertEqual(XD.parse_review(out), XD.parse_review(REVIEW))

    def test_nothing_is_added_without_a_reason_or_a_verdict_line(self) -> None:
        fine = REVIEW.replace("WebNLG 재구성", "직접 촬영")
        self.assertEqual(C.annotate(fine, "", Path("/nonexistent")), fine)
        self.assertEqual(C.annotate("## ⚠️ 실패", ""), "## ⚠️ 실패")

    def test_quotes_are_looked_up_in_the_given_material(self) -> None:
        seen = "We release the data under the **MIT License**, and it was collected\nfrom public web pages in 2023. Contact us."
        real = '"We release the data under the MIT License, and it was collected from public web pages"'
        cut = '"We release the data ... collected from public web pages in 2023."'
        fake = '"All participants gave written informed consent before recording"'
        korean = '"데이터는 공개된 웹 페이지에서 수집되었으며 별도의 제한이 없습니다"'
        self.assertEqual(C.unseen_quotes(f"{real} {cut} {korean} “short one”", seen), [])
        self.assertEqual(C.unseen_quotes(f'항목 "MIT" 와 {fake} ([출처](https://e.org/a"b)) {fake}', seen), [fake.strip('"')])
        raw = "This dataset is licensed under the [CC BY 4.0](https://e.org/by/4.0/) license. You can&#39;t <b>sell</b> the <a href='x'>raw files</a> at all."
        self.assertEqual(C.unseen_quotes('"This dataset is licensed under the CC BY 4.0 license." "You can\'t sell the raw files at all."', raw), [])
        out = C.mark_quotes(REVIEW + fake, seen)
        self.assertIn("> **인용 확인** &nbsp;⚠️ 조회한 자료에서 찾지 못한 인용문 1개", out.splitlines()[4])
        self.assertEqual(C.mark_quotes(REVIEW + real, seen), REVIEW + real)
        # 요청자가 설명에 적은 문장은 조회한 자료에서 확인된 것이 아니다
        line = C.mark_quotes(REVIEW + fake, seen, f"설명: {fake}").splitlines()[4]
        self.assertIn("요청 글에만 있고 조회한 자료에서는 확인되지 않은 인용문 1개", line)
        self.assertNotIn("찾지 못한", line)
        started = time.monotonic()
        C.unseen_quotes('"' * 50_000 + '"a' * 50_000, seen)
        self.assertLess(time.monotonic() - started, 5)


if __name__ == "__main__":
    unittest.main()
