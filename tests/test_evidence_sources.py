"""1차 자료 근거 수집(scripts/evidence_sources.py) 테스트. 네트워크는 쓰지 않는다(http_get 을 대체)."""

from __future__ import annotations

import base64
import json
import time
import sys
import unittest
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


if __name__ == "__main__":
    unittest.main()
