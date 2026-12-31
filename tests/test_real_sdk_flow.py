"""실제 google-genai SDK 로 검토 스크립트를 처음부터 끝까지 실행한다. Gemini 자리에는 로컬 가짜 서버를 둔다.

다른 테스트는 SDK 를 가짜로 바꿔 쓰므로 SDK 가 바뀌어 생기는 문제를 찾지 못한다. requirements.txt 의 SDK 버전을 올릴 때
이 테스트가 통과해야 한다.
"""
from __future__ import annotations

import http.server
import importlib.util
import json
import os
import re
import sys
import tempfile
import threading
import unittest
import warnings
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import dataset_review as R  # noqa: E402
import evidence_sources as ES  # noqa: E402
import export_dataset_reviews as XD  # noqa: E402
import export_paper_reviews as XP  # noqa: E402
import paper_review as PR  # noqa: E402
import paper_source as PS  # noqa: E402
import review_watchdog as W  # noqa: E402

try:
    HAS_SDK = importlib.util.find_spec("google.genai") is not None
except ModuleNotFoundError:
    HAS_SDK = False

DATASET_BODY = "### 데이터셋 명칭\n\nStar-Bench\n\n### 데이터셋 저장소 URL\n\nhttps://huggingface.co/datasets/o/STAR-Bench\n"
DATASET_TEXT = """## 종합의견
- **라이선스** — Apache 2.0 [1]
결론: 사용 가능

## 1. 요약 결론
- **내부 검토 결과**: 사용 가능
- **라이선스** — 확인 결과: Apache 2.0 [1] / 내부 판단: 문제 없음 / 판단 근거: 카드 표기 [1]
- **데이터 생성/수집 방식** — 확인 결과: 자체 제작 / 내부 판단: 문제 없음 / 판단 근거: 논문
- **개인정보 포함 여부** — 확인 결과: 미포함 / 내부 판단: 문제 없음 / 판단 근거: 합성 음성

## 2. 항목별 상세 분석
상세 내용 [1]

## 3. 소송 리스크
- 소송 개요: 해당 없음
"""
CARD = {"id": "o/STAR-Bench", "author": "o", "cardData": {"license": "cc-by-nc-4.0"}, "tags": [], "description": "spatial audio benchmark"}
PAPER_TEXT = """## 종합의견
- **실험논문 여부** — 예
- **개인정보** — 미포함
- **저작권** — 문제없음

## 1. Personal Information Legal Review
- **Result:** 미포함
## 2. Copyright Review
- **Result:** 문제없음
## 3. Dataset Verification Result
- **Result:** 외부 Dataset 사용
"""
PAPER_BODY = "### 논문 제목\n\nA Study\n\n### 논문 PDF / 웹사이트 URL\n\nhttps://example.org/paper.pdf\n"


class FakeGemini(http.server.BaseHTTPRequestHandler):
    """키 'bad-key' 는 거절하고, 검색 도구를 쓴 요청에는 무료 키처럼 429 를 준다(server.grounding 이면 검색 결과를 준다)."""

    def log_message(self, *_args) -> None:
        pass

    def reply(self, status: int, payload: dict) -> None:
        raw = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_POST(self) -> None:  # noqa: N802 - http.server 규약
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        key, model = self.headers.get("x-goog-api-key", ""), re.search(r"/models/([^:]+):generateContent", self.path).group(1)
        search = any("googleSearch" in t for t in body.get("tools") or [])
        self.server.calls.append((key, model, search, body))
        fault = self.server.faults.pop(0) if self.server.faults else ""
        if isinstance(fault, tuple):  # (글, 종료 사유) 또는 (HTTP 상태, 오류 이름)
            if isinstance(fault[0], int):
                return self.reply(fault[0], {"error": {"code": fault[0], "status": fault[1], "message": fault[1]}})
            return self.reply(200, {"candidates": [{"content": {"role": "model", "parts": [{"text": fault[0]}]}, "finishReason": fault[1], "index": 0}],
                                    "modelVersion": "gemini-faulty"})
        if fault == "drop":  # 답하지 않고 연결을 끊는다
            self.close_connection = True
            return None
        if fault == "hang":
            self.server.released.wait(20)
            return None
        if key == "bad-key":
            return self.reply(400, {"error": {"code": 400, "status": "INVALID_ARGUMENT", "message": "API key not valid. Please pass a valid API key.",
                                              "details": [{"@type": "type.googleapis.com/google.rpc.ErrorInfo", "reason": "API_KEY_INVALID"}]}})
        if search and not self.server.grounding:
            return self.reply(429, {"error": {"code": 429, "status": "RESOURCE_EXHAUSTED", "message": self.server.quota_message}})
        candidate = {"content": {"role": "model", "parts": [{"text": self.server.text}]}, "finishReason": "STOP", "index": 0}
        if search:
            candidate["groundingMetadata"] = {
                "webSearchQueries": ["q"], "groundingChunks": [{"web": {"uri": "https://example.org/license", "title": "license"}}],
                "groundingSupports": [{"segment": {"startIndex": 0, "endIndex": 5, "text": "x"}, "groundingChunkIndices": [0]}]}
        return self.reply(200, {"candidates": [candidate], "modelVersion": "gemini-test-001",
                                "usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 20, "totalTokenCount": 30}})


@unittest.skipUnless(HAS_SDK, "google-genai 필요")
class RealSdkFlowTest(unittest.TestCase):
    def run_script(self, module, *, title: str, body: str, text: str, grounding: bool = False, keys=(("GEMINI_API_KEY", "good-key"),),
                   faults=(), quota_message: str = "You exceeded your current quota"):
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeGemini)
        server.calls, server.grounding, server.text = [], grounding, text
        server.faults, server.quota_message, server.released = list(faults), quota_message, threading.Event()
        self.sleeps: list[float] = []
        threading.Thread(target=server.serve_forever, daemon=True).start()
        for cache in (R._EVIDENCE_CACHE, R._SUGGESTED_CACHE, PR._SOURCE_CACHE):
            cache.clear()

        def http_get(url, *_args, **_kw):
            return (200, "application/json", json.dumps(CARD)) if "/api/datasets/o/STAR-Bench" in url else (404, "", "")

        with tempfile.TemporaryDirectory() as tmp:
            env = {k: v for k, v in os.environ.items() if not re.match(r"GEMINI|GOOGLE|COURT|EVIDENCE|REVIEW", k) and "proxy" not in k.lower()}
            env |= {"GOOGLE_GEMINI_BASE_URL": f"http://127.0.0.1:{server.server_port}", "ISSUE_TITLE": title, "ISSUE_BODY": body,
                    "REVIEW_OUTPUT": f"{tmp}/review.md", **dict(keys)}
            log = StringIO()
            try:
                with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(ES, "http_get", http_get), \
                        mock.patch.object(PS, "fetch_bytes", lambda *_a, **_k: (b"%PDF-1.4 test", "application/pdf")), \
                        mock.patch.object(R.time, "sleep", self.sleeps.append), \
                        redirect_stderr(log), redirect_stdout(log), warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    code = module.main()
                out = Path(tmp, "review.md").read_text(encoding="utf-8")
            finally:
                server.released.set()
                server.shutdown()
                server.server_close()
        return code, out, server.calls, log.getvalue()

    def test_free_key_falls_back_to_public_sources(self) -> None:
        code, out, calls, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text=DATASET_TEXT)
        self.assertEqual(code, 0, log)
        self.assertTrue(calls[0][2])
        self.assertFalse(calls[-1][2])
        self.assertIn("cc-by-nc-4.0", json.dumps(calls[-1][3], ensure_ascii=False))  # 조회한 카드가 모델에 전달된다
        row = XD.parse_review(out)
        self.assertEqual((row["verdict"], row["dataset"], row["model"]), ("사용 가능", "Star-Bench", "gemini-test-001"))
        self.assertEqual(XD.evidence_level(out), "공개 자료")
        self.assertIn("**`cc-by-nc-4.0`** 로 표시돼 있어 검토 내용보다 제한이 많습니다", out)  # 모델이 잘못 옮긴 라이선스를 알려 준다

    def test_paid_key_uses_search_results(self) -> None:
        code, out, calls, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text=DATASET_TEXT, grounding=True)
        self.assertEqual((code, len(calls)), (0, 1), log)
        self.assertIn("https://example.org/license", out)
        self.assertEqual((XD.parse_review(out)["verdict"], XD.evidence_level(out)), ("사용 가능", "웹검색"))

    def test_an_invalid_key_is_skipped(self) -> None:
        keys = (("GEMINI_API_KEY", "bad-key"), ("GEMINI_API_KEY_LEEMGS", "good-key"))
        code, out, calls, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text=DATASET_TEXT, grounding=True, keys=keys)
        self.assertEqual(code, 0, log)
        self.assertEqual(calls[-1][0], "good-key")
        self.assertNotIn("bad-key", out + log)

    def test_a_revoked_last_key_does_not_waste_the_working_ones(self) -> None:
        keys = (("GEMINI_API_KEY", "good-key"), ("GEMINI_API_KEY_LEEMGS", "bad-key"))
        code, out, calls, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text=DATASET_TEXT, keys=keys)
        self.assertEqual((code, calls[-1][0]), (0, "good-key"), log)
        self.assertEqual(XD.parse_review(out)["verdict"], "사용 가능")

    def test_a_dropped_or_silent_connection_is_survived(self) -> None:
        with mock.patch.object(R, "CALL_TIMEOUT", 1):
            for faults, waits in ((["drop"], 1), (["hang"], 0)):
                code, out, calls, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text=DATASET_TEXT,
                                                        grounding=True, faults=faults)
                self.assertEqual((code, len(calls), len(self.sleeps)), (0, 2, waits), (faults, log))
                self.assertEqual(calls[0][1] == calls[1][1], faults == ["drop"])  # 시간 초과면 다음 모델로 넘어간다

    def test_a_key_out_of_quota_is_left_even_when_its_last_model_fails_differently(self) -> None:
        keys = (("GEMINI_API_KEY", "first"), ("GEMINI_API_KEY_LEEMGS", "second"))
        cases = ((R, "[데이터셋검토] Star-Bench", DATASET_BODY, DATASET_TEXT),
                 (PR, "[논문검토] A Study", PAPER_BODY, PAPER_TEXT))
        chain = len(R.build_model_chain("gemini-flash-latest"))
        for module, title, body, text in cases:
            for last in ([(404, "NOT_FOUND")], [("", "STOP")] * 2):
                faults = [(429, "RESOURCE_EXHAUSTED")] * (chain - 1) + last
                code, _, calls, log = self.run_script(module, title=title, body=body, text=text, grounding=True, keys=keys, faults=faults)
                self.assertEqual((code, len(calls), calls[-1][0]), (0, len(faults) + 1, "second"), (module.__name__, last, log[-600:]))

    def test_unfinished_or_refused_answers_are_not_posted_as_reviews(self) -> None:
        cut = DATASET_TEXT.split("결론:")[0] + "연구 목적으로는 사용 가능하나"
        for faults, level in (([("도와드릴 수 없습니다.", "STOP")], "공개 자료"), ([(cut, "MAX_TOKENS")], "공개 자료")):
            with mock.patch.object(R, "grounding_disabled", return_value=True):
                code, out, calls, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY,
                                                        text=DATASET_TEXT.replace("사용 가능", "사용 비권고"), faults=faults)
            self.assertEqual((code, XD.parse_review(out)["verdict"], len(calls)), (0, "사용 비권고", 2), log)
            self.assertEqual(XD.evidence_level(out), level)
            self.assertNotIn("토큰 한도", out)
        code, out, calls, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text="도와드릴 수 없습니다.",
                                                keys=(("GEMINI_API_KEY", "a"), ("GEMINI_API_KEY_LEEMGS", "b")))
        self.assertEqual(code, 1, log)  # 성공으로 끝나면 검토 완료 라벨이 붙고 다시 시도되지 않는다
        self.assertIn("검토를 끝까지 쓰지 못했습니다", out)
        self.assertEqual({c[0] for c in calls if not c[2]}, {"a"})  # 키를 바꿔 가며 같은 거절을 되풀이하지 않는다

    def test_a_cut_off_review_is_kept_when_it_cannot_be_written_again(self) -> None:
        faults = [(DATASET_TEXT, "MAX_TOKENS")] + [(429, "RESOURCE_EXHAUSTED")] * 20
        for grounding_off in (False, True):
            with mock.patch.object(R, "grounding_disabled", return_value=grounding_off):
                code, out, _, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text="", faults=faults)
            self.assertEqual((code, XD.parse_review(out)["verdict"]), (0, "사용 가능"), log)
            self.assertIn("토큰 한도", out)
        code, out, _, log = self.run_script(PR, title="[논문검토] A Study", body=PAPER_BODY, text="", faults=[(PAPER_TEXT, "MAX_TOKENS"), *faults[1:]])
        self.assertEqual(code, 0, log)
        self.assertIn("토큰 한도", out)

    def test_quota_messages_with_numbers_are_not_taken_for_an_overload(self) -> None:
        code, _, _, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text=DATASET_TEXT,
                                          quota_message="Quota exceeded, limit: 500. Please retry in 37.503s.")
        self.assertEqual((code, self.sleeps), (0, []), log)

    def test_the_time_limit_stops_new_calls_but_leaves_a_result(self) -> None:
        with mock.patch.object(R, "GROUNDING_LIMIT", -1):
            code, _, calls, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text=DATASET_TEXT, grounding=True)
        self.assertEqual((code, [c[2] for c in calls]), (0, [False]), log)  # 검색 시도 시간이 끝나면 검색 없는 검토로 넘어간다
        with mock.patch.object(R, "GROUNDING_LIMIT", -1), mock.patch.object(R, "TOTAL_LIMIT", -1):
            code, out, calls, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text=DATASET_TEXT)
        self.assertEqual((code, calls), (1, []), log)
        self.assertIn("응답이 너무 늦었습니다", out)

    def test_an_address_that_is_not_one_does_not_stop_the_review(self) -> None:
        body = DATASET_BODY + "\n### 추가 설명\n\n약관: https://[TBD]/terms\n"
        code, out, _, log = self.run_script(R, title="[데이터셋검토] Star-Bench", body=body, text=DATASET_TEXT)
        self.assertEqual((code, XD.evidence_level(out)), (0, "공개 자료"), log)

    def test_all_keys_failing_leaves_an_explanation(self) -> None:
        code, out, _, _ = self.run_script(R, title="[데이터셋검토] Star-Bench", body=DATASET_BODY, text="", keys=(("GEMINI_API_KEY", "bad-key"),))
        self.assertEqual(code, 1)
        self.assertIn("검토 실패", out)
        self.assertNotIn("bad-key", out)
        self.assertEqual(out.count("`GEMINI_API_KEY`"), 2, out)  # 원인 안내와 키 이름 한 번씩

    def test_a_request_without_anything_to_review_costs_nothing(self) -> None:
        for grounding in ("", "off"):
            for module, body in ((R, "### 설명\n\n빈 요청\n"), (PR, "### 논문 제목\n\nA Study\n")):
                code, out, calls, _ = self.run_script(module, title="[데이터셋검토] " if module is R else "[논문] A Study", body=body, text="",
                                                      keys=(("GEMINI_API_KEY", "good-key"), ("GEMINI_GROUNDING", grounding)))
                self.assertEqual((code, calls), (1, []), out)
                self.assertIn("검토할 대상이 적혀 있지 않습니다", out)
                self.assertNotIn("🔑", out)
                self.assertTrue(W.is_permanent_failure([{"body": out}]), out)

    def test_a_cut_off_final_text_is_not_used(self) -> None:
        from google.genai import types
        reply = lambda text, reason: mock.Mock(text=text, candidates=[mock.Mock(finish_reason=reason)])  # noqa: E731
        for reasons, expected in ((["MAX_TOKENS", "MAX_TOKENS"], (None, "")), (["MAX_TOKENS", "STOP"], ("글", "m"))):
            with mock.patch.object(R, "generate_with_retry", side_effect=[reply("글", r) for r in reasons]), redirect_stderr(StringIO()):
                self.assertEqual(R.run_final_pass(None, types, ["m"], "s", "u", "초안", []), expected)

    def test_paper_pdf_is_sent_to_the_model(self) -> None:
        code, out, calls, log = self.run_script(PR, title="[논문검토] A Study", body=PAPER_BODY, text=PAPER_TEXT)
        self.assertEqual(code, 0, log)
        parts = calls[-1][3]["contents"][0]["parts"]
        self.assertIn("application/pdf", parts[0]["inlineData"].values())  # 필드 이름 표기는 SDK 버전마다 다르다
        self.assertIn("**원문 확인** &nbsp;전문", out)
        self.assertEqual(XP.source_read(out), "전문")


if __name__ == "__main__":
    unittest.main()
