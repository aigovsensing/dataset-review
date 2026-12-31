"""논문 원문 확보와 '원문 확인' 표시: 읽지 않은 논문에 확정 판정이 붙지 않아야 한다."""

from __future__ import annotations

import http.client
import json
import sys
import types
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import dataset_review as R  # noqa: E402
import export_paper_reviews as EP  # noqa: E402
import paper_review as P  # noqa: E402
import paper_source as PS  # noqa: E402

PDF = b"%PDF-1.7 body"
TITLE = "Scalable Hybrid Electrode-Based Capacitive Deionization Modules"


def page(text: str = "", head: str = "") -> bytes:
    return f"<html><head><title>t</title>{head}</head><body>{text}</body></html>".encode()


class Web:
    """주소 → 응답. 등록하지 않은 주소는 403 이다."""

    def __init__(self, pages: dict[str, bytes], ctype: dict[str, str] | None = None) -> None:
        self.pages, self.ctype, self.calls = pages, ctype or {}, []

    def __call__(self, url: str):
        self.calls.append(url)
        if url not in self.pages:
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
        data = self.pages[url]
        return data, self.ctype.get(url, "application/pdf" if data.startswith(b"%PDF") else "text/html")


class UrlRulesTest(unittest.TestCase):
    def test_every_url_in_the_field_is_used(self) -> None:
        text = "https://www.sciencedirect.com/journal/water-research\nhttps://www.sciencedirect.com/science/article/abs/pii/S1 (논문)."
        self.assertEqual(len(PS.input_urls(text)), 2)
        self.assertEqual(PS.input_urls("arxiv.org/abs/1512.03385"), ["https://arxiv.org/abs/1512.03385"])
        self.assertEqual(PS.input_urls("제목만 적음"), [])
        self.assertEqual(PS.input_urls("10.1038/s41586-021-03819-2\narXiv:1706.03762v7 [cs.CL]\ndoi: 10.1/x"),
                         ["https://doi.org/10.1038/s41586-021-03819-2", "https://arxiv.org/abs/1706.03762v7"])

    def test_known_sites_are_mapped_to_their_pdf(self) -> None:
        cases = {
            "https://arxiv.org/abs/1512.03385": "https://arxiv.org/pdf/1512.03385",
            "https://arxiv.org/abs/2401.00001v2?context=cs": "https://arxiv.org/pdf/2401.00001v2",
            "https://arxiv.org/pdf/1512.03385.pdf": "https://arxiv.org/pdf/1512.03385",
            "https://arxiv.org/html/2401.00001v2": "https://arxiv.org/pdf/2401.00001v2",
            "https://arxiv.org/abs/cs/0112017": "https://arxiv.org/pdf/cs/0112017",
            "https://huggingface.co/papers/2401.00001": "https://arxiv.org/pdf/2401.00001",
            "https://openreview.net/forum?id=Ab-C_1&noteId=x": "https://openreview.net/pdf?id=Ab-C_1",
            "https://aclanthology.org/2020.acl-main.1/": "https://aclanthology.org/2020.acl-main.1.pdf",
            "https://aclanthology.org/2020.acl-main.1.pdf": "https://aclanthology.org/2020.acl-main.1.pdf",
            "https://openaccess.thecvf.com/content/CVPR2023/html/A_B_CVPR_2023_paper.html":
                "https://openaccess.thecvf.com/content/CVPR2023/papers/A_B_CVPR_2023_paper.pdf",
            "https://github.com/o/r/blob/main/docs/a.pdf": "https://github.com/o/r/raw/main/docs/a.pdf",
            "https://huggingface.co/datasets/o/r/blob/main/a.pdf": "https://huggingface.co/datasets/o/r/resolve/main/a.pdf",
            "https://github.com/o/r/blob/main/README.md": "https://github.com/o/r/blob/main/README.md",
            "https://example.org/paper": "https://example.org/paper",
        }
        for url, want in cases.items():
            self.assertEqual(PS.to_pdf_url(url), want, url)


class AttachmentTest(unittest.TestCase):
    def test_every_github_attachment_format_is_recognised(self) -> None:
        body = ("### 설명 (Description)\n\n[paper v1.2.pdf](https://github.com/user-attachments/files/212/paper.v1.2.pdf)\n"
                "[b.pdf](https://github.com/o/r/files/123/b.pdf)\n"
                "https://github.com/user-attachments/assets/0f1e2d3c-aaaa-bbbb-cccc-0123456789ab")
        self.assertEqual(sorted(P.attachment_urls(body)), [
            "https://github.com/o/r/files/123/b.pdf",
            "https://github.com/user-attachments/assets/0f1e2d3c-aaaa-bbbb-cccc-0123456789ab",
            "https://github.com/user-attachments/files/212/paper.v1.2.pdf"])


class CollectTest(unittest.TestCase):
    def collect(self, web: Web, urls=(), attachments=(), title="", arxiv=""):
        with mock.patch.object(PS, "fetch_bytes", web), mock.patch.object(PS, "arxiv_pdf_by_title", lambda _t: arxiv):
            return PS.collect(list(urls), list(attachments), title)

    def test_second_url_is_tried_when_the_first_is_not_the_paper(self) -> None:
        web = Web({"https://j.org/home": page("학술지 소개 " * 300), "https://j.org/paper.pdf": PDF})
        got = self.collect(web, ["https://j.org/home", "https://j.org/paper.pdf"])
        self.assertEqual((got.pdf, got.pdf_url), (PDF, "https://j.org/paper.pdf"))

    def test_attached_pdf_comes_before_the_url(self) -> None:
        web = Web({"a": PDF + b"1", "https://j.org/p.pdf": PDF})
        got = self.collect(web, ["https://j.org/p.pdf"], ["a"])
        self.assertEqual((got.pdf_url, got.via, web.calls), ("a", "이슈 첨부", ["a"]))

    def test_pdf_announced_by_the_page_is_followed(self) -> None:
        web = Web({"https://j.org/abs/1": page(head='<meta name="citation_pdf_url" content="/pdf/1">') + b'<a href="/other.pdf">x</a>',
                   "https://j.org/pdf/1": PDF, "https://j.org/other.pdf": PDF + b"other"})
        got = self.collect(web, ["https://j.org/abs/1"])
        self.assertEqual((got.pdf_url, got.via), ("https://j.org/pdf/1", "논문 페이지에 안내된 PDF"))

    def test_login_page_labelled_as_pdf_is_not_taken_for_the_paper(self) -> None:
        web = Web({"https://j.org/p.pdf": page("Sign in")}, {"https://j.org/p.pdf": "application/pdf; html"})
        got = self.collect(web, ["https://j.org/p.pdf"])
        self.assertIsNone(got.pdf)
        self.assertEqual(got.pages, [])
        self.assertIn("본문이 거의 없음", got.failures[0])

    def test_blocked_paper_falls_back_to_the_same_title_on_arxiv(self) -> None:
        web = Web({"https://arxiv.org/pdf/1": PDF})
        got = self.collect(web, ["https://www.sciencedirect.com/x"], title=TITLE, arxiv="https://arxiv.org/pdf/1")
        self.assertEqual((got.pdf, got.via), (PDF, "같은 제목의 arXiv 공개본"))
        self.assertIn("HTTP 403", got.failures[0])

    def test_pages_that_point_to_each_other_do_not_loop(self) -> None:
        link = '<meta name="citation_pdf_url" content="https://j.org/{}">'
        web = Web({f"https://j.org/{i}": page(head=link.format(i + 1)) for i in range(100)})
        self.assertIsNone(self.collect(web, ["https://j.org/0"]).pdf)
        self.assertLessEqual(len(web.calls), PS.MAX_FETCHES)

    def test_only_an_identical_title_is_accepted_from_arxiv(self) -> None:
        feed = lambda t: (200, "", f'<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/2401.1v1</id><title>{t}</title></entry></feed>')  # noqa: E731
        with mock.patch.object(PS.ES, "http_get", lambda _u: feed(TITLE.lower().replace("-", " "))):
            self.assertEqual(PS.arxiv_pdf_by_title(TITLE), "https://arxiv.org/pdf/2401.1v1")
        with mock.patch.object(PS.ES, "http_get", lambda _u: feed(TITLE + " II")):
            self.assertEqual(PS.arxiv_pdf_by_title(TITLE), "")
        with mock.patch.object(PS.ES, "http_get", side_effect=AssertionError("짧은 제목은 조회하지 않는다")):
            self.assertEqual(PS.arxiv_pdf_by_title("Survey"), "")

    def test_title_search_has_a_second_source_when_arxiv_is_rate_limited(self) -> None:
        def get(url, _headers=None):
            if "arxiv.org" in url:
                return 429, "", ""
            return 200, "", json.dumps([{"paper": {"id": "9999.1", "title": TITLE + " II"}}, {"paper": {"id": "2401.00001", "title": TITLE}}])
        with mock.patch.object(PS.ES, "http_get", get):
            self.assertEqual(PS.arxiv_pdf_by_title(TITLE), "https://arxiv.org/pdf/2401.00001")
        with mock.patch.object(PS.ES, "http_get", lambda _u, _h=None: (429, "", "")):
            self.assertEqual(PS.arxiv_pdf_by_title(TITLE), "")

    def test_a_short_outage_is_retried_but_a_refusal_is_not(self) -> None:
        def failing(*errors):
            answers = [*errors, (PDF, "application/pdf")]

            def fetch(_url):
                answer = answers.pop(0)
                if isinstance(answer, Exception):
                    raise answer
                return answer
            return fetch
        error_code = lambda code: urllib.error.HTTPError("u", code, "x", {}, None)  # noqa: E731
        with mock.patch.object(PS.time, "sleep") as sleep:
            for error, read in ((error_code(503), True), (error_code(429), True), (ConnectionResetError("reset"), True), (http.client.IncompleteRead(b""), True),
                                (TimeoutError("slow"), False), (urllib.error.URLError(TimeoutError("slow")), False), (error_code(403), False), (error_code(404), False), (ValueError("내부 주소"), False)):
                sleep.reset_mock()
                got = self.collect(failing(error), ["https://j.org/p.pdf"])
                self.assertEqual((got.pdf is not None, sleep.called), (read, read), error)
            self.assertIsNone(self.collect(failing(error_code(503), error_code(503)), ["https://j.org/p.pdf"]).pdf)  # 두 번까지만

    def test_a_copy_protected_pdf_is_not_replaced_by_another_paper(self) -> None:
        locked = PDF + b" trailer << /Encrypt 12 0 R >>"  # 복사만 막은 파일은 모델이 읽을 수 있다
        got = self.collect(Web({"a": locked, "https://j.org/p.pdf": PDF}), ["https://j.org/p.pdf"], ["a"])
        self.assertEqual((got.pdf, got.via, got.unused), (locked, "이슈 첨부", ["https://j.org/p.pdf"]))

    def test_time_for_finding_the_paper_is_limited(self) -> None:
        clock = [0.0]

        def slow(url):
            clock[0] += 240
            raise TimeoutError("slow")
        urls = [f"https://j.org/{i}.pdf" for i in range(6)]
        with mock.patch.object(PS.time, "monotonic", lambda: clock[0]):
            got = self.collect(slow, urls)
        self.assertLessEqual(clock[0], PS.MAX_SECONDS + 240)
        self.assertIn("시간을 다 써", got.failures[-1])

    def test_two_versions_of_one_arxiv_paper_are_the_same_paper(self) -> None:
        web = Web({"https://arxiv.org/pdf/1512.03385v1": PDF})
        got = self.collect(web, ["https://arxiv.org/pdf/1512.03385v1", "https://arxiv.org/abs/1512.03385", "https://arxiv.org/abs/1706.03762"])
        self.assertEqual(got.unused, ["https://arxiv.org/abs/1706.03762"])

    def test_addresses_that_were_not_opened_are_listed(self) -> None:
        got = self.collect(Web({"https://arxiv.org/pdf/1810.04805": PDF}), ["https://arxiv.org/abs/1810.04805", "https://arxiv.org/abs/1907.11692"])
        self.assertEqual(got.unused, ["https://arxiv.org/abs/1907.11692"])
        self.assertEqual(self.collect(Web({}), ["https://a.org/x"]).unused, [])

    def test_titles_are_compared_loosely(self) -> None:
        for asked, found, want in ((TITLE, TITLE.upper() + ".", True), ("ResNet", "Deep Residual Learning for Image Recognition", None),
                                   ("Deep Residual Learning for Image Recognition", "Attention Is All You Need", False),
                                   ("Deep Residual Learning for Image Recognition", "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding", False),
                                   ("BERT Pre-training of Deep Bidirectional Transformers", "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding", True),
                                   ("이미지 인식을 위한 심층 잔차 학습", "Deep Residual Learning for Image Recognition", None), ("", "x", None)):
            self.assertEqual(PS.same_title(asked, found), want, (asked, found))

    def test_internal_addresses_are_refused(self) -> None:
        for url in ("http://127.0.0.1/a.pdf", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd"):
            with self.assertRaises(ValueError):
                PS.fetch_bytes(url)


class FakeGenai:
    """google.genai 대역. 응답 본문과 url_context 조회 상태를 정해 준다."""

    def __init__(self, text: str, statuses=()) -> None:
        self.requests = []
        self.answers: list = []  # (본문, 종료 사유) 를 차례로 답한다. 비어 있으면 늘 같은 답
        meta = NS(url_metadata=[NS(retrieved_url=u, url_retrieval_status=s) for u, s in statuses]) if statuses else None
        self.response = NS(text=text, model_version="gemini-x", usage_metadata=None,
                           candidates=[NS(finish_reason="STOP", url_context_metadata=meta, grounding_metadata=None)])

    def generate(self, _client, _model, contents, _config):
        self.requests.append(contents)
        if self.answers:
            answer = self.answers[min(len(self.requests), len(self.answers)) - 1]
            if isinstance(answer, Exception):
                raise answer
            text, reason = answer
            old = self.response.candidates[0]
            return NS(**{**vars(self.response), "text": text, "candidates": [NS(**{**vars(old), "finish_reason": reason})]})
        return self.response

    def modules(self) -> dict:
        class Any:
            def __init__(self, **kw):
                self.__dict__.update(kw)

            @classmethod
            def from_bytes(cls, **kw):
                return cls(**kw)
        t = types.ModuleType("google.genai.types")
        for name in ("Tool", "UrlContext", "GoogleSearch", "GenerateContentConfig", "ThinkingConfig", "Part"):
            setattr(t, name, Any)
        genai = types.ModuleType("google.genai")
        genai.Client, genai.types = (lambda **_k: NS()), t
        google = types.ModuleType("google")
        google.genai = genai
        return {"google": google, "google.genai": genai, "google.genai.types": t}


BODY = "### 논문 제목\n\n{title}\n\n### 논문 PDF / 웹사이트 URL\n\n{urls}\n\n### 설명 (Description)\n\nHighlights: 요청자 메모"
RESULT = ("## 종합의견\n\n{line}- **실험 데이터셋 사용 논문 여부: 아니오**\n- **데이터 유형: 자체 생성**\n"
          "- **개인정보: 미포함**\n- **저작권: 문제없음**\n- 한 줄 요약: 요약\n")


class PaperReviewTest(unittest.TestCase):
    def review(self, web: Web, urls: str, statuses=(), line: str = "", title: str = TITLE):
        fake = FakeGenai(RESULT.format(line=line), statuses)
        P._SOURCE_CACHE.clear()
        with mock.patch.dict(sys.modules, fake.modules()), mock.patch.object(R, "generate_with_retry", fake.generate), \
                mock.patch.object(PS, "fetch_bytes", web), mock.patch.object(PS, "arxiv_pdf_by_title", lambda _t: ""):
            body = BODY.format(title=title, urls=urls)
            out = P.run_paper_review("[논문검토] x", body, "k1")
            P.run_paper_review("[논문검토] x", body, "k2")
        return out, EP.parse_paper(out), fake

    def test_blocked_paper_is_reported_as_unread(self) -> None:
        web = Web({})
        out, row, fake = self.review(web, "https://www.sciencedirect.com/journal/w\nhttps://www.sciencedirect.com/science/article/pii/S1",
                                     [("https://www.sciencedirect.com/journal/w", "UrlRetrievalStatus.URL_RETRIEVAL_STATUS_ERROR")])
        self.assertTrue(out.startswith("> ⚠️ **논문 원문을 읽지 못했습니다"))
        self.assertIn("article/pii/S1 — HTTP 403", out)
        self.assertEqual(row["source_read"], "미확인")
        self.assertEqual(row["copyright"], "문제없음")  # 경고 문구가 필드 추출을 방해하지 않는다
        self.assertIn("article/pii/S1", fake.requests[0][0])
        self.assertIn("요청자가 적은 메모이므로", fake.requests[0][0])
        self.assertEqual(len(web.calls), 2, "API 키를 바꿔 재시도해도 같은 주소를 다시 내려받지 않는다")

    def test_pdf_is_reported_as_full_text(self) -> None:
        out, row, fake = self.review(Web({"https://arxiv.org/pdf/1512.03385": PDF}), "https://arxiv.org/abs/1512.03385")
        self.assertEqual(row["source_read"], "전문")
        self.assertNotIn("읽지 못했습니다", out)
        self.assertEqual(fake.requests[0][0].data, PDF)

    def test_web_page_is_reported_as_page_only_when_it_was_really_read(self) -> None:
        url = "https://example.org/p"
        ok = [(url, "URL_RETRIEVAL_STATUS_SUCCESS")]
        paper = Web({url: page(f"<h1>{TITLE}</h1> " + "abstract text " * 100)})
        self.assertEqual(self.review(Web({}), url, ok)[1]["source_read"], "웹페이지")
        self.assertEqual(self.review(paper, url)[1]["source_read"], "웹페이지")
        self.assertIn("abstract text", self.review(paper, url)[2].requests[0][0])
        # 다른 페이지(학술지 첫 화면 등)만 읽었거나, 모델이 원문이 아니라고 밝힌 경우
        self.assertEqual(self.review(Web({url: page("journal home " * 200)}), url)[1]["source_read"], "미확인")
        self.assertEqual(self.review(Web({}), url, ok, "- **원문 확인: 미확인**\n")[1]["source_read"], "미확인")
        self.assertEqual(self.review(Web({}), url, ok, "- **원문 확인: 웹페이지**\n")[1]["source_read"], "웹페이지")

    def test_older_results_are_classified_without_the_new_line(self) -> None:
        self.assertEqual(EP.source_read("**원문 판독 방식:** PDF 원문 직접 판독(inline)"), "전문")
        self.assertEqual(EP.source_read("**원문 판독 방식:** 웹페이지 원문 판독(url_context) ⚠️"), "미확인")
        self.assertEqual(EP.source_read(""), "")


FULL = RESULT + "\n## 1. Personal\n- **Result:** 미포함\n\n## 2. Copyright\n- **Result:** 문제없음\n\n## 3. Dataset\n- **Result:** 자체 생성\n"


class PaperAnswerTest(unittest.TestCase):
    """논문이 아닌 답, 다른 논문, 열리지 않는 파일을 '검토 완료'로 내보내지 않는다."""

    URL = "https://example.org/p.pdf"

    def review(self, *answers, web=None, title=TITLE, urls=URL, body=None, arxiv="", chain=2):
        self.fake = FakeGenai("", ())
        self.fake.answers = [a if isinstance(a, (tuple, Exception)) else (a, "STOP") for a in answers]
        P._SOURCE_CACHE.clear()
        with mock.patch.dict(sys.modules, self.fake.modules()), mock.patch.object(R, "generate_with_retry", self.fake.generate), \
                mock.patch.object(R, "build_model_chain", lambda _m: [f"m{i}" for i in range(chain)]), \
                mock.patch.object(PS, "fetch_bytes", web or Web({self.URL: PDF})), mock.patch.object(PS, "arxiv_pdf_by_title", lambda _t: arxiv):
            return P.run_paper_review("[논문검토] " + title, BODY.format(title=title, urls=urls) if body is None else body, "k")

    def test_a_different_paper_is_reported(self) -> None:
        other = "BERT: Pre-training of Deep Bidirectional Transformers (Long Paper)"
        for line, warned in ((f"- **원문 제목:** {other} (요청한 논문과 같음: 아니오)\n", True), (f"- **원문 제목:** {TITLE} (요청한 논문과 같음: 예)\n", False),
                             ("- **원문 제목: 다른 말로 쓴 제목** (요청한 논문과 같음: **예**)\n", False), (f"- **원문 제목:** {other}\n", False),
                             (f"- **원문 제목:** {other} (요청한 논문과 같음: 아니오 — 표기만 다르고 같은 논문임)\n", False),
                             ("- **원문 제목:** 확인할 수 없음 (요청한 논문과 같음: 아니오)\n", False),
                             ("- **원문 제목:** 확인 불가\n", False), ("", False)):
            out = self.review(FULL.format(line=line))
            self.assertEqual("다른 논문을 읽고 작성한" in out, warned, line)
            self.assertEqual(EP.parse_paper(out)["source_read"], "미확인" if warned else "전문", line)
            if warned:
                self.assertIn(f"“{other}”", out)
        out = self.review(FULL.format(line=f"- **원문 제목:** {other}\n"), title="", body=f"### 논문 PDF / 웹사이트 URL\n\n{self.URL}\n")
        self.assertNotIn("다른 논문을 읽고", out)  # 제목을 적지 않은 요청
        no = FULL.format(line=f"- **원문 제목:** {other} (요청한 논문과 같음: 아니오)\n")
        for asked in ("https://arxiv.org/abs/1810.04805", "이 논문 검토 부탁드립니다", "arXiv 1810.04805"):  # 견줄 제목이 아니다
            self.assertNotIn("다른 논문을 읽고", self.review(no, title=asked), asked)
        with mock.patch.object(P, "derive_paper_title", lambda *_: "검토 부탁드립니다"):  # 이슈 제목은 논문 제목이 아닐 수 있다
            self.assertNotIn("다른 논문을 읽고", self.review(no, title="", body=f"### 논문 PDF / 웹사이트 URL\n\n{self.URL}\n"))
        # 모델이 같은지 답하지 않았으면 읽은 제목만 알린다
        self.assertIn(f"**읽은 원문의 제목** &nbsp;{other.split(' (')[0]}", self.review(FULL.format(line=f"- **원문 제목:** {other}\n")))
        # 읽지 못했다고도 밝혔으면 그 안내(실패한 주소 포함)가 먼저다
        out = self.review(FULL.format(line=f"- **원문 제목:** {other} (요청한 논문과 같음: 아니오)\n- **원문 확인: 미확인**\n"))
        self.assertTrue(out.startswith("> ⚠️ **논문 원문을 읽지 못했습니다"))

    def test_the_model_can_say_that_the_file_is_not_readable(self) -> None:
        out = self.review(FULL.format(line="- **원문 확인: 미확인**\n"))
        self.assertEqual(EP.parse_paper(out)["source_read"], "미확인")
        self.assertTrue(out.startswith("> ⚠️ **논문 원문을 읽지 못했습니다"))

    def test_a_refusal_is_not_a_review(self) -> None:
        good = FULL.format(line="")
        self.assertIn("개인정보: 미포함", self.review("죄송합니다. 이 논문은 검토할 수 없습니다.", good))
        self.assertEqual(len(self.fake.requests), 2)
        with self.assertRaisesRegex(R.NoReviewError, "거절했거나"):
            self.review("## 종합의견\n\n죄송합니다. 검토할 수 없습니다.")
        self.assertEqual(len(self.fake.requests), 4)

    def test_quota_is_not_spent_on_answers_that_will_not_get_better(self) -> None:
        class Quota(Exception):
            code = 429
        good, part = FULL.format(line=""), FULL.format(line="").split("\n## 3.")[0]
        with mock.patch.object(PS.time, "sleep"):
            for answers, calls in (((Quota("429"), "검토할 수 없습니다."), 5), (("검토할 수 없습니다.",), 4)):
                with self.assertRaisesRegex(R.NoReviewError, "거절했거나"):
                    self.review(*answers, chain=7)
                self.assertEqual(len(self.fake.requests), calls)
            for answers, calls in (((part, RESULT.format(line="")), 2), ((part, "검토할 수 없습니다."), 2), ((part, Quota("429")), 2),
                                   (((good, "FinishReason.RECITATION"),), 4), (((good, "FinishReason.RECITATION"), Quota("429")), 3)):
                out = self.review(*answers, chain=7)
                self.assertIn("## 2. Copyright", out)  # 더 온전한 답을 쓴다
                self.assertEqual(len(self.fake.requests), calls, answers)

    def test_an_interrupted_answer_is_written_again(self) -> None:
        good, part = FULL.format(line=""), RESULT.format(line="")
        out = self.review((part, "FinishReason.RECITATION"), good)
        self.assertIn("## 3. Dataset", out)
        self.assertNotIn("잘렸을 수", out)
        out = self.review((part, "FinishReason.RECITATION"))  # 모든 모델이 같은 곳에서 끊기면 있는 만큼 싣고 알린다
        self.assertIn("중간에 잘렸을 수 있습니다", out)
        self.assertEqual(len(self.fake.requests), 4)
        self.assertIn("토큰 한도로 중간에", self.review((part, "FinishReason.MAX_TOKENS")))
        self.assertEqual(len(self.fake.requests), 2)
        self.assertIn("상세 항목 1, 2, 3번을 쓰지 않았습니다", self.review(part))
        self.assertEqual(len(self.fake.requests), 2)

    def test_the_summary_is_kept_whatever_its_heading_looks_like(self) -> None:
        for head in ("### 종합의견", "## Ⅰ. 종합의견", "**종합의견**", "# 📋 종합 의견", "종합의견:", "## 1) 종합의견 (Summary)",
                     "## 종합 의견 요약", "## 종합 의견 및 결론", "## 종합 의견 - 요약", "## 종합 검토 의견", "## 종합평가", "## Overall Opinion"):
            out = self.review(FULL.format(line="").replace("## 종합의견", head))
            row = EP.parse_paper(out)
            self.assertEqual((row["experiment"], row["privacy"], row["summary"]), ("아니오", "미포함", "요약"), head)
            self.assertIn("\n## 종합의견\n", out, head)
            self.assertEqual(len(self.fake.requests), 1, head)

    def test_a_subheading_with_the_same_name_does_not_drop_the_review(self) -> None:
        text = FULL.format(line="").replace("\n\n## ", "\n\n**종합 의견**\n\n끝 문장\n\n## ") + "\n## 결론\n\n### 종합 의견\n\n맨 끝 문장\n"
        for version in (text, text.replace("## 종합의견", "## 종합 의견", 1)):
            out = self.review(version)
            for part in ("한 줄 요약", "## 1. Personal", "## 2. Copyright", "끝 문장", "맨 끝 문장"):
                self.assertIn(part, out)

    def test_section_headings_may_be_written_differently(self) -> None:
        for style in ("## {}) ", "## ({}) ", "## [{}] ", "## 🔒 {}. ", "## 제{}항 ", "## {} - ", "**{}.** "):
            text = FULL.format(line="")
            for n in "123":
                text = text.replace(f"## {n}. ", style.format(n))
            out = self.review(text)
            self.assertNotIn("쓰지 않았습니다", out, style)
            self.assertEqual(len(self.fake.requests), 1, style)

    def test_another_source_is_tried_when_the_model_cannot_open_the_pdf(self) -> None:
        class ApiError(Exception):
            code = 400
        web = Web({self.URL: PDF + b"/Encrypt 3 0 R", "https://arxiv.org/pdf/1": PDF})
        out = self.review(ApiError("400 The document has no pages."), FULL.format(line=""), web=web, arxiv="https://arxiv.org/pdf/1")
        self.assertIn(f"**열지 못한 PDF** &nbsp;{self.URL}", out)
        self.assertIn("같은 제목의 arXiv 공개본", out)
        self.assertEqual([r[0].data for r in self.fake.requests], [PDF + b"/Encrypt 3 0 R", PDF])
        with self.assertRaises(ApiError):  # 모델 설정에 관한 오류의 "documentation"을 파일 탓으로 읽지 않는다
            self.review(ApiError("400 Thinking is not enabled. See the documentation for details."))

    def test_a_file_the_model_cannot_open_is_not_blamed_on_the_key(self) -> None:
        class ApiError(Exception):
            code = 400
        with self.assertRaises(R.UnreadablePaperError) as caught:
            self.review(ApiError("400 INVALID_ARGUMENT. The document has no pages."), web=Web({self.URL: PDF + b"/Encrypt 3 0 R"}))
        self.assertIn("논문 PDF 를 열 수 없습니다(암호가 걸린 파일", str(caught.exception))
        for text in (R.classify_failure(caught.exception), P.RT.english_failure_notice(caught.exception)):
            self.assertRegex(text, "PDF")
            self.assertNotIn("GEMINI", text)
        for message in ("400 API key not valid. Please pass a valid API key.", "400 INVALID_ARGUMENT thinking_budget"):
            with self.assertRaises(ApiError):
                self.review(ApiError(message))

    def test_the_header_tells_what_was_not_read(self) -> None:
        good = FULL.format(line="- **원문 확인: 웹페이지**\n")
        out = self.review(good, urls=self.URL + "\nhttps://example.org/second")
        self.assertIn("**읽지 않은 주소** &nbsp;https://example.org/second", out)
        self.assertNotIn("읽지 않은 주소", self.review(good))
        page_url = "https://example.org/abs"
        web = Web({page_url: page(f"<h1>{TITLE}</h1> " + "abstract text " * 100, '<meta name="citation_pdf_url" content="/full.pdf">')})
        out = self.review(good, web=web, urls=page_url)
        self.assertIn("**열지 못한 주소** &nbsp;https://example.org/full.pdf — HTTP 403", out)
        self.assertIn("[열지 못한 주소] https://example.org/full.pdf", self.fake.requests[0][0])
        self.assertEqual(EP.parse_paper(out)["source_read"], "웹페이지")
        # 제목을 적지 않은 요청: 내려받은 본문이 논문이라고 모델이 밝히면 읽은 것이다
        blank = f"### 논문 PDF / 웹사이트 URL\n\n{page_url}\n"
        self.assertEqual(EP.parse_paper(self.review(good, web=web, title="", body=blank))["source_read"], "웹페이지")
        self.assertEqual(EP.parse_paper(self.review(FULL.format(line=""), web=web, title="", body=blank))["source_read"], "미확인")

    def test_a_request_with_only_a_title(self) -> None:
        body = f"### 논문 제목\n\n{TITLE}\n"
        out = self.review(FULL.format(line=""), body=body, web=Web({"https://arxiv.org/pdf/1": PDF}), arxiv="https://arxiv.org/pdf/1")
        self.assertIn("같은 제목의 arXiv 공개본", out)
        with self.assertRaisesRegex(R.MissingInputError, "검토할 논문 URL 이 없습니다"):
            self.review(FULL.format(line=""), body=body)
        self.assertEqual(self.fake.requests, [])


class LengthLimitTest(unittest.TestCase):
    URL = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/" + "A" * 300

    def text(self, cites: int, body: str = "문장 ") -> str:
        lines = "".join(f"{body}[{i % 3 + 1}]({self.URL}) ([출처 2]({self.URL}))\n" for i in range(cites))
        return f"## 종합의견\n{lines}### 소송 리스크\n확인된 소송 있음\n\n## 📚 근거 및 출처 — 3건\n\n" + \
            "\n".join(f"{i}. [자료]({self.URL})" for i in (1, 2, 3)) + "\n\n---\n_자동 생성_"

    def test_long_citation_links_are_shortened_instead_of_cutting_the_review(self) -> None:
        out = R.enforce_length_limit(self.text(200))
        self.assertLess(len(out), R.MAX_COMMENT_CHARS)
        self.assertIn("확인된 소송 있음", out)
        self.assertEqual(out.count(self.URL), 3)
        self.assertNotIn("생략되었습니다", out)

    def test_short_reviews_keep_their_links_and_huge_ones_are_still_cut(self) -> None:
        short = self.text(3)
        self.assertEqual(R.enforce_length_limit(short), short)
        huge = R.enforce_length_limit(self.text(200, "긴 문장 " * 100))
        self.assertLessEqual(len(huge), R.MAX_COMMENT_CHARS)
        self.assertIn("생략되었습니다", huge)

    def test_link_without_an_entry_in_the_source_list_is_kept(self) -> None:
        text = f"본문 [9]({self.URL}) [1]({self.URL})\n## 📚 근거\n1. [자료]({self.URL})"
        self.assertIn(f"[9]({self.URL}) [1]\n", R.compact_citations(text))
        self.assertEqual(R.compact_citations("본문 [1](https://a.b/c)"), "본문 [1](https://a.b/c)")

    def test_plain_output_cut_by_the_token_limit_is_detected(self) -> None:
        self.assertTrue(R.output_truncated(NS(candidates=[NS(finish_reason="FinishReason.MAX_TOKENS")])))
        self.assertFalse(R.output_truncated(NS(candidates=[NS(finish_reason="STOP")])))
        self.assertFalse(R.output_truncated(NS()))


if __name__ == "__main__":
    unittest.main()
