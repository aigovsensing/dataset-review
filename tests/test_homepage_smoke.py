"""홈페이지를 실제 Chrome 으로 열어 주요 화면이 그려지고 대시보드 표가 동작하는지 확인한다.

GitHub API 는 가짜 응답으로 막는다(외부 접속 없음). Chrome 이 없으면 건너뛴다. GitHub 러너에는 기본 설치돼 있다.
"""

from __future__ import annotations

import functools
import http.server
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

DOCS = Path(__file__).resolve().parents[1] / "docs"
CHROME = next((p for p in map(shutil.which, ("google-chrome", "google-chrome-stable", "chromium")) if p), None)

# 페이지보다 먼저 실행된다: API 를 막고, 오류를 모으고, 화면이 준비되면 시나리오 결과를 테스트 서버로 보낸다.
HARNESS = """<script>
localStorage.setItem("lang", "%(lang)s");
const errors = [];
addEventListener("error", (e) => errors.push(e.message));
addEventListener("unhandledrejection", (e) => errors.push(String(e.reason)));
const realFetch = window.fetch;
window.fetch = (u, o) => String(u).includes("api.github.com")
  ? Promise.resolve(new Response("[]", { status: 200 })) : realFetch(u, o);
const $$ = (s) => [...document.querySelectorAll(s)];
const wait = () => new Promise((r) => setTimeout(r, 150));
const names = () => $$("#dash-tbody .ds-link").map((e) => e.textContent);
const pick = (s, v, ev) => { const e = document.querySelector(s); e.value = v; e.dispatchEvent(new Event(ev)); };
addEventListener("load", async () => {
  let out;
  try {
    for (let i = 0; i < 40 && !document.querySelector(%(ready)s); i++) await wait();
    out = await (async () => { %(scenario)s })();
  } catch (e) { errors.push(String(e)); }
  realFetch("/__result", { method: "POST", body: JSON.stringify({ out, errors }) });
});
</script>"""


def row(issue: int, dataset: str, verdict: str, litigation: str = "해당 없음", **extra) -> dict:
    return {"issue": issue, "dataset": dataset, "verdict": verdict, "litigation": litigation, "status": "reviewed", "state": "open",
            "model": "m", "review_confidence": "", "url": f"https://github.com/o/r/issues/{issue}", "author": "a", "comments": 1,
            "created_at": f"2026-01-{issue:02d}T00:00:00Z", "updated_at": f"2026-01-{issue:02d}T00:00:00Z", **extra}


ROWS = [
    row(9, "Beta", "추가 검토 필요", "확인 불가"),
    row(8, "alpha", "사용 비권고", "있음", litigation_case="A v. B", litigation_strength="강"),
    row(7, "beta", "사용 가능", license_check="CC BY ([출처 1](https://vertexaisearch.cloud.google.com/grounding-api-redirect/x))"),
    row(6, "=cmd|x", "사용 가능"), row(5, "delta", "사용 가능"), row(4, "eps", "사용 가능"), row(3, "zeta", "사용 가능"),
]


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *_args) -> None:
        pass

    def do_POST(self) -> None:  # noqa: N802 - http.server 규약
        self.server.result = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.send_response(204)
        self.end_headers()
        self.server.done.set()


@unittest.skipUnless(CHROME, "Chrome 필요")
class HomepageSmokeTest(unittest.TestCase):
    def open(self, fragment: str, scenario: str, *, lang: str = "ko", ready: str = "#dash-tbody tr", rows=ROWS, age_days: float = 0, licenses=(), sources=()) -> dict:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            site = Path(tmp) / "site"
            shutil.copytree(DOCS, site)
            if rows is not None:
                exported = (datetime.now(timezone.utc) - timedelta(days=age_days)).isoformat()
                (site / "data" / "reviews.json").write_text(json.dumps({"exported_at": exported, "rows": rows}), encoding="utf-8")
                for name, records in (("licenses", licenses), ("sources", sources)):
                    checks = site / "data" / f"{name}.json"
                    checks.unlink(missing_ok=True)  # 실제 기록이 시험용 이슈 번호와 섞이지 않게 한다. None 은 파일이 없는 경우
                    if records is not None:
                        checks.write_text(json.dumps({"rows": list(records)}), encoding="utf-8")
            page = (site / "index.html").read_text(encoding="utf-8")
            (site / "plain.html").write_text(page, encoding="utf-8")  # 좁은 화면 확인용(시험 코드가 없는 원본)
            harness = HARNESS % {"lang": lang, "scenario": scenario, "ready": json.dumps(ready)}
            (site / "index.html").write_text(page.replace("<head>", "<head>" + harness, 1), encoding="utf-8")
            server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Handler, directory=str(site)))
            server.done, server.result = threading.Event(), None
            threading.Thread(target=server.serve_forever, daemon=True).start()
            chrome = subprocess.Popen(
                [CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--disable-dev-shm-usage", "--no-first-run", "--no-proxy-server",
                 "--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                 f"--user-data-dir={tmp}/profile", f"http://127.0.0.1:{server.server_port}/{fragment}"],
                # 화면 없는 서버에서 Chrome 이 D-Bus 응답을 25초 기다리는 것을 막는다.
                env={**os.environ, "DBUS_SESSION_BUS_ADDRESS": "disabled:", "DBUS_SYSTEM_BUS_ADDRESS": "disabled:"},
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                self.assertTrue(server.done.wait(30), "30초 안에 화면이 준비되지 않았습니다")
                result = server.result
            finally:
                chrome.terminate()
                chrome.wait(10)
                server.shutdown()
                server.server_close()
        self.assertEqual(result["errors"], [])
        return result["out"]

    def test_every_menu_opens_with_repository_data(self) -> None:
        scenario = """const seen = {};
          for (const h of ["request", "results", "how", "dashboard/stats", "dashboard/litigation", "dashboard/charts", "dashboard/trend",
                           "dashboard/table", "dashboard/confidence", "paper-request", "paper-results", "paper-dashboard", "paper-how"]) {
            location.hash = h; await wait(); await wait();
            const p = document.querySelector(".tab-panel.active");
            const sub = h.split("/")[1];
            seen[h] = p.id === "tab-" + h.split("/")[0] && p.innerText.trim().length > 40 &&
              (!sub || !document.querySelector(`[data-section-panel="${sub}"]`).hidden);
          }
          return seen;"""
        seen = self.open("#dashboard", scenario, rows=None)
        self.assertEqual([h for h, ok in seen.items() if not ok], [])
        self.assertEqual(len(seen), 13)

    def test_sources_that_need_checking_are_marked(self) -> None:
        paper = "https://arxiv.org/abs/2406.04318"
        rows = [row(9, "VideoPhy", "사용 가능", license_basis=f"([출처]({paper})) ([저장소](https://github.com/a/b))"), row(8, "Fine", "사용 가능")]
        sources = [{"issue": 9, "problems": [{"url": paper, "kind": "논문 확인 필요", "title": "MRI <b>k-Space</b>"}]}]
        scenario = """
          const badge = $$("#dash-tbody .lit-caution").map((e) => e.innerText);
          document.querySelector("tr.ds-row").click(); await wait();
          const detail = document.querySelector(".source-check").innerText, marks = $$(".src-bad").map((e) => e.innerText);
          pick("#dash-evidence", "링크 확인 필요", "change"); await wait();
          const r = { badge, detail, marks, filtered: names(), hash: decodeURIComponent(location.hash), injected: $$(".source-check b").length };
          location.hash = "dashboard/stats"; await wait(); await wait();
          r.tile = $$(".st-risk").map((e) => e.innerText.replace(/\\s+/g, " ")).find((t) => t.includes("🔗")) || "";
          return r;"""
        out = self.open("#dashboard/table", scenario, rows=rows, sources=sources)
        self.assertIn("⚠️ 출처 확인 필요", out["badge"])
        self.assertIn("실제 제목: MRI <b>k-Space</b>", out["detail"])
        self.assertEqual((out["marks"], out["filtered"], out["injected"]), (["⚠️ 논문 확인 필요"], ["VideoPhy"], 0))
        self.assertIn("evidence=링크+확인+필요", out["hash"])
        self.assertIn("1건 출처 확인 필요", out["tile"])
        en = self.open("#dashboard/table", scenario, rows=rows, sources=sources, lang="en")
        self.assertIn("⚠️ Sources need checking", en["badge"])
        self.assertIn("Actual title:", en["detail"])
        self.assertEqual(en["marks"], ["⚠️ Check this paper"])
        self.assertIn("Sources need checking", en["tile"])

    def test_requester_and_number_search_open_and_print_one_review(self) -> None:
        rows = [row(31, "Alpha", "사용 가능", author="kim", url="https://github.com/o/r/issues/31"), row(3, "Beta kim", "사용 비권고", author="lee"),
                row(1, "<img src=x onerror=alert(1)>", "추가 검토 필요", author="kimchi")]
        scenario = """
          const r = {}, find = async (q) => { const e = document.querySelector("#dash-search"); e.value = q; e.dispatchEvent(new Event("input")); await wait(); return names(); };
          const opened = () => $$("#dash-tbody .detail-row:not([hidden])").length;
          r.link = [names(), opened()];
          r.gap = Math.round(document.querySelector("#dash-tbody .ds-row").getBoundingClientRect().top - document.querySelector(".dash-subnav").getBoundingClientRect().bottom); r.y = scrollY;
          r.found = [await find("@kim"), await find("#3"), await find("LEE"), await find("alp"), await find("")]; r.closed = opened();
          let printed = 0; window.print = () => { printed++; };
          const sheet = async () => { await wait(); await wait(); const e = document.querySelector("#print-sheet");
            return { text: e.innerText || e.textContent, on: document.body.className.includes("print-report"), parts: e.querySelectorAll("section").length, rows: e.querySelectorAll(".print-summary tbody tr").length, img: e.querySelectorAll("img").length }; };
          document.querySelector("#dash-print").click(); r.all = await sheet();
          window.dispatchEvent(new Event("beforeprint")); r.light = document.documentElement.getAttribute("data-theme");
          window.dispatchEvent(new Event("afterprint")); r.after = [document.documentElement.getAttribute("data-theme"), document.body.className];
          document.querySelector('[data-review-print="31"]').click(); r.one = await sheet(); r.printed = printed;
          return r;"""
        out = self.open("#dashboard/table?q=%2331", scenario, rows=rows)
        self.assertEqual(out["link"], [["Alpha"], 1])
        self.assertTrue(0 <= out["gap"] < 40 or out["y"] == 0, (out["gap"], out["y"]))  # 위에 붙은 메뉴에 가려지지 않는다
        self.assertEqual(out["found"][:4], [["Alpha", rows[2]["dataset"]], ["Beta kim"], ["Beta kim"], ["Alpha"]])
        self.assertEqual((len(out["found"][4]), out["closed"]), (3, 0))
        self.assertEqual((out["all"]["parts"], out["all"]["rows"], out["all"]["img"], out["all"]["on"]), (3, 3, 0, True))
        self.assertEqual((out["one"]["parts"], out["one"]["rows"], out["printed"]), (1, 0, 2))
        self.assertIn("https://github.com/o/r/issues/31", out["one"]["text"])
        self.assertEqual((out["light"], out["after"][0] != "", out["after"][1]), ("light", True, ""))
        en = self.open("#dashboard/table?q=%2331", scenario, rows=rows, lang="en")
        self.assertNotRegex(en["all"]["text"], "[가-힣]")

    def test_quick_find_answers_on_the_first_screen(self) -> None:
        rows = [row(9, "GSM8K", "사용 가능", hf_repo="openai/gsm8k"), row(8, "GSM8K-Platinum", "추가 검토 필요"), {**row(7, "Waiting", ""), "status": "pending"}]
        scenario = """
          const box = document.querySelector("#quick-input"), r = {};
          const type = async (v) => { box.value = v; box.dispatchEvent(new Event("input")); await new Promise((d) => setTimeout(d, 220)); await wait(); await wait();
            const e = document.querySelector("#quick-result"); return [$$("#quick-result .suggest-name").map((x) => x.textContent), e.innerText, e.querySelectorAll("img").length]; };
          r.url = await type("https://huggingface.co/datasets/openai/gsm8k"); r.name = await type("gsm"); r.wait = await type("waiting");
          r.none = await type("<img src=x onerror=alert(1)>"); r.empty = await type("g");
          await type("gsm8k"); box.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" })); await wait(); await wait();
          r.opened = [names(), $$("#dash-tbody .detail-row:not([hidden])").length];
          return r;"""
        out = self.open("#dashboard", scenario, rows=rows)
        self.assertEqual((out["url"][0], out["name"][0]), (["GSM8K", "GSM8K-Platinum"],) * 2)
        self.assertIn("아직 결과가 없습니다. #7", out["wait"][1])
        self.assertEqual((out["none"][0], out["none"][2]), ([], 0))
        self.assertIn("검토한 적이 없습니다", out["none"][1])
        self.assertEqual((out["empty"][1], out["opened"]), ("", [["GSM8K"], 1]))
        self.assertNotRegex(" ".join(x[1] for x in self.open("#dashboard", scenario, rows=rows, lang="en").values() if isinstance(x[1], str)), "[가-힣]")

    def test_quick_find_never_opens_a_different_dataset(self) -> None:
        rows = [row(9, "GSM8K", "사용 가능"), row(8, "MNIST", "사용 가능")]
        out = self.open("#dashboard/stats", """
          const box = document.querySelector("#quick-input"), r = {};
          const enter = async (v) => { box.value = v; box.dispatchEvent(new Event("input"));
            box.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter" })); await wait(); await wait(); return location.hash; };
          r.similar = await enter("GSM8K-Hard"); r.text = document.querySelector("#quick-result").innerText;
          r.stale = await enter("CelebA"); r.exact = decodeURIComponent(await enter("mnist"));
          return r;""", rows=rows)
        self.assertEqual((out["similar"], out["stale"]), ("#dashboard/stats",) * 2)
        self.assertIn("이름이 같은 검토는 없습니다", out["text"])
        self.assertTrue(out["exact"].endswith("q=#8"), out["exact"])

    def test_lawsuit_is_explained_in_the_detail_and_linked_to_its_case(self) -> None:
        rows = [row(3, "Suit", "추가 검토 필요", "있음", litigation_kind="소송", litigation_case="A <img src=x> v. B", litigation_status="진행 중"),
                row(2, "Near", "사용 가능", "있음", litigation_kind="관련 소송", litigation_case="C v. D"), row(1, "Calm", "사용 가능")]
        scenario = """
          const r = {}; r.cells = $$("#dash-tbody tr.ds-row").map((tr) => tr.innerText.replace(/\\s+/g, " "));
          $$("#dash-tbody tr.ds-row").forEach((tr) => tr.click()); await wait();
          r.notes = $$("tr.detail-row").map((d) => { const n = d.querySelector(".lit-note"); return n ? n.innerText : ""; });
          r.img = $$(".lit-note img").length;
          document.querySelectorAll(".lit-note a")[1].click(); await wait(); await wait();
          r.hash = decodeURIComponent(location.hash); r.search = document.querySelector("#lit-search").value;
          r.list = document.querySelector('[data-section-panel="litigation"]').innerText;
          return r;"""
        out = self.open("#dashboard/table", scenario, rows=rows)
        self.assertIn("A <img src=x> v. B", out["notes"][0])
        self.assertIn("진행 중", out["notes"][0])
        self.assertIn("C v. D", out["notes"][1])
        self.assertEqual((out["notes"][2], out["img"]), ("", 0))
        self.assertEqual((out["hash"], out["search"]), ("#dashboard/litigation?q=Near", "Near"))
        self.assertNotIn("진행 중", out["list"].split("Near")[-1])
        en = self.open("#dashboard/table", scenario.replace("진행 중", ""), rows=[{**r, "litigation_status": "pending"} for r in rows], lang="en")
        self.assertNotRegex(" ".join(en["cells"] + en["notes"]), "[가-힣]")

    def test_personal_information_can_be_filtered_and_counted(self) -> None:
        rows = [row(5, "faces", "사용 가능", privacy_check="얼굴 이미지 포함"), row(4, "none", "사용 가능", privacy_check="미포함"),
                row(3, "unknown", "사용 가능", privacy_check="확인 불가"), row(2, "likely", "사용 가능", privacy_check="포함 가능성 높음"),
                {**row(1, "waiting", "", privacy_check="포함"), "status": "pending"}]
        scenario = """
          const r = {}, tile = document.querySelector('.st-risk-num a[href*="privacy="]'); r.count = tile.innerText;
          tile.click(); await wait(); await wait();
          r.names = names(); r.select = document.querySelector("#dash-privacy").value; r.options = document.querySelector("#dash-privacy").innerText;
          pick("#dash-privacy", "미포함", "change"); r.none = names(); r.hash = decodeURIComponent(location.hash);
          document.querySelector("#dash-reset").click(); r.focus = document.activeElement.id; r.all = names().length;
          return r;"""
        out = self.open("#dashboard/stats", scenario, rows=rows)
        self.assertEqual((out["names"], out["select"], out["none"]), (["faces", "likely"], "포함", ["none"]))
        self.assertTrue(out["count"].startswith("2"), out["count"])
        self.assertEqual((out["hash"], out["focus"], out["all"]), ("#dashboard/table?privacy=미포함", "dash-search", 5))
        self.assertNotRegex(self.open("#dashboard/stats", scenario, rows=rows, lang="en")["options"], "[가-힣]")

    def test_shared_link_keeps_the_page_and_a_list_of_numbers(self) -> None:
        rows = [row(n, f"d{n}", "사용 가능") for n in range(12, 0, -1)]
        out = self.open("#dashboard/table?page=2&size=5", """
          const r = { shared: names(), size: document.querySelector("#dash-page-size").value, hash: location.hash };
          const box = document.querySelector("#dash-search"); box.value = "#3, #11 7"; box.dispatchEvent(new Event("input")); await wait(); await wait();
          r.numbers = names(); r.after = location.hash;
          location.hash = "dashboard/table?page=99&size=7"; await wait(); await wait(); r.beyond = names().length;
          return r;""", rows=rows)
        self.assertEqual((out["shared"], out["size"], out["hash"]), (["d7", "d6", "d5", "d4", "d3"], "5", "#dashboard/table?page=2&size=5"))
        self.assertEqual(out["numbers"], ["d11", "d7", "d3"])
        self.assertNotIn("page=", out["after"])
        self.assertGreater(out["beyond"], 0)

    def test_the_table_finds_names_written_differently(self) -> None:
        rows = [row(9, "LAION-5B", "사용 비권고"), row(8, "GSM8K", "사용 가능", hf_repo="openai/gsm8k"), row(7, "Tiny ImageNet", "사용 가능")]
        out = self.open("#dashboard/table", """
          const find = async (v) => { pick("#dash-search", v, "input"); await wait(); await wait(); return names(); };
          return [await find("LAION 5B"), await find("tiny-imagenet"), await find("https://huggingface.co/datasets/openai/gsm8k"), await find("a/b")];""", rows=rows)
        self.assertEqual(out, [["LAION-5B"], ["Tiny ImageNet"], ["GSM8K"], []])

    def test_paging_and_section_links_show_the_top_of_the_list(self) -> None:
        rows = [row(n, f"set{n}", "사용 가능", "있음", litigation_case="A v. B") for n in range(1, 29)]
        out = self.open("#dashboard/litigation", """
          const top = (s) => document.querySelector(s).getBoundingClientRect().top, r = {};
          await wait(); r.first = top(".dash-panels") < innerHeight * 0.6;
          document.querySelector('.dash-navbtn[data-section="table"]').click(); await wait(); await new Promise((d) => setTimeout(d, 700));
          pick("#dash-page-size", "15", "change"); document.querySelector("#dash-next").scrollIntoView(); window.scrollBy(0, 500); await wait();
          const before = top("#dash-tbody"); document.querySelector("#dash-next").click(); await wait();
          r.paged = [before < 0, top("#dash-tbody") >= 0, names()[0]];
          return r;""", rows=rows)
        self.assertEqual(out, {"first": True, "paged": [True, True, "set16"]})

    def test_loading_failures_are_not_reported_as_no_results(self) -> None:
        for lang, (failed, unchecked) in {"ko": ("불러오지 못했습니다", "확인하지 못했습니다"), "en": ("Could not load", "Could not check")}.items():
            out = self.open("#request", """
              let down = true; const urls = []; window.open = (u) => urls.push(u);
              window.fetch = (u, o) => down && /api\\.github|reviews\\.json|papers\\.json/.test(u) ? Promise.reject(new Error("x")) : realFetch(u, o);
              const r = {}; pick("#dataset-name", "alpha", "input"); await wait();
              document.querySelector("#review-form").requestSubmit(); await wait(); await wait(); await wait();
              r.notice = document.querySelector("#request-notice").innerText; r.opened = urls.length;
              location.hash = "paper-dashboard"; await wait(); await wait(); r.paper = document.querySelector("#paper-dash-body").innerText;
              location.hash = "dashboard"; await wait(); await wait(); r.dash = document.querySelector("#dash-body").innerText;
              down = false; document.querySelector("#dash-body button").click(); await wait(); await wait(); r.again = $$("#dash-tbody .ds-link").length;
              return r;""", ready="#dataset-name", lang=lang)
            for text, want in ((out["notice"], unchecked), (out["paper"], failed), (out["dash"], failed)):
                self.assertIn(want, text)
            self.assertEqual((out["opened"], out["again"]), (1, 5))

    def test_typed_text_and_the_open_page_survive_a_language_switch(self) -> None:
        out = self.open("#dashboard/table", """
          if (!sessionStorage.getItem("step")) {
            sessionStorage.setItem("step", "1");
            pick("#extra-notes", "설명", "input"); pick("#quick-input", "beta", "input");
            document.querySelector("#dash-next").click(); await wait(); document.querySelector("#dash-tbody .ds-row").click();
            document.querySelector('[data-set-lang="en"]').click(); await new Promise(() => {});
          }
          await wait(); await wait();
          return { page: document.querySelector("#dash-page-info, #dash-info").textContent, open: $$("#dash-tbody .detail-row:not([hidden])").length,
                   notes: document.querySelector("#extra-notes").value, quick: $$("#quick-result .suggest-name").length };""")
        self.assertTrue(out["page"].startswith("2 / 2"), out["page"])
        self.assertEqual((out["open"], out["notes"], out["quick"] > 0), (1, "설명", True))

    def test_citations_leave_no_marks_in_the_table(self) -> None:
        a, b = "[1](https://e.org/a)", "[출처 2](https://e.org/b)"
        cells = [f"수집 {a}, {b}", f"적용 {a}, {b}, 단 일부 {b}.", f"명시됨 ({a}, {b}).", f"높음. ({b}, [출처 6], [출처 9])", f"(예시 {a})", "범위 [0, 1] 값"]
        rows = [row(i + 1, f"d{i}", "사용 가능", license_check=c) for i, c in enumerate(cells)]
        out = self.open("#dashboard/table?sort=dataset", 'document.querySelector("#dash-page-size").value = "10"; document.querySelector("#dash-page-size").dispatchEvent(new Event("change")); '
                        'return $$("#dash-tbody .ds-row").map((e) => e.children[2].querySelector(".cell-text").textContent);', rows=rows)
        self.assertEqual(out, ["수집", "적용, 단 일부.", "명시됨.", "높음.", "(예시)", "범위 [0, 1] 값"])

    def test_a_verdict_changed_by_a_re_review_is_shown(self) -> None:
        rows = [row(9, "Changed", "추가 검토 필요", previous_verdict="사용 가능"), row(8, "Same", "사용 가능"),
                row(7, "Twice", "사용 비권고"), row(6, "twice", "사용 가능")]
        scenario = """
          const badge = $$("#dash-tbody .verdict-change")[0].innerText;
          document.querySelector("tr.ds-row").click(); await wait();
          const detail = document.querySelector(".di-change").innerText;
          location.hash = "dashboard/stats"; await wait(); await wait();
          const tile = $$(".st-risk").find((e) => e.querySelector('a[href*="changed="]')), text = tile.innerText;
          tile.querySelector("a").click(); await wait(); await wait();
          return { badge, detail, text, listed: names(), hash: location.hash, chip: $$(".chip.active").map((e) => e.innerText) };"""
        out = self.open("#dashboard/table", scenario, rows=rows)
        self.assertIn("재검토 전 판정: 사용 가능", out["badge"])
        self.assertIn("이전 검토는 이슈의 댓글에", out["detail"])
        self.assertEqual((out["listed"], out["chip"]), (["Changed", "Twice", "twice"], ["전체", "🔁 판정이 바뀜"]))
        self.assertIn("changed=1", out["hash"])
        en = self.open("#dashboard/table", scenario, rows=rows, lang="en")
        self.assertNotRegex(en["badge"] + en["detail"] + en["text"] + " ".join(en["chip"]), "[가-힣]")

    def test_items_stricter_than_the_verdict_are_marked(self) -> None:
        rows = [row(9, "Gap", "사용 가능", verdict_gap="개인정보: 추가 검토 필요"), row(8, "Fine", "사용 가능"),
                row(7, "Strict", "추가 검토 필요", verdict_gap="라이선스: 사용 비권고")]
        scenario = """
          const badge = $$("#dash-tbody .lit-caution").map((e) => e.innerText);
          document.querySelector("tr.ds-row").click(); await wait();
          const detail = document.querySelector(".source-check").innerText.replace(/\\s+/g, " ");
          location.hash = "dashboard/stats"; await wait(); await wait();
          const warn = $$(".read-warn li").find((e) => e.querySelector('a[href*="gap="]')), text = warn.innerText;
          warn.querySelector("a").click(); await wait(); await wait();
          return { badge, detail, text, listed: names(), hash: decodeURIComponent(location.hash), chip: $$(".chip.active").map((e) => e.innerText) };"""
        out = self.open("#dashboard/table", scenario, rows=rows)
        self.assertEqual((out["badge"], out["listed"], out["chip"]), (["🔎 항목 판단이 더 엄격"] * 2, ["Gap"], ["✅ 사용 가능", "🔎 항목 판단이 더 엄격"]))
        self.assertIn("개인정보 · 추가 검토 필요", out["detail"])
        self.assertIn("1건은 일부 항목이", out["text"])
        self.assertIn("verdict=사용+가능&gap=1", out["hash"])
        old = self.open("#dashboard/table?verdict=%ED%95%AD%EB%AA%A9%EC%9D%B4+%EB%8D%94+%EC%97%84%EA%B2%A9", "return names();", rows=rows)
        self.assertEqual(old, ["Gap", "Strict"])  # 예전에 공유한 링크도 그대로 열린다
        en = self.open("#dashboard/table", scenario, rows=rows, lang="en")
        self.assertIn("Needs further review", en["detail"])
        self.assertNotRegex(" ".join(en["badge"] + en["chip"]) + en["detail"] + en["text"], "[가-힣]")

    def test_reviews_to_check_before_use_are_listed_most_urgent_first(self) -> None:
        rows = [row(9, "strict-item", "추가 검토 필요", verdict_gap="라이선스: 사용 비권고"), row(8, "fine", "사용 가능", "확인 불가", evidence="공개 자료"),
                row(7, "memory", "사용 가능", evidence="없음"), row(6, "memory-gap", "사용 가능", evidence="없음", verdict_gap="개인정보: 추가 검토 필요"),
                row(5, "bad-link", "사용 가능"), row(4, "nc", "사용 가능")]
        checks = [{"issue": 4, "repo": "o/nc", "result": "더 엄격", "license": "cc-by-nc-4.0"}]
        sources = [{"issue": 5, "problems": [{"url": "https://e.org/x", "kind": "열리지 않음", "title": ""}]}]
        scenario = """
          const warn = document.querySelector(".read-warn"), lit = warn.nextElementSibling.innerText, r = { lit, text: warn.innerText.replace(/\\s+/g, " ") };
          warn.querySelector("a").click(); await wait(); await wait();
          r.usable = names(); r.hash = decodeURIComponent(location.hash); r.chips = $$(".chip.active").map((e) => e.innerText);
          document.querySelector('.chip[data-verdict=""]').click(); r.all = names(); r.count = document.querySelector("#dash-count").innerText;
          let blob; URL.createObjectURL = (b) => { blob = b; return "blob:x"; }; HTMLAnchorElement.prototype.click = () => {};
          document.querySelector("#dash-csv").click(); const lines = (await blob.text()).trim().split("\\r\\n").map((l) => l.split(",")); r.csv = lines.map((l) => l[lines[0].indexOf("check_reasons")]);
          document.querySelector("#dash-check").click(); r.off = names().length; r.offHash = location.hash;
          return r;"""
        out = self.open("#dashboard/stats", scenario, rows=rows, licenses=checks, sources=sources)
        self.assertIn("5건 중 4건은 사용 전에 확인이 필요합니다", out["text"])
        self.assertIn("1건은 관련 소송이 있는지 조사하지 못했습니다", out["lit"])
        self.assertEqual(out["usable"], ["nc", "bad-link", "memory-gap", "memory"])
        self.assertEqual(out["chips"], ["✅ 사용 가능", "🚩 사용 전 확인 필요"])
        self.assertIn("verdict=사용+가능&check=1", out["hash"])
        self.assertEqual(out["all"], out["usable"] + ["strict-item"])
        self.assertIn("5건 검색됨 / 전체 6건", out["count"])
        self.assertEqual(out["csv"], ["check_reasons", "저장소 라이선스가 더 엄격", "출처 링크 문제", "근거 조회 없음 | 항목 판단이 더 엄격", "근거 조회 없음", "항목 판단이 더 엄격"])
        self.assertEqual((out["off"], out["offHash"]), (5, "#dashboard/table"))
        en = self.open("#dashboard/stats", scenario, rows=rows, licenses=checks, sources=sources, lang="en")
        self.assertIn("4 of the 5", en["text"])
        self.assertNotRegex(en["lit"], "[가-힣]")
        self.assertNotRegex(en["text"] + " ".join(en["chips"]), "[가-힣]")

    def test_doubtful_content_is_explained_and_can_be_listed(self) -> None:
        rows = [row(9, "nlg", "사용 가능", concerns="원본 이용 조건 확인 필요: WebNLG(비상업 조건 포함), UMLS(별도 이용 계약 필요) | 같은 데이터셋의 다른 검토와 판정이 다름: #8(추가 검토 필요)"),
                row(8, "nlg", "추가 검토 필요", concerns="<img src=x onerror=alert(1)>: <b>x</b>(<i>y</i>)"), row(7, "ok", "사용 가능", evidence="공개 자료")]
        scenario = """
          const r = { badge: $$("#dash-tbody .lit-caution").map((e) => e.innerText) };
          document.querySelectorAll("tr.ds-row").forEach((e) => e.click()); await wait();
          const notes = $$(".source-check"); r.text = notes[0].innerText.replace(/\\s+/g, " "); r.link = notes[0].querySelector("a").href;
          r.injected = document.querySelectorAll(".source-check img, .source-check b, .source-check i").length;
          location.hash = "dashboard/stats"; await wait(); await wait();
          $$(".read-warn li a").find((a) => a.href.includes("check=%")).click(); await wait(); await wait();
          r.listed = names(); r.hash = decodeURIComponent(location.hash); r.chips = $$(".chip.active").map((e) => e.innerText); return r;"""
        out = self.open("#dashboard/table", scenario, rows=rows)
        self.assertEqual((out["badge"], out["injected"], out["listed"]), (["🔎 내용 점검 필요"] * 2, 0, ["nlg"]))
        self.assertIn("원본 이용 조건 확인 필요: WebNLG · 비상업 조건 포함, UMLS · 별도 이용 계약 필요", out["text"])
        self.assertTrue(out["link"].endswith("/issues/8"))
        self.assertIn("check=내용+점검+필요", out["hash"])
        self.assertEqual(out["chips"], ["✅ 사용 가능", "🚩 사용 전 확인 필요"])
        en = self.open("#dashboard/table", scenario, rows=rows, lang="en")
        self.assertNotRegex(en["text"] + " ".join(en["badge"] + en["chips"]), "[가-힣]")

    def test_table_sorts_filters_and_shares_its_state(self) -> None:
        out = self.open("#dashboard/table", """
          const r = { first: names(), changed: $$("#dash-tbody .verdict-change").length };
          document.querySelector('[data-sort="dataset"]').click(); r.sorted = names(); r.sortHash = location.hash;
          document.querySelector('[data-sort="dataset"]').click(); r.reversed = names();
          pick("#dash-litigation", "있음", "change"); r.lawsuit = names();
          pick("#dash-search", "없는이름", "input");
          r.pager = getComputedStyle(document.querySelector("#dash-pager")).display; r.csvOff = document.querySelector("#dash-csv").disabled;
          document.querySelector("#dash-reset").click();
          r.reset = names(); r.resetHash = location.hash; r.search = document.querySelector("#dash-search").value;
          const rowEl = document.querySelector("tr.ds-row .ds-link");
          rowEl.click();
          r.opened = rowEl.getAttribute("aria-expanded") === "true" && !document.querySelector(".detail-row").hidden;
          return r;""")
        self.assertEqual(out["first"], ["Beta", "alpha", "beta", "=cmd|x", "delta"])  # 최신순, 한 쪽에 5개
        self.assertEqual(out["changed"], 2)
        self.assertEqual(out["sorted"], ["=cmd|x", "alpha", "Beta", "beta", "delta"])
        self.assertEqual(out["sortHash"], "#dashboard/table?sort=dataset")
        self.assertEqual(out["reversed"], ["zeta", "eps", "delta", "Beta", "beta"])
        self.assertEqual(out["lawsuit"], ["alpha"])
        self.assertEqual((out["pager"], out["csvOff"]), ("none", True))
        self.assertEqual((out["reset"], out["resetHash"], out["search"]), (out["first"], "#dashboard/table", ""))
        self.assertTrue(out["opened"])

    def test_shared_link_restores_the_view(self) -> None:
        link = "#dashboard/table?q=eta&verdict=%EC%82%AC%EC%9A%A9+%EA%B0%80%EB%8A%A5&sort=-dataset"
        out = self.open(link, """
          const r = { names: names(), search: document.querySelector("#dash-search").value, chip: document.querySelector(".chip.active").dataset.verdict };
          location.hash = "dashboard/stats"; await wait(); location.hash = "dashboard/table"; await wait();
          r.back = names(); r.hash = location.hash; return r;""")
        self.assertEqual(out["names"], ["zeta", "beta"])
        self.assertEqual((out["search"], out["chip"]), ("eta", "사용 가능"))
        self.assertEqual(out["back"], out["names"])
        self.assertIn("sort=-dataset", out["hash"])

    def test_hostile_link_values_are_ignored(self) -> None:
        out = self.open("#dashboard/table?q=%3Cimg%20src%3Dx%20onerror%3Dalert(1)%3E&sort=constructor&verdict=x", """
          return { imgs: $$("#dash-body img").length, sort: $$('[aria-sort="ascending"],[aria-sort="descending"]').length,
                   chip: document.querySelector(".chip.active").dataset.verdict };""")
        self.assertEqual(out, {"imgs": 0, "sort": 0, "chip": ""})

    def test_csv_matches_the_filtered_list(self) -> None:
        out = self.open("#dashboard/table?verdict=%EC%82%AC%EC%9A%A9+%EA%B0%80%EB%8A%A5", """
          let blob; URL.createObjectURL = (b) => { blob = b; return "blob:x"; }; HTMLAnchorElement.prototype.click = () => {};
          document.querySelector("#dash-csv").click(); return await blob.text();""")
        lines = out.lstrip("\ufeff").strip().split("\r\n")
        self.assertEqual(len(lines), 6)  # 머리글 + '사용 가능' 5건(한 쪽 5개 제한과 무관하게 전부)
        self.assertIn("6,'=cmd|x,", out)

    def test_expired_links_and_stale_notice(self) -> None:
        script = """return { stale: $$(".dash-stale").length, expired: $$(".src-link.expired").length,
                             dead: $$('a[href*="grounding-api-redirect"]').length };"""
        self.assertEqual(self.open("#dashboard/table", script, age_days=5), {"stale": 1, "expired": 1, "dead": 0})
        self.assertEqual(self.open("#dashboard/table", script, age_days=1)["stale"], 0)
        # 라벨·댓글로 이슈가 방금 수정됐어도, 검토가 오래됐으면 만료된 링크다.
        now = datetime.now(timezone.utc).isoformat()
        touched = [{**ROWS[2], "updated_at": now, "reviewed_at": "2026-01-07T00:00:00Z"}]
        self.assertEqual(self.open("#dashboard/table", script, rows=touched), {"stale": 0, "expired": 1, "dead": 0})

    def test_unchecked_lawsuits_are_flagged_only_on_usable_verdicts(self) -> None:
        rows = [row(3, "a", "사용 가능", "확인 불가"), row(2, "b", "사용 가능", "해당 없음"), row(1, "c", "추가 검토 필요", "확인 불가")]
        out = self.open("#dashboard/table", 'return $$("tr.ds-row").map((e) => !!e.querySelector(".lit-caution"));', rows=rows)
        self.assertEqual(out, [True, False, False])

    def test_request_form_suggests_existing_reviews(self) -> None:
        rows = [row(5, "hh-rlhf", "사용 가능", "확인 불가", hf_repo="Anthropic/hh-rlhf"), row(4, "HH-RLHF-extra", "사용 비권고"), row(3, "x", "사용 가능"),
                row(2, "<img src=x onerror=alert(1)>zz", "사용 가능")]
        out = self.open("#request", """
          let opened = 0; window.open = () => { opened++; };
          const type = async (v) => { pick("#dataset-name", v, "input"); await wait(); await wait(); await wait();
            return $$("#name-suggest .suggest-name").map((e) => e.textContent); };
          const r = { spaced: await type("HH RLHF"), org: await type("Anthropic/hh-rlhf"), none: await type("nothing-like-it"),
                      short: await type("x"), hostile: (await type("onerror")).length, imgs: $$("#name-suggest img").length };
          r.hidden = document.querySelector("#name-suggest").hidden;
          await type("hh_rlhf");
          document.querySelector("#review-form").requestSubmit(); await wait(); await wait(); await wait();
          r.duplicate = document.querySelector("#dup-verdict").innerText; r.opened = opened;
          pick("#dataset-name", "brand new", "input");
          document.querySelector("#review-form").requestSubmit(); await wait(); await wait(); await wait();
          r.openedNew = opened;
          const send = async (url) => { document.querySelector("#dataset-repo-url").value = url;
            document.querySelector("#review-form").requestSubmit(); await wait(); await wait(); await wait();
            const el = document.querySelector("#request-notice"); return el.querySelector("#dup-force") ? el.innerText : ""; };
          r.sameRepo = await send("https://huggingface.co/datasets/anthropic/HH-RLHF/tree/main"); r.openedSame = opened;
          pick("#dataset-name", "brand new 2", "input");
          r.otherRepo = await send("https://huggingface.co/datasets/anthropic/hh-rlhf-2");
          return r;""", ready="#dataset-name", rows=rows)
        self.assertEqual(out["spaced"], ["hh-rlhf", "HH-RLHF-extra"])
        self.assertEqual(out["org"], ["hh-rlhf"])
        self.assertEqual((out["none"], out["short"]), ([], []))
        self.assertEqual((out["hostile"], out["imgs"], out["hidden"]), (1, 0, False))
        self.assertIn("사용 가능", out["duplicate"])
        self.assertIn("소송 미확인", out["duplicate"])
        self.assertIn("같은 저장소를 검토한 결과입니다: Anthropic/hh-rlhf", out["sameRepo"])  # 이름이 달라도 저장소가 같으면 알린다
        self.assertEqual((out["openedSame"], out["otherRepo"]), (1, ""))
        self.assertEqual((out["opened"], out["openedNew"]), (0, 1))  # 중복이면 새 이슈를 열지 않고, 새 이름이면 연다

    def test_the_repository_address_is_checked_and_can_be_found_by_name(self) -> None:
        scenario = """
          const asked = [];
          const hub = { "datasets/o/nc": { cardData: { license: ["cc-by-nc-4.0"] }, gated: "auto", tags: ["arxiv:2401.00001"] },
                        "datasets/o/none": { cardData: {}, gated: false, tags: [] }, "datasets/o/evil": { cardData: { license: "<img src=x>" } } };
          window.fetch = (u, o) => {
            if (!String(u).startsWith("https://huggingface.co/api/")) return realFetch(u, o);
            const path = String(u).slice(27); asked.push(path);
            if (path.startsWith("datasets?")) return Promise.resolve(new Response(JSON.stringify([
              { id: "copy/gsm8k-ko-large-translated", downloads: 9 }, { id: "openai/gsm8k", downloads: 5000 }, { id: "x/<b>gsm8k", downloads: 1 }, { id: "u/GSM_8K", downloads: 70 }])));
            if (path.startsWith("datasets/o/down")) return Promise.reject(new Error("offline"));
            const hit = hub[path.split("?")[0]];
            return Promise.resolve(new Response(JSON.stringify(hit || {}), { status: hit ? 200 : 401 }));
          };
          const box = document.querySelector("#repo-check"), url = document.querySelector("#dataset-repo-url");
          const settle = async () => { for (let i = 0; i < 6; i++) await wait(); };
          const type = async (v) => { pick("#dataset-repo-url", v, "input"); await settle(); return box.hidden ? "" : box.innerText; };
          const r = { nc: await type("https://huggingface.co/datasets/o/nc/tree/main") };
          document.querySelector("#repo-check [data-fill]").click(); await settle();
          r.paper = document.querySelector("#paper-urls").value; r.after = $$("#repo-check [data-fill]").length;
          r.none = await type("https://huggingface.co/datasets/o/none"); r.typo = await type("https://huggingface.co/datasets/o/typo");
          r.model = await type("https://huggingface.co/openai/gsm8k"); r.down = await type("https://huggingface.co/datasets/o/down");
          r.other = await type("https://zenodo.org/records/1"); r.evil = await type("https://huggingface.co/datasets/o/evil"); r.imgs = $$("#repo-check img").length;
          await type(""); asked.length = 0;
          pick("#dataset-name", "gsm8k", "input"); await settle(); r.askedWhileTyping = asked.length;
          document.querySelector("#repo-search").click(); await settle();
          r.found = $$("#repo-check [data-fill]").map((b) => b.textContent); r.text = box.innerText;
          document.querySelector("#repo-check [data-fill]").click(); r.filled = url.value;
          return r;"""
        out = self.open("#request", scenario, ready="#dataset-name", rows=[])
        for part in ("저장소를 찾았습니다", "cc-by-nc-4.0", "비상업", "이용 신청"):
            self.assertIn(part, out["nc"])
        self.assertEqual((out["paper"], out["after"]), ("https://arxiv.org/abs/2401.00001", 0))
        self.assertIn("라이선스 표시가 없습니다", out["none"])
        self.assertIn("찾을 수 없습니다", out["typo"])
        self.assertIn("데이터셋 주소가 아닙니다", out["model"])
        self.assertEqual((out["down"], out["other"], out["imgs"]), ("", "", 0))  # 확인하지 못했으면 조용히 넘어간다
        self.assertEqual(out["askedWhileTyping"], 0)  # 이름은 버튼을 눌러야 외부로 나간다
        self.assertEqual(out["found"], ["openai/gsm8k", "u/GSM_8K"])
        self.assertEqual(out["filled"], "https://huggingface.co/datasets/openai/gsm8k")
        en = self.open("#request", scenario, ready="#dataset-name", rows=[], lang="en")
        self.assertNotRegex("".join(str(en[k]) for k in ("nc", "none", "typo", "model", "text")), "[가-힣]")

    def test_requests_do_not_mix_datasets_or_drop_later_edits(self) -> None:
        rows = [row(5, "GSM8K", "사용 가능", hf_repo="openai/gsm8k")]
        out = self.open("#request", """
          const urls = [], r = {}; window.open = (u) => urls.push(new URL(u).searchParams);
          const send = async () => { document.querySelector("#review-form").requestSubmit(); await wait(); await wait(); await wait(); };
          const notice = document.querySelector("#request-notice"); r.dup = [];
          for (const name of ["openai/gsm8k", "https://huggingface.co/datasets/openai/gsm8k", "other/gsm8k"]) {
            pick("#dataset-name", name, "input"); await send(); r.dup.push(!!notice.querySelector("#dup-force")); }
          pick("#dataset-name", "gsm8k", "input"); await send();
          pick("#extra-notes", "나중에 쓴 설명", "input"); notice.querySelector("#dup-force").click(); r.notes = urls.at(-1).get("extra-notes");
          r.link = !notice.hidden; pick("#extra-notes", "또 고침", "input");
          document.querySelector("#extra-notes").dispatchEvent(new Event("input", { bubbles: true })); r.linkGone = notice.hidden;
          document.querySelector("#preview-btn").click(); const seen = document.querySelector("#preview-body");
          pick("#paper-urls", "https://arxiv.org/abs/1", "input"); document.querySelector("#paper-urls").dispatchEvent(new Event("input", { bubbles: true }));
          r.preview = seen.textContent.includes("arxiv.org/abs/1");
          location.hash = "#request?name=BetaSet"; await wait(); await send();
          r.beta = Object.fromEntries([...urls.at(-1)]);
          pick("#extra-notes", "베타 설명", "input"); location.hash = "#request?name=BetaSet"; await wait();
          r.kept = document.querySelector("#extra-notes").value;
          return r;""", ready="#dataset-name", rows=rows)
        self.assertEqual(out["dup"], [True, True, False])
        self.assertEqual((out["notes"], out["link"], out["linkGone"], out["preview"]), ("나중에 쓴 설명", True, True, True))
        self.assertEqual((out["beta"].get("dataset-name"), out["kept"]), ("BetaSet", "베타 설명"))
        self.assertFalse({"paper-urls", "extra-notes", "dataset-repo-url"} & set(out["beta"]))

    def test_existing_issue_without_a_result_is_not_called_reviewed(self) -> None:
        rows = [row(9, "failed one", "", status="review-failed"), row(8, "waiting one", "", status="pending"), row(7, "running one", "", status="reviewing"),
                row(6, "twice", "", status="review-failed"), row(5, "twice", "사용 가능")]
        scenario = """
          window.open = () => {}; const r = {};
          for (const name of ["failed one", "waiting one", "running one", "twice"]) {
            pick("#dataset-name", name, "input");
            document.querySelector("#review-form").requestSubmit(); await wait(); await wait(); await wait();
            const el = document.querySelector("#request-notice"); r[name] = [el.querySelector("h3").innerText, el.innerText.includes("/재검토"), el.innerText];
          }
          return r;"""
        out = self.open("#request", scenario, ready="#dataset-name", rows=rows)
        self.assertEqual([(out[k][0], out[k][1]) for k in ("failed one", "waiting one", "running one", "twice")], [
            ("⚠️ 이미 요청됐지만 검토를 마치지 못한 데이터셋이에요", True), ("🕒 이미 검토를 요청한 데이터셋이에요", True),
            ("⏳ 지금 검토 중인 데이터셋이에요", False), ("🐶 이미 검토된 데이터셋이에요", True)])
        self.assertIn("#5", out["twice"][2])  # 결과가 있는 이슈를 먼저 안내한다
        en = self.open("#request", scenario, ready="#dataset-name", rows=rows, lang="en")
        self.assertNotRegex(" ".join(v[2] for v in en.values()).replace("/재검토", ""), "[가-힣]")

    def test_long_requests_stay_within_the_address_limit(self) -> None:
        scenario = """
          const urls = []; window.open = (u) => { urls.push(u); };
          const notes = "가나다라 ".repeat(1500), set = (id, v) => { document.getElementById(id).value = v; };
          const read = (id) => { const el = document.querySelector(id), box = el.querySelector("textarea");
            return { text: el.innerText, full: box && box.value === notes.trim(), link: el.querySelector(".dup-actions a").getAttribute("href") }; };
          pick("#dataset-name", "brand new", "input"); set("extra-notes", notes);
          document.querySelector("#review-form").requestSubmit(); await wait(); await wait(); await wait();
          const r = { data: read("#request-notice") };
          set("extra-notes", "short");
          document.querySelector("#review-form").requestSubmit(); await wait(); await wait(); await wait();
          r.short = read("#request-notice");
          location.hash = "paper-request"; await wait();
          set("paper-url", "https://arxiv.org/abs/1512.03385"); set("paper-extra-notes", notes);
          document.querySelector("#paper-form").requestSubmit(); await wait();
          r.paper = read("#paper-notice"); r.urls = urls; return r;"""
        out = self.open("#request", scenario, ready="#dataset-name")
        self.assertTrue(all(len(u) <= 5800 for u in out["urls"]), [len(u) for u in out["urls"]])
        self.assertEqual([out[k]["link"] for k in ("data", "short", "paper")], out["urls"])  # 팝업이 막혀도 같은 주소를 직접 열 수 있다
        self.assertEqual([out[k]["full"] for k in ("data", "short", "paper")], [True, None, True])
        self.assertIn("앞부분만 들어갔습니다", out["data"]["text"])
        self.assertIn("paper-url=https%3A%2F%2Farxiv.org%2Fabs%2F1512.03385&", out["urls"][2])
        en = self.open("#request", scenario, ready="#dataset-name", lang="en")
        self.assertNotRegex(en["data"]["text"] + en["paper"]["text"], "[가-힣]")

    def test_risk_levels_follow_the_meaning_of_the_judgment(self) -> None:
        cases = {"리스크 없음": "low", "개인정보 침해 리스크 없음": "low", "상업적 활용 제한 요인 없음": "low", "저작권 침해 리스크 낮음": "low",
                 "추가 검토 필요": "mid", "수집 방식상의 리스크는 낮으나 라이선스 제약이 우선함": "mid", "상업적 이용 가능하나 추가 검토 필요": "mid",
                 "저작권 리스크 존재": "high", "상업적 이용 불가": "high", "포함 가능성이 높으나 잠재적 리스크 존재": "high",
                 "리스크는 낮으나 원본 권리 확인 필요": "unknown", "상업적 이용 가능": "low"}
        rows = [row(i, f"d{i}", "사용 가능", privacy_judgment=text) for i, text in enumerate(cases, 1)]
        out = self.open("#dashboard/charts", """
          const label = $$(".risk-item").map((e) => e.innerText.replace(/\\s+/g, " "));
          location.hash = "dashboard/table"; await wait(); pick("#dash-page-size", "30", "change"); await wait();
          return { label, dots: $$("#dash-tbody tr.ds-row").map((e) => e.children[4].querySelector(".risk-dot").className.split(" ")[1]) };""", rows=rows)
        self.assertEqual(dict(zip(cases, out["dots"])), cases)
        self.assertIn("주의 이상 7건", " ".join(out["label"]))  # 주의 3 · 리스크 있음 3 · 확인 불가 1

    def test_back_button_and_trend_dates(self) -> None:
        rows = [row(2, "b", "사용 가능", created_at="2026-01-05T23:30:00Z"), row(1, "a", "사용 가능", created_at="2026-01-02T12:00:00Z")]
        out = self.open("#dashboard", """
          const shown = () => $$("[data-section-panel]").filter((p) => !p.hidden).map((p) => p.dataset.sectionPanel).join();
          const r = { first: shown(), hash: location.hash };
          document.querySelector('[data-section="trend"]').click(); await wait(); await wait(); r.trend = shown();
          r.range = document.querySelector("#trend-range").innerText;
          r.days = $$(".trend-col").map((e) => e.title.slice(0, 10));
          const d = new Date("2026-01-05T23:30:00Z"); r.local = `2026-01-0${d.getDate()}`;
          history.back(); await wait(); await wait(); r.back = shown(); return r;""", rows=rows)
        self.assertEqual((out["first"], out["trend"], out["back"]), ("stats", "trend", "stats"))
        self.assertEqual(out["hash"], "#dashboard/stats")
        self.assertEqual((out["range"], out["days"][-1]), ("(검토가 있던 최근 2일)", out["local"]))

    def test_a_pasted_list_is_compared_with_existing_reviews(self) -> None:
        rows = [row(9, "GSM8K", "사용 가능", hf_repo="openai/gsm8k", evidence="없음", license_check="=MIT"), row(8, "GSM8K", "사용 비권고", hf_repo="openai/gsm8k"),
                row(7, "HH-RLHF", "추가 검토 필요"), row(6, "Squad", "사용 가능", hf_repo="rajpurkar/squad"), {**row(5, "Waiting", ""), "status": "pending"}]
        scenario = """
          document.querySelector('[data-section="lookup"]').click(); await wait(); await wait();
          const box = document.querySelector("#lookup-input");
          box.value = "1. gsm8k\\tMIT\\nhttps://huggingface.co/datasets/OpenAI/gsm8k?x=1\\nAnthropic/hh-rlhf\\n\\nGSM8K\\nother/squad\\n- waiting\\n<b>new</b>\\nhttps://zenodo.org/records/123";
          box.dispatchEvent(new Event("input")); document.querySelector("#lookup-run").click(); await wait();
          const r = { hash: location.hash, inputs: $$(".lookup-row > strong").map((e) => e.textContent), text: document.querySelector("#lookup-result").innerText,
            badges: $$(".lookup-row").map((e) => [...e.querySelectorAll(":scope > .suggest-row .vbadge")].length),
            asks: $$('.lookup-row a[href^="#request?"]').map((e) => Object.fromEntries(new URLSearchParams(e.getAttribute("href").split("?")[1]))) };
          let blob; const make = URL.createObjectURL; URL.createObjectURL = (b) => { blob = b; return make.call(URL, b); };
          HTMLAnchorElement.prototype.click = () => {};
          document.querySelector("#lookup-csv").click(); r.csv = (await blob.text()).split("\\r\\n");
          const link = location.hash; box.value = ""; document.querySelector("#lookup-run").click(); r.cleared = [location.hash, document.querySelector("#lookup-result").innerText];
          location.hash = link; await wait(); await wait(); r.shared = $$(".lookup-row").length;
          location.hash = $$('.lookup-row a[href^="#request?"]')[0].getAttribute("href"); await wait(); await wait();
          const form = () => [document.querySelector("#dataset-name").value, document.querySelector("#dataset-repo-url").value, location.hash];
          r.form = form();
          location.hash = "request?name=other"; await wait(); await wait(); r.next = form(); location.hash = "request"; await wait(); r.kept = form();
          const copy = document.querySelector("#lookup-link"), label = copy.textContent; Object.defineProperty(navigator, "clipboard", { value: { writeText: async () => {} }, configurable: true });
          copy.click(); await wait(); r.copied = copy.textContent !== label; copy.click(); await wait();
          await new Promise((done) => setTimeout(done, 2300)); r.restored = copy.textContent === label;
          return r;"""
        out = self.open("#dashboard", scenario, rows=rows)
        self.assertEqual(out["inputs"], ["gsm8k", "https://huggingface.co/datasets/OpenAI/gsm8k?x=1", "Anthropic/hh-rlhf", "other/squad", "waiting", "<b>new</b>", "https://zenodo.org/records/123"])
        self.assertEqual(out["badges"], [1, 1, 1, 1, 0, 0, 0])  # 저장소가 다른 squad 는 후보로만 보인다
        self.assertIn("7개 중 3개는 검토 결과가 있습니다", out["text"])
        self.assertIn("다른 검토는 판정이 다릅니다: #8", out["text"])
        self.assertIn("아직 결과가 없습니다. #5", out["text"])
        self.assertEqual(out["asks"], [{"name": "squad", "repo": "https://huggingface.co/datasets/other/squad"}, {"name": "<b>new</b>", "repo": ""},
                                       {"name": "", "repo": "https://zenodo.org/records/123"}])
        self.assertTrue(out["csv"][1].startswith("gsm8k,9,GSM8K,사용 가능,근거 조회 없음,해당 없음,'=MIT,"), out["csv"][1])
        self.assertIn("#6 Squad", out["csv"][4])
        self.assertEqual((out["cleared"], out["shared"]), (["#dashboard/lookup", ""], 7))
        self.assertEqual(out["form"], ["squad", "https://huggingface.co/datasets/other/squad", "#request"])
        self.assertEqual((out["next"], out["kept"]), (["other", "", "#request"],) * 2)  # 앞 데이터셋의 주소가 남지 않는다
        self.assertEqual((out["copied"], out["restored"]), (True, True))
        en = self.open("#dashboard", scenario, rows=rows, lang="en")
        self.assertIn("3 of 7 datasets have a review result", en["text"])
        self.assertNotRegex(en["text"], "[가-힣]")

    def test_trend_dates_do_not_overlap_on_a_phone(self) -> None:
        rows = [row(i, f"d{i}", "사용 가능", created_at=f"{2020 + i // 12}-{i % 12 + 1:02d}-15T12:00:00Z") for i in range(14)]
        out = self.open("#how", """
          const f = document.createElement("iframe"); f.style.cssText = "width:360px;height:1500px;border:0";
          f.src = "plain.html#dashboard/trend"; document.body.append(f); await new Promise((r) => { f.onload = r; });
          for (let i = 0; i < 4; i++) await wait();
          const doc = f.contentDocument, r = {};
          for (const unit of ["day", "month"]) {
            doc.querySelector(`.trend-unit-btn[data-unit="${unit}"]`).click();
            const boxes = [...doc.querySelectorAll(".trend-date")].filter((e) => f.contentWindow.getComputedStyle(e).visibility === "visible").map((e) => e.getBoundingClientRect());
            r[unit] = [boxes.length, boxes.filter((b, i) => i && b.left < boxes[i - 1].right).length];
          }
          return r;""", ready=".tab", rows=rows)
        self.assertEqual(out, {"day": [7, 0], "month": [6, 0]})

    def test_english_wording_follows_the_count_and_covers_fixed_terms(self) -> None:
        old = "https://vertexaisearch.cloud.google.com/grounding-api-redirect/x"
        rows = [row(1, "a", "사용 가능", evidence="없음", created_at="2020-01-15T12:00:00Z", updated_at="2020-01-15T12:00:00Z", license_check="확인 불가",
                    license_judgment="추가 검토 필요", license_basis=f"[출처 1]({old})", litigation="있음", litigation_case="A v. B", litigation_docket="확인 불가")]
        out = self.open("#dashboard/stats", """
          const text = (k) => document.querySelector(`[data-section-panel="${k}"]`).innerText;
          const r = { stats: text("stats") };
          location.hash = "dashboard/trend"; await wait(); await wait(); r.range = document.querySelector("#trend-range").innerText;
          location.hash = "dashboard/litigation"; await wait(); await wait(); r.docket = document.querySelector(".lit-docket").innerText;
          location.hash = "dashboard/table"; await wait(); await wait();
          document.querySelector("#dash-tbody .cell-text[data-full]").dispatchEvent(new MouseEvent("mouseover", { bubbles: true }));
          r.tip = document.querySelector(".cell-tip").innerText;
          document.querySelector("#dash-tbody tr.ds-row").click(); await wait(); await wait();
          r.expired = document.querySelector(".src-link.expired").innerText;
          return r;""", ready='[data-section-panel="stats"] .st-card', rows=rows, lang="en")
        self.assertIn("1 was made without looking up any source", out["stats"])
        self.assertEqual(out["range"], "(last 1 day with reviews)")
        self.assertIn("Source 1", out["expired"])
        self.assertNotRegex(out["docket"] + out["tip"] + out["expired"], "[가-힣]")

    def test_filters_return_to_the_address_bar_after_visiting_another_tab(self) -> None:
        out = self.open("#dashboard/table?gap=1", """
          location.hash = "request"; await wait(); await wait();
          document.querySelector('.tab[data-tab="dashboard"]').click(); await wait(); await wait();
          return { hash: location.hash, listed: names() };""", rows=[row(2, "Gap", "사용 가능", verdict_gap="개인정보: 추가 검토 필요"), row(1, "Fine", "사용 가능")])
        self.assertEqual(out, {"hash": "#dashboard/table?gap=1", "listed": ["Gap"]})

    def test_paper_rows_open_with_the_keyboard(self) -> None:
        out = self.open("#paper-dashboard", """
          const el = document.querySelector("#paper-dash-tbody tr.ds-row .ds-link"); el.focus();
          const r = { focused: document.activeElement === el, tag: el.tagName }; // 버튼이므로 Enter·스페이스는 브라우저가 처리한다
          el.click();
          r.open = el.getAttribute("aria-expanded") === "true" && !el.closest("tr").nextElementSibling.hidden;
          document.querySelector("#skip-link").click(); r.skipped = document.activeElement.id; r.hash = location.hash;
          r.current = $$("[aria-current]").map((x) => x.textContent.trim().slice(0, 8)); r.title = document.title.split(" · ")[0];
          return r;""", rows=None, ready="#paper-dash-tbody tr.ds-row")
        self.assertEqual({k: out[k] for k in ("focused", "tag", "open", "skipped", "hash", "title")},
                         {"focused": True, "tag": "BUTTON", "open": True, "skipped": "main", "hash": "#paper-dashboard", "title": "논문 대시보드"})
        self.assertEqual(len(out["current"]), 2, out)  # 검토 유형과 메뉴에서 하나씩

    def test_results_list_warns_about_doubtful_usable_verdicts(self) -> None:
        rows = [row(3, "a", "사용 가능", evidence="없음", verdict_gap="개인정보: 추가 검토 필요"), row(2, "b", "사용 가능", evidence="웹검색"),
                row(1, "c", "사용 비권고", evidence="없음")]
        script = """
          window.fetch = (u, o) => String(u).includes("api.github.com") ? Promise.resolve(new Response("{}", { status: 403 })) : realFetch(u, o);
          location.hash = "results"; await wait(); await wait(); await wait();
          return $$("#results-list .result-row").map((e) => [...e.querySelectorAll(".lit-caution")].map((c) => c.innerText));"""
        out = self.open("#how", script, ready="#tab-how.active", rows=rows)
        self.assertEqual(out, [["⚠️ 근거 조회 없음", "🔎 항목 판단이 더 엄격"], [], []])
        self.assertNotRegex(json.dumps(self.open("#how", script, ready="#tab-how.active", rows=rows, lang="en"), ensure_ascii=False), "[가-힣]")

    def test_results_list_shows_verdicts_and_filters_by_status(self) -> None:
        # 가짜 API 가 빈 목록을 주므로 실패 응답으로 바꿔 집계 JSON 폴백 경로를 확인한다.
        rows = [row(3, "a", "사용 비권고"), row(2, "b", "", status="review-failed", author="kim"), row(1, "c", "", status="pending")]
        out = self.open("#how", """
          window.fetch = (u, o) => String(u).includes("api.github.com") ? Promise.resolve(new Response("{}", { status: 403 })) : realFetch(u, o);
          location.hash = "results"; await wait(); await wait(); await wait();
          const titles = () => $$("#results-list .result-title").map((e) => e.textContent.slice(0, 2));
          const r = { all: titles(), verdicts: $$("#results-list .vbadge").map((e) => e.textContent) };
          pick("#results-status", "review-failed", "change"); r.failed = titles();
          pick("#results-status", "reviewing", "change"); r.empty = document.querySelector("#results-list").innerText; r.hash = location.hash;
          location.hash = "results?q=%40kim&status=x"; await wait(); r.mine = titles(); r.fixed = location.hash;
          location.hash = "how"; await wait(); location.hash = "results"; await wait(); r.back = [titles(), location.hash];
          pick("#results-search", "", "input"); r.clear = location.hash;
          return r;""", ready=".tab", rows=rows)
        self.assertEqual((out["hash"], out["mine"], out["clear"]), ("#results?status=reviewing", ["#2"], "#results"))
        self.assertEqual(out["back"], [["#2"], "#results?q=%40kim"])  # 다른 메뉴에 다녀와도 조건과 주소가 맞는다
        self.assertEqual(out["all"], ["#3", "#2", "#1"])
        self.assertEqual(out["verdicts"], ["⛔ 사용 비권고"])
        self.assertEqual(out["failed"], ["#2"])
        self.assertIn("이 상태의 검토가 없습니다", out["empty"])

    def test_reviews_written_without_sources_are_flagged(self) -> None:
        rows = [row(3, "none", "사용 가능", evidence="없음"), row(2, "public", "사용 가능", evidence="공개 자료"),
                row(1, "bad", "사용 비권고", evidence="없음")]
        scenario = """
          const r = { flags: $$("#dash-tbody tr.ds-row").map((x) => x.innerText.includes(FLAG)) };
          pick("#dash-evidence", "공개 자료", "change"); r.pub = names();
          location.hash = "dashboard/stats"; await wait(); await wait();
          const box = document.querySelector('[data-section-panel="stats"]'); r.stats = box.innerText;
          box.querySelector('a[href*="evidence="]').click(); await wait(); await wait();
          r.linked = names(); r.select = document.querySelector("#dash-evidence").value;
          document.querySelector("tr.ds-row").click(); await wait(); r.detail = document.querySelector("tr.detail-row").innerText;
          return r;"""
        out = self.open("#dashboard/table", scenario.replace("FLAG", '"근거 조회 없음"'), rows=rows)
        self.assertEqual(out["flags"], [True, False, True])
        self.assertEqual((out["pub"], out["linked"], out["select"]), (["public"], ["none"], "없음"))
        self.assertIn("1건은 자료를 조회하지 않은 결과", out["stats"])
        self.assertIn("/재검토", out["detail"])
        en = self.open("#dashboard/table", scenario.replace("FLAG", '"No sources looked up"'), rows=rows, lang="en")
        self.assertEqual((en["flags"], en["linked"]), ([True, False, True], ["none"]))
        self.assertNotRegex(en["stats"] + en["detail"], "[가-힣]")

    def test_license_differences_from_the_repository_are_shown(self) -> None:
        rows = [row(5, "star", "사용 가능", license_check="Apache 2.0"), row(4, "diff", "사용 가능", license_check="MIT"),
                row(3, "gone", "추가 검토 필요"), row(2, "same", "사용 가능", license_check="MIT"), row(1, "none", "사용 가능")]
        checks = [{"issue": 5, "repo": "o/star", "result": "더 엄격", "license": "cc-by-nc-4.0"},
                  {"issue": 4, "repo": "o/diff", "result": "다름", "license": "<b>x</b>", "previous": "mit", "changed_at": "2026-02-01T00:00:00Z"},
                  {"issue": 3, "repo": "o/gone", "result": "열 수 없음", "license": None},
                  {"issue": 2, "repo": "o/same", "result": "일치", "license": "mit"},
                  {"issue": 1, "repo": "o/none", "result": "모르는 값", "license": "mit"}]
        scenario = """
          const cell = (tr) => { const c = tr.children[2].cloneNode(true); c.querySelectorAll(".sr-only").forEach((e) => e.remove()); return c.textContent.replace(/\\s+/g, " ").trim(); };
          const r = { cells: $$("#dash-tbody tr.ds-row").map(cell), bold: $$("#dash-tbody td b").length };
          pick("#dash-license", "확인 필요", "change"); r.any = names(); r.hash = decodeURIComponent(location.hash);
          document.querySelectorAll("tr.ds-row")[1].click(); await wait();
          r.detail = document.querySelectorAll("tr.detail-row")[1].innerText;
          location.hash = "dashboard/stats"; await wait(); await wait();
          const box = document.querySelector('[data-section-panel="stats"]'); r.stats = box.innerText;
          box.querySelector('.read-warn a[href*="license="]').click(); await wait(); await wait();
          r.linked = names(); r.select = document.querySelector("#dash-license").value;
          location.hash = "dashboard/stats"; await wait(); await wait();
          document.querySelector('[data-section-panel="stats"] .st-risk-num a[href*="license="]').click(); await wait(); await wait(); r.tile = names();
          r.options = document.querySelector("#dash-license").innerText;
          return r;"""
        out = self.open("#dashboard/table", scenario, rows=rows, licenses=checks)
        self.assertEqual(out["cells"], ["Apache 2.0⚠️ 저장소 표시: cc-by-nc-4.0", "MIT📜 저장소 표시: <b>x</b>", "-🚫 저장소를 열 수 없음", "MIT", "-"])
        self.assertEqual((out["bold"], out["any"], out["linked"], out["select"]), (0, ["star", "diff", "gone"], ["star"], "더 엄격"))
        self.assertEqual(out["tile"], out["any"])
        self.assertIn("license=확인", out["hash"])
        self.assertIn("mit 에서 바뀌었습니다", out["detail"])
        self.assertIn("1건은 저장소에 표시된 라이선스의 제한이", out["stats"])
        en = self.open("#dashboard/table", scenario, rows=rows, licenses=checks, lang="en")
        self.assertEqual(en["linked"], ["star"])
        self.assertNotRegex(" ".join(en["cells"]) + en["stats"] + en["detail"] + en["options"], "[가-힣]")

    def test_dashboard_works_without_license_data(self) -> None:
        out = self.open("#dashboard/stats", 'return document.querySelector(\'[data-section-panel="stats"]\').innerText;',
                        ready='[data-section-panel="stats"] .st-card', licenses=None, sources=None)
        self.assertIn("검토 현황", out)
        self.assertNotIn("라이선스 확인 필요", out)

    def test_no_page_scrolls_sideways_on_a_phone(self) -> None:
        pages = ["request", "results", "dashboard/stats", "dashboard/table", "dashboard/litigation", "dashboard/charts",
                 "dashboard/trend", "dashboard/lookup?names=" + "a" * 90 + "%0Amany-1%0Abeta", "how", "paper-request", "paper-results", "paper-dashboard"]
        # 건수가 세 자리일 때 넘치는 칸이 있었다. 실제 규모로 확인한다.
        rows = ROWS + [row(100 + i, f"many-{i}", "추가 검토 필요" if i % 3 else "사용 가능", evidence="없음") for i in range(330)]
        out = self.open("#request", """
          const f = document.createElement("iframe"); f.style.cssText = "width:360px;height:1500px;border:0";
          f.src = "plain.html"; document.body.append(f); await new Promise((r) => { f.onload = r; });
          const over = {};
          for (const p of PAGES) {
            f.contentWindow.location.hash = p; for (let i = 0; i < 4; i++) await wait();
            const w = f.contentDocument.documentElement.scrollWidth; if (w > 360) over[p] = w;
            const line = f.contentDocument.querySelector(".tab-panel.active .ds-row"); if (line && !line.nextElementSibling.offsetHeight) line.click(); // 펼친 상세까지 옆으로 밀지 않고 읽혀야 한다
            const wrap = f.contentDocument.querySelector(".tab-panel.active .dash-table-wrap"); if (wrap && wrap.scrollWidth > wrap.clientWidth + 1) over[p + " table"] = wrap.scrollWidth;
            // 화면은 옆으로 밀리지 않아도 상자 밖으로 삐져나온 내용이 있으면 깨져 보인다(스스로 스크롤하는 표는 제외).
            const scrolls = (e) => ["auto", "scroll", "hidden"].includes(f.contentWindow.getComputedStyle(e).overflowX);
            for (const card of f.contentDocument.querySelectorAll(".tab-panel.active .card")) {
              const right = card.getBoundingClientRect().right;
              for (const e of card.querySelectorAll("*")) {
                if (e.getBoundingClientRect().right <= right + 1) continue;
                let up = e.parentElement; while (up !== card && !scrolls(up)) up = up.parentElement;
                if (up === card) { over[p + " " + e.className] = Math.round(e.getBoundingClientRect().right - right); break; }
              }
            }
          }
          return { over, width: f.contentWindow.innerWidth, table: f.contentDocument.querySelectorAll("tr.ds-row").length,
                   papers: f.contentDocument.querySelectorAll(".paper-item").length };""".replace("PAGES", json.dumps(pages)), ready="#dataset-name", rows=rows)
        self.assertEqual((out["over"], out["width"]), ({}, 360))
        self.assertGreater(out["table"], 0)
        self.assertGreater(out["papers"], 0)

    def test_paper_list_falls_back_to_exported_data(self) -> None:
        out = self.open("#how", """
          window.fetch = (u, o) => String(u).includes("api.github.com") ? Promise.resolve(new Response("{}", { status: 403 })) : realFetch(u, o);
          location.hash = "paper-results"; await wait(); await wait(); await wait();
          return { items: $$("#tab-paper-results .paper-item").length, done: $$("#tab-paper-results .pbadge.ok").length,
                   text: document.querySelector("#tab-paper-results").innerText };""", ready=".tab")
        papers = json.loads((DOCS / "data" / "papers.json").read_text(encoding="utf-8"))["rows"]
        self.assertEqual(out["items"], len(papers))
        self.assertEqual(out["done"], sum(p["status"] == "reviewed" for p in papers))
        self.assertIn("자동 집계 데이터로 표시합니다", out["text"])

    def test_unread_papers_are_flagged_and_urls_are_checked_before_submitting(self) -> None:
        scenario = """
          const papers = [["읽은 논문", "전문"], ["못 읽은 논문", "미확인"], ["예전 논문", undefined]].map(([title, source_read], i) => ({
            issue: i + 1, title, status: "reviewed", copyright: "문제없음", summary: "요약", source_read }));
          window.fetch = (u, o) => String(u).includes("data/papers.json")
            ? Promise.resolve(new Response(JSON.stringify({ rows: papers }))) : realFetch(u, o);
          location.hash = "paper-dashboard"; await wait(); await wait();
          const r = { badges: $$("#paper-dash-tbody tr.ds-row").map((x) => x.innerText.includes(BADGE)),
                      intro: document.querySelector("#paper-dash-body .read-warn").innerText };
          $$("#paper-dash-tbody tr.ds-row")[1].click();
          r.detail = $$("#paper-dash-tbody tr.detail-row")[1].innerText;
          const box = document.querySelector("#paper-url"), note = document.querySelector("#paper-url-check");
          const check = (v) => { box.value = v; box.dispatchEvent(new Event("input")); return note.hidden ? "" : note.className; };
          r.kinds = [check("https://arxiv.org/abs/1512.03385"), check("https://www.sciencedirect.com/journal/water-research"),
                     check("https://openreview.net/forum?id=x"), check("https://www.researchgate.net/x.pdf"),
                     check("https://www.researchgate.net/x\\nhttps://example.org/a.pdf"), check("")];
          r.two = [check("https://arxiv.org/abs/1810.04805\\nhttps://arxiv.org/abs/1907.11692"), note.textContent,
                   check("https://arxiv.org/abs/1810.04805\\nhttps://arxiv.org/pdf/1810.04805v2")];
          r.typo = ["10.1109/CVPR.2016.90", "arxiv.org/abs/1", "Deep Residual Learning", "file:///C:/a.pdf"].map((v) => [check(v), note.textContent]);
          return r;"""
        out = self.open("#how", scenario.replace("BADGE", '"원문 미확인"'), ready=".tab")
        self.assertEqual(out["badges"], [False, True, False])
        self.assertIn("1편", out["intro"])
        self.assertIn("PDF 를 첨부", out["detail"])
        self.assertEqual(out["kinds"], ["url-check ok", "url-check warn", "url-check info", "url-check warn", "url-check ok", ""])
        self.assertEqual((out["two"][0], out["two"][2]), ("url-check warn", "url-check ok"))
        self.assertIn("논문 주소가 2개", out["two"][1])
        self.assertEqual({k for k, _ in out["typo"]}, {"url-check warn"})
        self.assertEqual([m.split("예: ")[-1] for _, m in out["typo"][:2]], ["https://doi.org/10.1109/CVPR.2016.90", "https://arxiv.org/abs/1"])
        en = self.open("#how", scenario.replace("BADGE", '"not verified"'), ready=".tab", lang="en")
        self.assertNotRegex(str(en["typo"]) + str(en["two"]), "[가-힣]")
        self.assertEqual(en["badges"], [False, True, False])
        self.assertNotRegex(en["intro"] + en["detail"].replace("요약", ""), "[가-힣]")

    def test_a_paper_already_registered_is_pointed_out_by_address(self) -> None:
        scenario = """
          const papers = [{ issue: 33, title: "Residual", status: "reviewed", url: "https://github.com/o/r/issues/33", paper_url: "https://arxiv.org/abs/1512.03385" },
                          { issue: 35, title: "Open", status: "pending", paper_url: "https://openreview.net/forum?id=AbC https://doi.org/10.1109/X.1" }, { issue: 36, title: "old row" }];
          window.fetch = (u, o) => String(u).includes("data/papers.json")
            ? Promise.resolve(new Response(JSON.stringify({ rows: papers }))) : realFetch(u, o);
          const box = document.querySelector("#paper-url-suggest"), r = {};
          const type = async (v) => { pick("#paper-url", v, "input"); await wait(); await wait(); await wait(); return box.hidden ? "" : box.innerText; };
          r.hits = [await type("https://arxiv.org/pdf/1512.03385v2"), await type("arXiv:1512.03385"), await type("https://huggingface.co/papers/1512.03385"),
                    await type("https://openreview.net/pdf?id=AbC"), await type("10.1109/X.1")];
          r.miss = [await type("https://arxiv.org/abs/1512.03386"), await type("https://openreview.net/forum?id=abc"), await type("아무 글"), await type("")];
          return r;"""
        out = self.open("#paper-request", scenario, ready="#paper-form")
        self.assertEqual([("#33" in h, "#35" in h) for h in out["hits"]], [(True, False)] * 3 + [(False, True)] * 2)
        self.assertEqual(out["miss"], [""] * 4)
        self.assertNotRegex(" ".join(self.open("#paper-request", scenario, ready="#paper-form", lang="en")["hits"]), "[가-힣]")

    def test_a_paper_can_be_requested_with_only_a_pdf_file(self) -> None:
        scenario = """
          const urls = []; window.open = (u) => { urls.push(u); }; let alerts = 0; window.alert = () => { alerts += 1; };
          const form = document.querySelector("#paper-form"), r = {};
          form.requestSubmit(); await wait(); r.blocked = urls.length;
          document.querySelector("#paper-attach").click(); form.requestSubmit(); await wait();
          r.sent = new URLSearchParams(urls[0].split("?")[1]).get("paper-url"); r.notice = document.querySelector("#paper-notice").innerText;
          document.querySelector("#paper-attach").click(); form.requestSubmit(); await wait(); r.again = urls.length;
          pick("#paper-url", "https://www.sciencedirect.com/a", "input"); form.requestSubmit(); await wait();
          r.warned = document.querySelector("#paper-notice").innerText;
          return r;"""
        out = self.open("#paper-request", scenario, ready="#paper-form")
        self.assertEqual((out["blocked"], out["again"], out["sent"]), (0, 1, "(주소 없음 — 설명 칸에 PDF 첨부)"))
        self.assertIn("끌어다 놓아 첨부", out["notice"])
        self.assertIn("1~3분", out["notice"])
        self.assertIn("자동으로 읽을 수 없습니다", out["warned"])
        en = self.open("#paper-request", scenario, ready="#paper-form", lang="en")
        self.assertNotRegex(en["sent"] + en["notice"] + en["warned"], "[가-힣]")

    def test_address_typos_are_pointed_out_and_repeated_after_submitting(self) -> None:
        scenario = """
          window.open = () => {}; const r = {}, box = document.querySelector("#repo-check");
          const type = async (v) => { pick("#dataset-repo-url", v, "input"); for (let i = 0; i < 4; i++) await wait(); return box.hidden ? "" : box.innerText; };
          r.typo = [await type("https://hugginface.co/datasets/a/b"), await type("https://huggingface.com/datasets/a/b"), await type("https://www.kagle.com/datasets/x")];
          r.text = await type("구글에서 찾았음");
          r.fine = [await type("https://gitlab.com/a/b"), await type("https://zenodo.org/records/1"), await type("https://example.github.io/data"), await type("https://www.biorxiv.org/content/1"),
                    await type("github.com/a/b"), await type("https://www.robots.ox.ac.uk/~vgg/data/")];
          await type("https://hugginface.co/datasets/a/b"); pick("#dataset-name", "Zq", "input");
          document.querySelector("#review-form").requestSubmit(); for (let i = 0; i < 8; i++) await wait();
          r.notice = document.querySelector("#request-notice").innerText;
          return r;"""
        out = self.open("#request", scenario, ready="#review-form")
        for text, want in zip(out["typo"], ("huggingface.co", "huggingface.co", "kaggle.com")):
            self.assertIn(want + " 의 오타", text)
        self.assertIn("저장소 주소가 아닙니다", out["text"])
        self.assertEqual(out["fine"], [""] * 6)
        self.assertIn("오타로 보입니다", out["notice"])
        en = self.open("#request", scenario.replace("구글에서 찾았음", "found it"), ready="#review-form", lang="en")
        self.assertNotRegex(" ".join(en["typo"]) + en["text"] + en["notice"], "[가-힣]")

    def test_trend_bars_show_verdicts_and_open_the_list(self) -> None:
        rows = [row(4, "d", "사용 가능", created_at="2026-02-10T12:00:00Z"), row(3, "c", "사용 비권고", created_at="2026-02-09T12:00:00Z"),
                row(2, "b", "사용 가능", created_at="2026-01-05T12:00:00Z"), {**row(1, "a", "", created_at="2025-12-05T12:00:00Z"), "status": "pending"}]
        scenario = """
          document.querySelector('.trend-unit-btn[data-unit="month"]').click(); await wait();
          const r = { labels: $$(".trend-col").map((e) => e.getAttribute("aria-label")), parts: $$(".trend-col").map((e) => e.querySelectorAll(".st-seg").length), text: document.querySelector('[data-section-panel="trend"]').innerText };
          $$(".trend-col")[2].click(); await wait(); await wait();
          r.names = names(); r.hash = location.hash; const b = document.querySelector("#dash-when"); r.chip = [b.hidden, b.textContent, b.getAttribute("aria-label")];
          b.click(); r.all = names().length; r.hidden = b.hidden; r.after = location.hash;
          location.hash = "dashboard/table?when=2026"; await wait(); await wait(); r.year = names().length;
          location.hash = "dashboard/table?when=x"; await wait(); await wait(); r.bad = names().length;
          return r;"""
        out = self.open("#dashboard/trend", scenario, ready=".trend-col", rows=rows)
        self.assertEqual(out["labels"], ["2025-12: 1건 (미판정 1)", "2026-01: 1건 (사용 가능 1)", "2026-02: 2건 (사용 가능 1, 사용 비권고 1)"])
        self.assertEqual((out["parts"], out["names"], out["hash"]), ([1, 1, 2], ["d", "c"], "#dashboard/table?when=2026-02"))
        self.assertEqual((out["chip"][:2], out["all"], out["hidden"], out["after"]), ([False, "📅 2026-02 ✕"], 4, True, "#dashboard/table"))
        self.assertEqual((out["year"], out["bad"]), (3, 4))
        en = self.open("#dashboard/trend", scenario, ready=".trend-col", rows=rows, lang="en")
        self.assertNotRegex(" ".join(en["labels"]) + en["text"] + en["chip"][2], "[가-힣]")

    def test_a_paper_already_registered_is_pointed_out_by_title(self) -> None:
        scenario = """
          const papers = [{ issue: 33, title: "Deep Residual Learning for Image Recognition", status: "reviewed", url: "https://github.com/o/r/issues/33" },
                          { issue: 35, title: "<img src=x>Deep Residual Networks", status: "pending" }, { issue: 36, title: "", status: "pending" }];
          window.fetch = (u, o) => String(u).includes("data/papers.json")
            ? Promise.resolve(new Response(JSON.stringify({ rows: papers }))) : realFetch(u, o);
          const box = document.querySelector("#paper-suggest");
          const type = async (v) => { pick("#paper-title", v, "input"); await wait(); await wait(); await wait(); return box.hidden ? "" : box.innerText; };
          return { exact: await type("deep residual learning for image-recognition"), start: await type("Deep Residual Lear"), short: await type("Deep"),
                   other: await type("A Completely Different Paper"), link: (await type("Deep Residual Learning for Image Recognition (CVPR 2016)"), box.querySelector("a").href),
                   hostile: (await type("img src=x Deep Residual"), box.querySelectorAll("img").length) };"""
        out = self.open("#paper-request", scenario, ready="#paper-form")
        for key in ("exact", "start"):
            self.assertIn("#33", out[key])
            self.assertIn("검토 완료", out[key])
        self.assertEqual((out["short"], out["other"], out["link"], out["hostile"]), ("", "", "https://github.com/o/r/issues/33", 0))
        en = self.open("#paper-request", scenario, ready="#paper-form", lang="en")
        self.assertNotRegex(en["exact"], "[가-힣]")

    def test_reloading_the_first_page_stays_at_the_top(self) -> None:
        out = self.open("", """
          if (!sessionStorage.again) { sessionStorage.again = 1; location.reload(); await new Promise(() => {}); }
          for (let i = 0; i < 6; i++) await wait();
          return { y: scrollY, hash: location.hash };""")
        self.assertEqual(out, {"y": 0, "hash": "#dashboard/stats"})

    def test_escape_closes_the_share_menu_and_keeps_the_keyboard_position(self) -> None:
        out = self.open("#how", """
          const btn = document.querySelector("#share-btn"), menu = document.querySelector("#share-menu");
          const esc = () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
          btn.click(); menu.querySelector("button").focus(); const opened = !menu.hidden; esc();
          return { opened, closed: menu.hidden, back: document.activeElement === btn };""", ready="#share-btn")
        self.assertEqual(out, {"opened": True, "closed": True, "back": True})

    def test_live_issue_with_a_result_is_not_shown_as_failed(self) -> None:
        out = self.open("#how", """
          const issue = (n, ...l) => ({ number: n, title: "t" + n, html_url: "https://github.com/o/r/issues/" + n, state: "open", comments: 1,
            created_at: "2026-01-01T00:00:00Z", labels: l.map((name) => ({ name })) });
          window.fetch = (u, o) => String(u).includes("api.github.com") ? Promise.resolve(new Response(JSON.stringify(
            [issue(2, "review-failed", "reviewed"), issue(1, "review-failed")]), { status: 200 })) : realFetch(u, o);
          location.hash = "results"; await wait(); await wait(); await wait();
          return $$("#results-list .badge").map((e) => e.className);""", ready=".tab")
        self.assertEqual(out, ["badge done", "badge fail"])

    def test_lawsuits_are_separated_from_related_cases_and_disputes(self) -> None:
        rows = [row(4, "old", "사용 비권고", "있음", litigation_case="A v. B", litigation_strength="강"),  # 새 필드가 없는 이전 집계
                row(3, "letter", "사용 비권고", "있음", litigation_kind="분쟁 이력", litigation_overview="경고장 수령", web_search="예"),
                row(2, "source", "추가 검토 필요", "있음", litigation_kind="관련 소송", litigation_overview="원본: C v. D", web_search="아니오"),
                row(1, "direct", "사용 비권고", "있음", litigation_kind="소송", litigation_case="E v. F", litigation_plaintiff="E", web_search="예")]
        script = """const cards = () => $$("#lit-list .lit-card").map((e) => [e.querySelector(".lit-card-ds").innerText.replace("▸", "").trim(),
            e.querySelector(".lit-kind").innerText, e.querySelector(".lit-card-case").innerText.slice(3), !!e.querySelector(".unverified"), !!e.querySelector(".lit-parties")]);
          const r = { all: cards() }; pick("#lit-kind", "관련 소송", "change"); r.related = cards();
          await wait(); r.count = document.querySelector("#lit-search-count").innerText; r.text = $$("#lit-kind, .lit-intro, .lit-tags").map((e) => e.innerText).join(" "); return r;"""
        out = self.open("#dashboard/litigation", script, ready="#lit-list .lit-card", rows=rows)
        self.assertEqual(out["all"], [["old", "소송", "A v. B", False, False], ["direct", "소송", "E v. F", False, True],
                                      ["source", "관련 소송", "원본: C v. D", True, False], ["letter", "소송 없음 · 분쟁 이력", "경고장 수령", False, False]])
        self.assertEqual([c[0] for c in out["related"]], ["source"])
        self.assertIn("1건 검색됨", out["count"])
        self.assertNotRegex(self.open("#dashboard/litigation", script, ready="#lit-list .lit-card", rows=rows, lang="en")["text"], "[가-힣]")

    def test_english_table_controls_are_translated(self) -> None:
        out = self.open("#dashboard/table", """await wait(); return $$(".dash-tools, .dash-filter, .dash-table thead, .dash-stale, .lit-caution, #results-status")
          .map((e) => e.innerText).join("\\n");""", lang="en", age_days=5, rows=[row(1, "a", "사용 가능", "확인 불가")])
        self.assertNotRegex(out, "[가-힣]")


if __name__ == "__main__":
    unittest.main()
