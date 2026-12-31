"""1차 자료 근거 수집(scripts/evidence_sources.py) 테스트. 네트워크는 쓰지 않는다(http_get 을 대체)."""

from __future__ import annotations

import base64
import gzip
import json
import os
import socket
import threading
import time
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import evidence_sources as ES  # noqa: E402

HF_JSON = json.dumps({
    "id": "stanfordnlp/imdb", "author": "stanfordnlp", "gated": False, "lastModified": "2024-01-04T12:09:45.000Z",
    "downloads": 100, "tags": ["license:other", "task_categories:text-classification", "language:en", "private:false"],
    "description": "\n\tDataset Card for imdb\n\nLarge Movie Review Dataset.",
    "cardData": {"license": ["other"], "source_datasets": ["original"], "pretty_name": "IMDB"},
})
HF_README = ("---\nlicense: other\n---\n# IMDB\nSome intro text about the dataset. " + "filler " * 200 +
             "The reviews were collected from the web; the license is custom and users must obtain consent. " + "tail " * 50)
GH_REPO = json.dumps({"html_url": "https://github.com/numenta/NAB", "license": {"spdx_id": "AGPL-3.0", "name": "GNU AGPL v3"},
                      "archived": False, "fork": False, "pushed_at": "2025-01-01T00:00:00Z", "stargazers_count": 1900,
                      "topics": ["anomaly-detection"], "description": "Numenta Anomaly Benchmark"})
GH_LICENSE = json.dumps({"html_url": "https://github.com/numenta/NAB/blob/master/LICENSE",
                         "content": base64.b64encode(b"GNU AFFERO GENERAL PUBLIC LICENSE Version 3").decode()})
GH_README = json.dumps({"html_url": "https://github.com/numenta/NAB#readme",
                        "content": base64.b64encode(b"# NAB\nThe data is released under the AGPL license.").decode()})
ARXIV_XML = """<?xml version='1.0'?><feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
<entry><id>http://arxiv.org/abs/1512.03385v1</id><title>Deep Residual Learning for Image Recognition</title>
<summary>We present a residual learning framework.</summary><published>2015-12-10T00:00:00Z</published>
<author><name>Kaiming He</name></author><arxiv:comment>Tech report</arxiv:comment></entry></feed>"""
ARXIV_ABS = '<html><a href="http://arxiv.org/licenses/nonexclusive-distrib/1.0/">license</a></html>'


class FakeWeb:
    """URL 에 포함된 문자열로 응답을 고르는 가짜 http_get."""

    def __init__(self, routes: dict[str, tuple[int, str, str]]) -> None:
        self.routes, self.calls = routes, []

    def __call__(self, url, headers=None, max_bytes=0):
        self.calls.append(url)
        for key, resp in self.routes.items():
            if key in url:
                return resp
        return 404, "", ""


class SafetyTest(unittest.TestCase):
    def test_blocks_internal_and_unsafe_urls(self) -> None:
        for bad in ("http://127.0.0.1/", "http://10.0.0.5/x", "http://169.254.169.254/latest/meta-data/",
                    "http://[::1]/", "ftp://example.com/x", "file:///etc/passwd", "http://192.168.1.1/",
                    "https://example.com:8443/x", "http://0.0.0.0/"):
            with self.assertRaises(ValueError, msg=bad):
                ES._check_url(bad)

    def test_a_server_that_drips_bytes_is_given_up(self) -> None:
        class Drip:
            sent = 0

            def read1(self, size: int) -> bytes:
                self.sent += 1
                return b"x"
        clock = iter(range(0, 10_000, 10))
        slow = Drip()
        with mock.patch.object(ES.time, "monotonic", lambda: next(clock)), self.assertRaises(TimeoutError):
            ES._read(slow, 1_000_000)
        self.assertLess(slow.sent, 10)
        self.assertEqual(ES._read(Drip(), 5), b"xxxxx")

    def test_clean_strips_control_chars_and_limits(self) -> None:
        self.assertEqual(ES.clean("a\x00b\x07c \n\t d"), "a b c d")
        self.assertEqual(len(ES.clean("x" * 5000, 100)), 100)


class ParsingTest(unittest.TestCase):
    def test_classify_url(self) -> None:
        c = ES.classify_url
        self.assertEqual(c("https://huggingface.co/datasets/stanfordnlp/imdb"), ("hf", ("stanfordnlp/imdb",)))
        self.assertEqual(c("https://huggingface.co/datasets/squad"), ("hf", ("squad",)))
        self.assertEqual(c("https://github.com/numenta/NAB.git"), ("github", ("numenta", "NAB")))
        self.assertEqual(c("https://arxiv.org/abs/1512.03385v2"), ("arxiv", ("1512.03385",)))
        self.assertEqual(c("https://arxiv.org/pdf/1512.03385.pdf"), ("arxiv", ("1512.03385",)))
        self.assertEqual(c("https://zenodo.org/records/19102416"), ("zenodo", ("19102416",)))
        self.assertEqual(c("https://doi.org/10.1109/CVPR.2016.90"), ("doi", ("10.1109/CVPR.2016.90",)))
        self.assertEqual(c("https://www.kaggle.com/datasets/a/b")[0], "generic")

    def test_addresses_without_https_are_read_only_from_address_fields(self) -> None:
        got = ES.extract_urls({"dataset_repo_url": "huggingface.co/datasets/a/b\nwww.kaggle.com/datasets/c/d, https://github.com/e/f",
                               "paper_urls": "arxiv.org/abs/2401.00001", "extra_notes": "github.com/x/y 참고", "code_repo_url": "https://my.github.com/z me@github.com/q"})
        self.assertEqual(got, ["https://huggingface.co/datasets/a/b", "https://www.kaggle.com/datasets/c/d", "https://github.com/e/f",
                               "https://arxiv.org/abs/2401.00001", "https://my.github.com/z"])

    def test_extract_urls_orders_by_priority_and_dedupes(self) -> None:
        f = {"dataset_repo_url": "https://huggingface.co/datasets/a/b\nhttps://zenodo.org/records/1.",
             "paper_urls": "see https://arxiv.org/abs/1512.03385, and https://huggingface.co/datasets/a/b",
             "extra_notes": "note (https://example.com/page)"}
        self.assertEqual(ES.extract_urls(f), ["https://huggingface.co/datasets/a/b", "https://zenodo.org/records/1",
                                              "https://arxiv.org/abs/1512.03385", "https://example.com/page"])

    def test_keyword_windows_finds_license_sentences(self) -> None:
        out = ES.keyword_windows("x " * 500 + "This dataset is released under CC BY 4.0 license. " + "y " * 500)
        self.assertIn("CC BY 4.0", out)
        self.assertLess(len(out), 2500)

    def test_html_title_description_jsonld_and_text(self) -> None:
        doc = ('<html><head><title>My Dataset</title><meta name="description" content="A dataset of faces">'
               '<script type="application/ld+json">{"@type":"Dataset","name":"MyDS","license":"https://creativecommons.org/licenses/by/4.0/"}</script>'
               '<style>.x{}</style></head><body><nav>menu</nav><p>Visible text about consent.</p><script>var a=1</script></body></html>')
        pg = ES.parse_html(doc)
        self.assertEqual(pg["title"], "My Dataset")
        self.assertEqual(pg["description"], "A dataset of faces")
        self.assertIn("Visible text about consent.", pg["text"])
        self.assertNotIn("var a", pg["text"])
        self.assertNotIn("menu", pg["text"])
        self.assertIn("license=https://creativecommons.org/licenses/by/4.0/", ES.jsonld_facts(pg["jsonld"]))

    def test_arxiv_rejects_entity_expansion(self) -> None:
        self.assertEqual(ES._arxiv_entries('<!DOCTYPE x [<!ENTITY a "b">]><feed/>'), [])
        self.assertEqual(ES._arxiv_entries("not xml"), [])


class SourceFetchTest(unittest.TestCase):
    def test_hf_dataset_reports_license_and_readme_windows(self) -> None:
        web = FakeWeb({"/api/datasets/": (200, "application/json", HF_JSON),
                       "/raw/main/README.md": (200, "text/plain", HF_README)})
        with mock.patch.object(ES, "http_get", web):
            ev = ES.hf_dataset("stanfordnlp/imdb")
        self.assertEqual(len(ev), 2)
        self.assertIn("license=['other']", ev[0][2])
        self.assertEqual(ev[0][1], "https://huggingface.co/datasets/stanfordnlp/imdb")
        self.assertIn("consent", ev[1][2])            # 핵심 문장이 발췌에 포함
        self.assertNotIn("license: other\n---", ev[1][2])  # YAML 머리말 제외

    def test_hf_missing_license_is_stated_explicitly(self) -> None:
        d = json.loads(HF_JSON); d["cardData"].pop("license")
        web = FakeWeb({"/api/datasets/": (200, "application/json", json.dumps(d))})
        with mock.patch.object(ES, "http_get", web):
            ev = ES.hf_dataset("a/b", with_readme=False)
        self.assertIn("미명시", ev[0][2])

    def test_hf_not_found_returns_empty(self) -> None:
        with mock.patch.object(ES, "http_get", FakeWeb({})):
            self.assertEqual(ES.hf_dataset("no/such"), [])

    def test_github_repo_license_and_readme(self) -> None:
        web = FakeWeb({"/repos/numenta/NAB/license": (200, "", GH_LICENSE), "/repos/numenta/NAB/readme": (200, "", GH_README),
                       "/repos/numenta/NAB": (200, "", GH_REPO)})
        with mock.patch.object(ES, "http_get", web):
            ev = ES.github_repo("numenta", "NAB")
        titles = [e[0] for e in ev]
        self.assertTrue(any("메타데이터" in t for t in titles) and any("LICENSE" in t for t in titles))
        self.assertIn("AGPL-3.0", ev[0][2])
        self.assertIn("AFFERO", ev[1][2])

    def test_github_token_is_sent_but_never_reported(self) -> None:
        seen = {}

        def fake(url, headers=None, max_bytes=0):
            seen.update(headers or {})
            return 200, "", GH_REPO if url.endswith("/NAB") else "{}"

        with mock.patch.dict("os.environ", {"GITHUB_TOKEN": "ghs_secret123"}), mock.patch.object(ES, "http_get", fake):
            ev = ES.github_repo("numenta", "NAB")
        self.assertEqual(seen.get("Authorization"), "Bearer ghs_secret123")
        self.assertNotIn("ghs_secret123", json.dumps(ev))

    def test_arxiv_paper_with_license(self) -> None:
        web = FakeWeb({"export.arxiv.org": (200, "", ARXIV_XML), "arxiv.org/abs/": (200, "text/html", ARXIV_ABS)})
        with mock.patch.object(ES, "http_get", web):
            ev = ES.arxiv_paper("1512.03385")
        self.assertIn("nonexclusive-distrib", ev[0][2])
        self.assertIn("Kaiming He", ev[0][2])

    def test_zenodo_and_crossref(self) -> None:
        z = json.dumps({"doi": "10.5281/zenodo.1", "metadata": {"title": "T", "license": {"id": "cc-by-4.0"},
                                                                 "access_right": "open", "creators": [{"name": "A"}],
                                                                 "description": "<p>desc</p>"}})
        c = json.dumps({"message": {"title": ["Paper"], "publisher": "IEEE", "type": "proceedings-article",
                                    "license": [{"URL": "https://example.com/tdm"}], "issued": {"date-parts": [[2016]]}}})
        with mock.patch.object(ES, "http_get", FakeWeb({"zenodo.org/api": (200, "", z), "crossref.org": (200, "", c)})):
            self.assertIn("cc-by-4.0", ES.zenodo_record("1")[0][2])
            self.assertIn("IEEE", ES.crossref_doi("10.1/x")[0][2])

    def test_generic_page_extracts_license_signals(self) -> None:
        doc = ("<html><head><title>CelebA</title></head><body><p>Intro.</p>" + "<p>filler</p>" * 100 +
               "<p>The dataset is available for non-commercial research purposes only; see the license.</p></body></html>")
        with mock.patch.object(ES, "http_get", FakeWeb({"example.org": (200, "text/html", doc)})):
            ev = ES.generic_page("https://example.org/celeba")
        self.assertIn("non-commercial", ev[0][2])


PAPER_HTML = """<html><nav><p>We crawled the menu which is not part of the paper at all, please ignore this.</p></nav>
<section><h2>1 Introduction</h2><p>Language models are improving quickly and need harder tests, as many others have already argued.</p>
<h2>2 Related Work</h2><p>Earlier datasets were crawled from the web, scraped and annotated by crowdworkers on Mechanical Turk [ 3 , 4 ] .</p>
<h2>3 Data Collection</h2><p>We collected <math alttext="15908" class="x"><mn>15908</mn></math> questions from public websites; students
wrote answers 2 2 2 and <math alttext="\\alpha+1"><mi>a</mi></math> were removed.</p>
<h2>4 Ethics</h2><p>All participants gave informed consent, and names were anonymized before the release of the data.</p></section>
<section id="bib" class="ltx_bibliography"><h2>References</h2><p>License to crawl: a study of consent and privacy in personal data, 2020.</p></section></html>"""


class PaperBodyTest(unittest.TestCase):
    def test_passages_come_from_the_relevant_sections(self) -> None:
        out = ES.paper_passages(PAPER_HTML, "X")
        self.assertIn("[수집·생성 방법 | 3 Data Collection] We collected 15908 questions from public websites; students wrote answers and were removed.", out)
        self.assertIn("[개인정보·윤리 | 4 Ethics] All participants gave informed consent", out)
        self.assertNotIn("menu", out)
        self.assertNotIn("License to crawl", out)      # 참고문헌은 이 논문의 내용이 아니다
        self.assertLess(out.index("3 Data Collection"), out.index("4 Ethics"))  # 문서 순서를 유지
        self.assertEqual(ES.paper_passages("<p>" + "Nothing relevant is written here at all. " * 5 + "</p>"), "")

    def test_passage_always_contains_the_words_it_was_chosen_for(self) -> None:
        for n in range(20, 900, 40):
            text = "The corpus " + "word " * (n // 5) + "is released under Apache terms and " + "tail " * 60
            out = ES.paper_passages(f"<h2>Data</h2><p>{text}</p>", "X")
            self.assertIn("released under Apache", out, n)
            self.assertNotIn("… he corpus", out)
            # 앞 주제가 분량을 거의 다 써도 찾은 표현은 남는다
            busy = "<h2>Data</h2><p>" + "We release it under a license with copyright and fair use. " * 9 + f"</p><p>{text}</p>"
            out = ES.paper_passages(busy, "X", 900)
            if "word word" in out:
                self.assertIn("Apache", out, n)

    def test_length_limit_and_unclosed_markup(self) -> None:
        many = "".join(f"<h2>Data {i}</h2><p>We collected and annotated part {i} under a license with consent. {'word ' * 200}</p>" for i in range(50))
        self.assertLessEqual(len(ES.paper_passages(many)), ES.SNIPPET_MAX)
        started = time.monotonic()
        ES.paper_passages("<p><math ><script >" * 20_000)
        self.assertLess(time.monotonic() - started, 10)

    def test_paper_survives_a_rejected_api_and_a_missing_body(self) -> None:
        page = ('<meta name="citation_title" content="A &amp; B" /><meta name="citation_author" content="Kim, A" />'
                '<meta name="citation_date" content="2024/01/02" /><meta name="citation_abstract" content="We test." />'
                '<td class="tablecell comments mathjax">ICLR <a href="x">2024</a></td>' + ARXIV_ABS)
        web = FakeWeb({"export.arxiv.org": (429, "", ""), "arxiv.org/abs/": (200, "text/html", page)})
        with mock.patch.object(ES, "http_get", web):
            ev = ES.arxiv_paper("2401.00001")
        self.assertEqual([e[0] for e in ev], ["arXiv 논문 · A & B"])
        for text in ("Kim, A", "2024-01-02", "nonexclusive-distrib", "ICLR 2024", "초록: We test."):
            self.assertIn(text, ev[0][2])
        self.assertFalse(any("export.arxiv.org" in c for c in web.calls))
        web.routes["arxiv.org/html/"] = (200, "text/html", PAPER_HTML)
        with mock.patch.object(ES, "http_get", web):
            ev = ES.arxiv_paper("2401.00001")
        self.assertEqual([e[1] for e in ev], ["https://arxiv.org/abs/2401.00001", "https://arxiv.org/html/2401.00001"])

    def test_body_of_a_paper_found_by_name_is_marked_as_a_candidate(self) -> None:
        web = FakeWeb({"export.arxiv.org": (200, "", ARXIV_XML.replace("Deep Residual Learning for Image Recognition", "SomeSet: A Dataset")),
                       "arxiv.org/html/1512.03385": (200, "text/html", PAPER_HTML)})
        with mock.patch.object(ES, "http_get", web):
            ev = ES.arxiv_search("SomeSet")
        self.assertEqual(len(ev), 2)
        self.assertTrue(all(ES.CANDIDATE in e[0] for e in ev))


class CitedPaperTest(unittest.TestCase):
    """제목에 데이터셋 이름이 없는 논문은 데이터셋 카드를 통해 찾는다."""

    README = "---\nlicense: mit\n---\nA benchmark dataset.\n@article{x, title={Measuring Massive  Language\n Understanding}}"
    CARD = json.dumps({"id": "cais/mmlu", "cardData": {"license": "mit"}, "tags": ["arxiv:2005.14165", "arxiv:2009.03300", "license:mit"], "downloads": 5})

    def web(self, **more):
        return FakeWeb({"papers/2005.14165": (200, "", json.dumps({"title": "Language Models are Few-Shot Learners"})),
                        "papers/2009.03300": (200, "", json.dumps({"title": "Measuring Massive Language\nUnderstanding"})),
                        "/api/datasets?": (200, "", json.dumps([{"id": "cais/mmlu", "downloads": 5}])),
                        "/api/datasets/cais/mmlu": (200, "", self.CARD), "/raw/main/README.md": (200, "", self.README),
                        "arxiv.org/abs/2009.03300": (200, "", '<meta name="citation_title" content="Measuring Massive Language Understanding" />'),
                        "arxiv.org/html/2009.03300": (200, "", PAPER_HTML), **more})

    def collect(self, web, **fields):
        with mock.patch.object(ES, "http_get", web):
            return ES.collect_primary_evidence("MMLU", {"dataset_repo_url": "", "paper_urls": "", "code_repo_url": "", **fields})

    def test_the_cited_paper_is_used_and_its_origin_is_shown(self) -> None:
        for fields, mark in (({}, ES.CANDIDATE), ({"dataset_repo_url": "https://huggingface.co/datasets/cais/mmlu"}, "데이터셋 카드가 인용한 논문")):
            web = self.web()
            papers = [e for e in self.collect(web, **fields) if "arxiv.org" in e[1]]
            self.assertEqual([e[1] for e in papers], ["https://arxiv.org/abs/2009.03300", "https://arxiv.org/html/2009.03300"])
            self.assertTrue(all(mark in e[0] for e in papers), papers)
            self.assertFalse(any("search_query" in c for c in web.calls))

    def test_a_requested_paper_is_not_replaced(self) -> None:
        web = self.web(**{"arxiv.org/abs/2401.00001": (200, "", '<meta name="citation_title" content="Mine" />')})
        urls = [e[1] for e in self.collect(web, dataset_repo_url="https://huggingface.co/datasets/cais/mmlu", paper_urls="https://arxiv.org/abs/2401.00001")]
        self.assertIn("https://arxiv.org/abs/2401.00001", urls)
        self.assertNotIn("https://arxiv.org/abs/2009.03300", urls)

    def test_derived_datasets_are_not_the_same_paper(self) -> None:
        for title in ("MMLU-Pro: A More Robust Benchmark", "MMLU+: Harder", "CMMLU: Chinese", "Multi-MMLU: More"):
            self.assertFalse(ES._title_mentions("MMLU", title), title)
        for title in ("MMLU: A Benchmark", "Are We Done with MMLU?", "MMLU - a benchmark"):
            self.assertTrue(ES._title_mentions("MMLU", title), title)

    def test_empty_card_is_not_evidence(self) -> None:
        with mock.patch.object(ES, "http_get", self.web(**{"/raw/main/README.md": (200, "", "---\nlicense: mit\n---\n")})):
            self.assertEqual(len(ES.hf_dataset("cais/mmlu")), 1)


class CollectTest(unittest.TestCase):
    def fields(self, **kw):
        return {"dataset_repo_url": "", "paper_urls": "", "code_repo_url": "", **kw}

    def test_url_driven_collection_across_sources(self) -> None:
        web = FakeWeb({"/api/datasets/stanfordnlp/imdb": (200, "", HF_JSON), "/raw/main/README.md": (200, "", HF_README),
                       "export.arxiv.org": (200, "", ARXIV_XML), "arxiv.org/abs/": (200, "text/html", ARXIV_ABS),
                       "wikipedia.org": (200, "", json.dumps({"title": "IMDB", "extract": "A movie review set.",
                                                              "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/IMDB"}}}))})
        f = self.fields(dataset_repo_url="https://huggingface.co/datasets/stanfordnlp/imdb", paper_urls="https://arxiv.org/abs/1512.03385")
        with mock.patch.object(ES, "http_get", web):
            ev = ES.collect_primary_evidence("IMDB", f)
        urls = [e[1] for e in ev]
        self.assertIn("https://huggingface.co/datasets/stanfordnlp/imdb", urls)
        self.assertIn("https://arxiv.org/abs/1512.03385", urls)
        self.assertEqual(len(urls), len(set(urls)))
        # 저장소 근거가 있으면 이름 검색 후보(HF search)는 호출하지 않는다.
        self.assertFalse(any("/api/datasets?" in c for c in web.calls))

    def test_name_only_request_uses_discovery_and_marks_candidates(self) -> None:
        search = json.dumps([{"id": "someone/celeba-mirror"}, {"id": "other/unrelated"}])
        web = FakeWeb({"/api/datasets?": (200, "", search), "/api/datasets/someone/celeba-mirror": (200, "", HF_JSON),
                       "export.arxiv.org": (200, "", ARXIV_XML)})
        with mock.patch.object(ES, "http_get", web):
            ev = ES.collect_primary_evidence("CelebA Mirror", self.fields())
        titles = " | ".join(e[0] for e in ev)
        self.assertIn("공식 여부 미확인", titles)       # 미러를 공식으로 오인하지 않도록 표시
        self.assertNotIn("unrelated", titles)

    def test_one_failing_source_does_not_break_the_rest(self) -> None:
        calls = {"n": 0}

        def fake(url, headers=None, max_bytes=0):
            calls["n"] += 1
            if "huggingface.co" in url:
                raise RuntimeError("network down")
            if "export.arxiv.org" in url:
                return 200, "", ARXIV_XML
            if "arxiv.org/abs" in url:
                return 200, "text/html", ARXIV_ABS
            return 404, "", ""

        f = self.fields(dataset_repo_url="https://huggingface.co/datasets/a/b", paper_urls="https://arxiv.org/abs/1512.03385")
        with mock.patch.object(ES, "http_get", fake):
            ev = ES.collect_primary_evidence("", f)
        self.assertEqual([e[1] for e in ev], ["https://arxiv.org/abs/1512.03385"])

    def test_total_size_is_capped(self) -> None:
        big = json.dumps({"id": "a/b", "cardData": {"license": "x"}, "tags": [], "description": "d " * 3000})
        web = FakeWeb({"/api/datasets/": (200, "", big), "/raw/main/README.md": (200, "", "word " * 90000)})
        f = self.fields(dataset_repo_url="\n".join(f"https://huggingface.co/datasets/o/n{i}" for i in range(8)))
        with mock.patch.object(ES, "http_get", web):
            ev = ES.collect_primary_evidence("", f)
        self.assertLessEqual(sum(len(e[2]) for e in ev), ES.TOTAL_MAX)
        self.assertLessEqual(len(ev), ES.MAX_ITEMS)


class NameSearchTest(unittest.TestCase):
    """주소 없이 이름만 적은 요청. 이름이 우연히 비슷한 다른 자료를 근거로 쓰지 않는지 확인한다."""

    def collect(self, name: str, routes: dict) -> tuple[list, FakeWeb]:
        web = FakeWeb(routes)
        with mock.patch.object(ES, "http_get", web):
            return ES.collect_primary_evidence(name, {}), web

    def test_descriptions_are_separated_from_the_name(self) -> None:
        for full, short in (("P3M-10k - Privacy-Preserving Portrait Matting", "P3M-10k"), ("Spec-Bench: A Benchmark", "Spec-Bench"),
                            ("DnR (Divide and Remaster)", "DnR"), ("MS MARCO (Microsoft Machine Reading)", "MS MARCO")):
            self.assertEqual(ES.name_variants(full)[0], short)
        self.assertIn("Divide and Remaster", ES.name_variants("DnR (Divide and Remaster)"))
        self.assertEqual(ES.name_variants("Q-Bench"), ["Q-Bench"])  # 이름 안의 하이픈은 나누지 않는다
        self.assertEqual(ES.name_variants("AIHUB 다화자 가창 데이터"), ["AIHUB 다화자 가창 데이터"])
        self.assertEqual(ES.name_variants("  "), [])

    def test_repository_owner_name_does_not_count(self) -> None:
        # 실제 사례: ALFRED 검색에 alfredodeza/wine-ratings 가 근거로 쓰였다.
        rows = [{"id": "alfredodeza/wine-ratings", "downloads": 9999}, {"id": "a/ALFRED", "downloads": 5},
                {"id": "b/alfred", "downloads": 50}, {"id": "c/alfred", "downloads": 1}]
        ev, _ = self.collect("ALFRED", {"/api/datasets?": (200, "", json.dumps(rows)), "/api/datasets/": (200, "", HF_JSON)})
        self.assertEqual([e[1] for e in ev], ["https://huggingface.co/datasets/b/alfred", "https://huggingface.co/datasets/a/ALFRED"])
        self.assertTrue(all(ES.CANDIDATE in e[0] for e in ev))

    def test_github_candidate_must_describe_a_dataset(self) -> None:
        def repo(full, stars, description, **kw):
            return {"full_name": full, "stargazers_count": stars, "description": description, **kw}
        rows = {"items": [repo("tool/alfred", 900, "A utility library"), repo("askforalfred/alfred", 500, "A Benchmark for Instructions"),
                          repo("copy/alfred", 999, "A Benchmark", fork=True), repo("db/alfred", 950, "Shard your MySQL database"), repo("x/alfred-tools-collection", 800, "dataset tools")]}
        routes = {"/search/repositories": (200, "", json.dumps(rows)), "/license": (200, "", GH_LICENSE), "/readme": (200, "", GH_README),
                  "api.github.com/repos/askforalfred/alfred": (200, "", GH_REPO)}
        ev, _ = self.collect("ALFRED", routes)
        self.assertEqual(len(ev), 3)
        self.assertTrue(all(ES.CANDIDATE in e[0] and "askforalfred/alfred" in e[0] for e in ev), ev)
        self.assertFalse(ES.has_dataset_source(ev))  # 이름으로 찾은 것은 공식 자료로 치지 않는다

    def test_paper_must_introduce_the_dataset(self) -> None:
        def paper(num, title, summary="We release a new dataset.", date="2024-01-01"):
            return {"paper": {"id": num, "title": title, "summary": summary, "publishedAt": date + "T00:00:00Z", "authors": [{"name": "A"}]}}
        rows = [paper("1", "Handling Distribution Shift in Benchmarks"), paper("2", "SHIFT: A Synthetic Driving Dataset"),
                paper("3", "A Shift Study of Corpora")]
        ev, _ = self.collect("Shift", {"export.arxiv.org": (429, "", ""), "papers/search": (200, "", json.dumps(rows))})
        self.assertEqual([e[1] for e in ev], ["https://arxiv.org/abs/2"])  # arXiv 가 거절해도 대체 검색으로 찾는다
        rows = [paper("4", "Using CLadder for Evaluation", date="2023-01-01"), paper("5", "CLadder: Causal Reasoning", "No keyword."),
                paper("6", "CLADDER: A Benchmark", date="2025-01-01")]
        ev, _ = self.collect("CLadder", {"export.arxiv.org": (429, "", ""), "papers/search": (200, "", json.dumps(rows))})
        self.assertEqual([e[1] for e in ev], ["https://arxiv.org/abs/6"])

    def test_wikipedia_article_must_be_about_a_dataset(self) -> None:
        page = lambda text: (200, "", json.dumps({"title": "T", "extract": text, "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/T"}}}))  # noqa: E731
        self.assertEqual(self.collect("Flickr", {"wikipedia.org": page("An image hosting service.")})[0], [])
        self.assertEqual(len(self.collect("MNIST", {"wikipedia.org": page("A large database of handwritten digits.")})[0]), 1)

    def test_rejected_searches_return_nothing_and_are_logged(self) -> None:
        import contextlib
        import io
        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            ev, web = self.collect("SomeSet", {"": (429, "", "")})
        self.assertEqual(ev, [])
        self.assertIn("HTTP 429: huggingface.co", log.getvalue())
        self.assertLessEqual(len(web.calls), 8)  # 검색 한도를 아낀다


class RealSocketTest(unittest.TestCase):
    """실제 소켓으로 응답하는 서버를 상대로, 끊기거나 느리거나 다른 인코딩인 응답을 확인한다."""

    def setUp(self) -> None:
        for patch in (mock.patch.object(ES, "_check_url", lambda url: None), mock.patch.object(ES, "RETRY_WAIT", 0),
                      mock.patch.dict(os.environ, {"no_proxy": "127.0.0.1,localhost"})):
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, *answers) -> str:
        """answers 는 접속 순서대로 쓰는 응답(bytes) 또는 연결을 받는 함수. 마지막 것은 되풀이한다."""
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        self.requests: list[str] = []

        def handle(conn, answer) -> None:
            with conn:
                try:
                    self.requests.append(conn.recv(65536).decode())
                    answer(conn) if callable(answer) else conn.sendall(answer)
                except OSError:
                    pass

        def loop() -> None:
            for i in range(20):
                try:
                    conn, _ = server.accept()
                except OSError:
                    return
                threading.Thread(target=handle, args=(conn, answers[min(i, len(answers) - 1)]), daemon=True).start()
        threading.Thread(target=loop, daemon=True).start()
        return f"http://127.0.0.1:{server.getsockname()[1]}/"

    @staticmethod
    def http(body: bytes, ctype: str = "text/html", length: int | None = None, extra: str = "") -> bytes:
        return f"HTTP/1.1 200 OK\r\nContent-Type: {ctype}\r\nContent-Length: {length or len(body)}\r\n{extra}\r\n".encode() + body

    def test_a_cut_off_document_is_not_taken_as_the_whole(self) -> None:
        url = self.serve(self.http(b"<html>partial", length=500_000))
        with self.assertRaises(ES.Truncated) as caught:
            ES.http_get(url)
        self.assertIn("끊겼습니다", str(caught.exception))
        self.assertEqual(ES.http_get(url, max_bytes=5)[2], "<html")  # 필요한 만큼만 읽는 것은 끊긴 것이 아니다

    def test_a_short_outage_is_retried_once(self) -> None:
        busy = b"HTTP/1.1 503 Busy\r\nContent-Length: 0\r\n\r\n"
        self.assertEqual(ES.get(self.serve(busy, self.http(b"ok")))[2], "ok")
        self.assertEqual(ES.get(self.serve(self.http(b"cut", length=99), self.http(b"whole")))[2], "whole")
        self.assertEqual(ES.get(self.serve(busy))[0], 503)
        self.assertEqual(len(self.requests), 2)

    def test_a_server_dripping_its_headers_is_given_up(self) -> None:
        def drip(conn) -> None:
            conn.sendall(b"HTTP/1.1 200 OK\r\nX: ")
            while True:
                conn.sendall(b"a")
                time.sleep(0.05)
        began = time.monotonic()
        with mock.patch.object(ES, "MAX_SECONDS", 0.4), self.assertRaises(TimeoutError):
            ES.http_get(self.serve(drip))
        self.assertLess(time.monotonic() - began, 5)

    def test_a_connection_made_after_the_limit_is_given_up(self) -> None:
        def slow(self_) -> None:
            time.sleep(0.3)
            connect(self_)
        connect = ES.http.client.HTTPConnection.connect
        with mock.patch.object(ES, "MAX_SECONDS", 0.1), mock.patch.object(ES.http.client.HTTPConnection, "connect", slow), \
                self.assertRaises(TimeoutError):
            ES.http_get(self.serve(self.http(b"ok")))

    def test_korean_pages_in_other_encodings_and_compressed_pages_are_readable(self) -> None:
        page = "<html><head>{}<title>음성 말뭉치</title></head><p>라이선스: 비상업적 연구 목적으로만 이용. 똠방</p></html>"
        for ctype, meta in (("text/html; charset=euc-kr", ""), ("text/html", '<meta charset="euc-kr">'), ("text/html; charset=nope", "")):
            text = ES.http_get(self.serve(self.http(page.format(meta).encode("cp949"), ctype)))[2]
            self.assertEqual("음성 말뭉치" in text and "똠방" in text, "nope" not in ctype, ctype)
        utf8 = self.http(page.format("").encode(), "text/html; charset=iso-8859-1")  # 서버 설정이 틀린 흔한 경우
        self.assertIn("비상업적", ES.http_get(self.serve(utf8))[2])
        packed = self.http(gzip.compress(page.format("").encode()), extra="Content-Encoding: gzip\r\n")
        self.assertIn("비상업적", ES.http_get(self.serve(packed))[2])

    def test_the_token_is_not_sent_to_another_site(self) -> None:
        target = self.serve(self.http(b"ok"))
        seen = self.requests
        move = f"HTTP/1.1 302 Found\r\nLocation: {target.replace('127.0.0.1', 'localhost')}\r\nContent-Length: 0\r\n\r\n".encode()
        self.assertEqual(ES.http_get(self.serve(move), {"Authorization": "Bearer secret"})[2], "ok")
        self.assertIn("secret", self.requests[0])
        self.assertNotIn("secret", "".join(seen))


class CompletenessTest(unittest.TestCase):
    """검토를 좌우하는 문장과 자료가 빠지지 않는가."""

    def test_the_license_section_at_the_end_of_a_long_card_is_kept(self) -> None:
        noise = "The source data was collected from web pages with consent and citation. " + "word " * 120 + "\n"
        text = "# Name\n" + noise * 30 + "## Licensing Information\n\nReleased under CC BY-NC 4.0 for research only.\n" + noise * 3
        found = ES.keyword_windows(text, start=700)
        self.assertIn("Released under CC BY-NC 4.0 for research only.", found)
        self.assertIn("collected from web pages", found)
        self.assertLessEqual(len(found), 2100)

    def test_the_sentence_with_conditions_wins_over_mere_mentions(self) -> None:
        text = ("See the license page. " + "pad " * 200) * 12 + "This data is licensed under CC BY-ND and commercial use needs permission. " + "pad " * 300
        self.assertIn("CC BY-ND and commercial use needs permission", ES.keyword_windows(text))

    def test_a_long_description_does_not_push_out_the_terms(self) -> None:
        page = (f'<html><head><meta name="description" content="{"d " * 400}"></head><body><p>{"intro " * 200}</p>'
                "<p>Terms of use: non-commercial research only, ENDMARK.</p></body></html>")
        with mock.patch.object(ES, "http_get", FakeWeb({"": (200, "text/html", page)})):
            self.assertIn("ENDMARK", ES.generic_page("https://x.org/")[0][2])

    def test_a_gated_dataset_is_described_from_its_public_page(self) -> None:
        page = "<html><title>a/b</title><p>You need to agree. The license allows research and commercial purposes.</p></html>"
        web = FakeWeb({"/api/datasets/a/b": (200, "", HF_JSON), "README.md": (401, "", ""), "/datasets/a/b": (200, "text/html", page)})
        with mock.patch.object(ES, "http_get", web):
            items = ES.hf_dataset("a/b")
        self.assertIn("이용 신청 필요", items[1][0])
        self.assertIn("commercial purposes", items[1][2])

    def test_a_custom_license_is_named_and_its_text_read(self) -> None:
        card = json.dumps({"cardData": {"license": "other", "license_name": "my-terms", "license_link": "LICENSE.md"}, "tags": []})
        web = FakeWeb({"/api/datasets/a/b": (200, "", card), "raw/main/LICENSE.md": (200, "text/plain", "You may not use this data to train models. " * 3)})
        with mock.patch.object(ES, "http_get", web):
            items = ES.hf_dataset("a/b")
        self.assertIn("license_name=my-terms", items[0][2])
        self.assertEqual(items[1][1], "https://huggingface.co/datasets/a/b/blob/main/LICENSE.md")
        self.assertIn("may not use this data", items[1][2])

    def test_addresses_are_read_as_written(self) -> None:
        for text, want in (
            ("https://a.org/x,https://b.org/y", ["https://a.org/x", "https://b.org/y"]),
            ("(https://en.wikipedia.org/wiki/Shift_(dataset))", ["https://en.wikipedia.org/wiki/Shift_(dataset)"]),
            ("https://ko.wikipedia.org/wiki/한국어 참고", ["https://ko.wikipedia.org/wiki/%ED%95%9C%EA%B5%AD%EC%96%B4"]),
            ("[a](https://a.co/x)에서, https://a.co/y에서", ["https://a.co/x", "https://a.co/y"]),
            ("[https://a.co/x](https://a.co/x)", ["https://a.co/x"]),
            ("https://a.co/에서 받고 https://b.co/d/의 자료", ["https://a.co/", "https://b.co/d/"]),
            ("https://ko.wikipedia.org/wiki/이순신", ["https://ko.wikipedia.org/wiki/%EC%9D%B4%EC%88%9C%EC%8B%A0"]),
            ("https://huggingface.co/datasets/a/b(CC-BY-4.0), https://arxiv.org/abs/2301.00001(v2)",
             ["https://huggingface.co/datasets/a/b", "https://arxiv.org/abs/2301.00001"]),
            ("https://github.com/u/r/raw/main/paper(1).pdf", ["https://github.com/u/r/raw/main/paper(1).pdf"]),
            ("https://huggingface.co/datasets/a/b/resolve/main/paper(v2).pdf", ["https://huggingface.co/datasets/a/b/resolve/main/paper(v2).pdf"]),
            ("https://hf.co/datasets/squad(MIT)", ["https://hf.co/datasets/squad"]), ("https://github.com/a/b/(원본)", ["https://github.com/a/b/"]),
            ("https://github.com/a/b(https://hf.co/datasets/a/b)", ["https://github.com/a/b", "https://hf.co/datasets/a/b"]),
            ("https://doi.org/10.1016/S0140-6736(20)30183-5", ["https://doi.org/10.1016/S0140-6736(20)30183-5"]),
        ):
            self.assertEqual(ES.find_urls(text), want, text)

    def test_a_renamed_repository_counts_as_read(self) -> None:
        found = [("GitHub 저장소 메타데이터 · old/data", "https://github.com/new/data", "license=MIT")]
        self.assertTrue(ES.was_read("https://github.com/old/data", found))
        self.assertFalse(ES.was_read("https://github.com/old/dat", found))
        card = [("Hugging Face 데이터셋 카드(메타데이터) · old/data", "https://huggingface.co/datasets/old/data", "license=mit")]
        self.assertFalse(ES.was_read("https://github.com/old/data", card))  # 이름만 같은 다른 곳의 저장소
        self.assertTrue(ES.was_read("https://huggingface.co/datasets/old/data", card))

    def test_a_page_with_only_a_menu_is_not_a_source(self) -> None:
        menu = "<title>COCO</title><p>info@cocodataset.org Home People Dataset Overview Explore Download External Terms of Use Tasks Detection 2020 Keypoints</p>"
        for doc, read in ((menu, False), ("<title>NQ</title>Loading...", False), (menu + "<p>All images are released under CC BY 4.0</p>", True),
                          ("<title>x</title><p>This page describes how the data was gathered from public sources.</p>", True),
                          ("<title>x</title><p>이 자료는 공개된 글을 모은 것입니다.</p>", True),
                          ("<title>x</title><p>本データセットは研究目的に限り利用できます。</p>", True), ("<title>x</title><p>仅供学术研究使用，禁止用于商业目的。</p>", True)):
            with mock.patch.object(ES, "http_get", FakeWeb({"example.org": (200, "text/html", f"<html>{doc}</html>")})):
                self.assertEqual(bool(ES.generic_page("https://example.org/")), read, doc)
        with mock.patch.object(ES, "http_get", side_effect=AssertionError("다른 데이터셋으로 넘어가는 주소")):
            self.assertEqual(ES.generic_page("https://paperswithcode.com/dataset/coco"), [])

    def test_pages_that_only_point_elsewhere_are_followed_once(self) -> None:
        text = "<html><title>Dogs</title><p>This dataset has been built using images and annotation from another collection.</p></html>"
        web = FakeWeb({"a.org/main.html": (200, "text/html", text),
                       "a.org/frames": (200, "text/html", '<html><title>x</title><frameset><frame src="main.html"></frameset></html>'),
                       "a.org/moved": (200, "text/html", '<meta http-equiv="refresh" content="0; URL=https://a.org/main.html" />'),
                       "a.org/loop": (200, "text/html", '<meta http-equiv="refresh" content="0; url=https://a.org/loop2">'),
                       "a.org/inside": (200, "text/html", '<meta http-equiv="refresh" content="0; url=http://127.0.0.1/admin">')})
        with mock.patch.object(ES, "http_get", web):
            for page in ("frames", "moved"):
                url = f"https://a.org/{page}"
                found = ES.generic_page(url)
                self.assertIn("built using images", found[0][2])
                self.assertTrue(ES.was_read(url, found))
            self.assertEqual(ES.generic_page("https://a.org/loop"), [])
        started = time.monotonic()
        for page in ("<meta " * 5_000, "<frame " * 5_000, '<meta http-equiv="refresh"' * 3_000):
            ES.moved_page("https://a.org/", page)
        self.assertLess(time.monotonic() - started, 5)
        with self.assertRaises(ValueError):  # 안내한 곳이 내부 주소면 열지 않는다
            ES.moved_page("https://a.org/inside", '<meta http-equiv="refresh" content="0; url=http://127.0.0.1/admin">')

    def test_a_dataset_doi_is_looked_up_where_datasets_are_registered(self) -> None:
        record = {"data": {"attributes": {"titles": [{"title": "Walks"}], "publisher": "Some Archive", "types": {"resourceTypeGeneral": "Dataset"},
                                          "rightsList": [{"rights": "CC BY 4.0", "rightsUri": "https://creativecommons.org/licenses/by/4.0/"}],
                                          "creators": [{"name": "Kim"}], "descriptions": [{"description": "<p>Recorded with consent.</p>"}], "publicationYear": 2020}}}
        with mock.patch.object(ES, "http_get", FakeWeb({"api.datacite.org/dois/10.1/data": (200, "application/json", json.dumps(record))})):
            found = ES.crossref_doi("10.1/data")
        self.assertIn("license=CC BY 4.0 https://creativecommons.org/licenses/by/4.0/", found[0][2])
        self.assertIn("Recorded with consent.", found[0][2])
        self.assertTrue(ES.was_read("https://doi.org/10.1/data", found) and ES.has_dataset_source(found))

    def test_addresses_that_do_not_exist_are_told_from_blocked_ones(self) -> None:
        def web(url, _headers=None, max_bytes=0):
            if "nohost.example" in url:
                raise urllib.error.URLError(socket.gaierror(socket.EAI_NONAME, "Name or service not known"))
            if "slow.example" in url:
                raise TimeoutError("slow")
            return {"api/datasets/o/typo": 401, "api.github.com/repos/o/gone": 404, "gone.example": 410, "blocked.example": 403}.get(
                next((k for k in ("api/datasets/o/typo", "api.github.com/repos/o/gone", "gone.example", "blocked.example") if k in url), ""), 200), "text/html", ""
        missing = ["https://huggingface.co/datasets/o/typo", "https://github.com/o/gone", "https://gone.example/x", "https://nohost.example/"]
        present = ["https://blocked.example/a", "https://slow.example/a", "https://empty.example/a"]
        with mock.patch.object(ES, "http_get", web), mock.patch.object(ES.time, "sleep"):
            ES.collect_primary_evidence("", {"dataset_repo_url": "\n".join(missing + present)})
        self.assertEqual({u for u in missing + present if u in ES.missing_urls}, set(missing))

    def test_two_addresses_written_without_a_space(self) -> None:
        self.assertEqual(ES.find_urls("https://a.org/x.pdfhttps://a.org/y.pdf"), ["https://a.org/x.pdf", "https://a.org/y.pdf"])
        self.assertEqual(ES.find_urls("https://web.archive.org/web/2020/https://a.org/x"), ["https://web.archive.org/web/2020/https://a.org/x"])

    def test_empty_parts_of_a_card_do_not_use_up_the_excerpt(self) -> None:
        card = ("# Card\n\n## Table of Contents\n- [License](#license)\n  - [Uses](#uses)\n\n<!-- fill in the license here -->\nA set of questions.\n"
                "### Curation\n\n### Uses\n[More Information Needed]\n" + "Filler text about models. " * 80 +
                "\n### Licensing\nReleased under the MIT License.\n" + "More filler words here. " * 80 +
                "\n### Personal and Sensitive Information\nNames of the writers were kept.\n")
        text = ES.tidy_readme(card)
        for gone in ("(#license)", "fill in", "More Information Needed", "Table of Contents", "Curation"):
            self.assertNotIn(gone, text)
        windows = ES.keyword_windows(text, start=100)
        self.assertIn("MIT License", windows)
        self.assertIn("Names of the writers were kept", windows)
        kept = ES.tidy_readme("# A\n### For non-commercial research use only\n### Uses\n### Terms of Use: research only\n### Files\nSee `<!--` here.\n## License\nMIT\n")
        for part in ("non-commercial", "Terms of Use", "## License\nMIT"):
            self.assertIn(part, kept)
        self.assertNotIn("### Uses", kept)
        for text in ("<!--" * 50_000, "<!--" * 50_000 + "-->", "#" * 200_000, "- [" * 60_000, "# a\n" * 50_000):
            started = time.monotonic()
            ES.keyword_windows(ES.tidy_readme(text))
            self.assertLess(time.monotonic() - started, 5)

    def test_the_same_source_is_recognised_under_other_addresses(self) -> None:
        for url, want in (("https://doi.org/10.5281/zenodo.123", ("zenodo", ("123",))), ("https://hf.co/datasets/a/b", ("hf", ("a/b",))),
                          ("https://doi.org/10.48550/arXiv.2401.00001", ("arxiv", ("2401.00001",))),
                          ("https://huggingface.co/papers/2401.00001", ("arxiv", ("2401.00001",))),
                          ("https://www.doi.org/10.1/x", ("doi", ("10.1/x",)))):
            self.assertEqual(ES.classify_url(url), want)

    def test_the_paper_license_is_read_from_its_own_box(self) -> None:
        page = ('<meta name="citation_title" content="T"/><a href="https://info.arxiv.org/help/license/index.html">x</a>'
                '<div class="abs-license"><a href="http://creativecommons.org/publicdomain/zero/1.0/" title="r">')
        with mock.patch.object(ES, "http_get", FakeWeb({"/abs/": (200, "text/html", page)})):
            self.assertIn("publicdomain/zero", ES.arxiv_paper("2401.00001")[0][2])

    def test_wrapped_and_cloud_internal_addresses_are_blocked(self) -> None:
        for ip in ("168.63.129.16", "100.64.0.1", "::ffff:169.254.169.254", "64:ff9b::7f00:1"):
            info = [(0, 0, 0, "", (ip, 443))]
            with mock.patch.object(ES.socket, "getaddrinfo", return_value=info), self.assertRaises(ValueError, msg=ip):
                ES._check_url("https://x.org/")
        with mock.patch.object(ES.socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("64:ff9b::808:808", 443))]):
            ES._check_url("https://x.org/")


if __name__ == "__main__":
    unittest.main()
