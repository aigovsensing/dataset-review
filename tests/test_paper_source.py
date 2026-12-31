"""논문 원문 확보와 '원문 확인' 표시: 읽지 않은 논문에 확정 판정이 붙지 않아야 한다."""

from __future__ import annotations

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

    def test_internal_addresses_are_refused(self) -> None:
        for url in ("http://127.0.0.1/a.pdf", "http://169.254.169.254/latest/meta-data", "file:///etc/passwd"):
            with self.assertRaises(ValueError):
                PS.fetch_bytes(url)


class FakeGenai:
    """google.genai 대역. 응답 본문과 url_context 조회 상태를 정해 준다."""

    def __init__(self, text: str, statuses=()) -> None:
        self.requests = []
        meta = NS(url_metadata=[NS(retrieved_url=u, url_retrieval_status=s) for u, s in statuses]) if statuses else None
        self.response = NS(text=text, model_version="gemini-x", usage_metadata=None,
                           candidates=[NS(finish_reason="STOP", url_context_metadata=meta, grounding_metadata=None)])

    def generate(self, _client, _model, contents, _config):
        self.requests.append(contents)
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
