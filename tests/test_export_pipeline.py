"""집계(export) 파이프라인: 댓글 일괄 조회, 비정상 감소 차단, 푸시 충돌 재시도, 중단된 검토 재시도 대상 선정."""

from __future__ import annotations

import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_feed  # noqa: E402
import export_dataset_reviews as E  # noqa: E402
import export_paper_reviews as P  # noqa: E402
import gemini_health as G  # noqa: E402
import review_watchdog as W  # noqa: E402
import site_health as H  # noqa: E402


def comment(cid: int, issue: int, body: str = "x") -> dict:
    return {"id": cid, "issue_url": f"https://api.github.com/repos/o/r/issues/{issue}", "body": body}


class PaperAddressTest(unittest.TestCase):
    def test_requested_addresses_are_exported(self) -> None:
        body = "### 논문 제목\n\nT\n\n### 논문 PDF / 웹사이트 URL\n\nhttps://arxiv.org/abs/1512.03385\nhttps://e.org/a\n\n### 설명 (Description)\n\nhttps://e.org/other"
        self.assertEqual(P.requested_urls(body), "https://arxiv.org/abs/1512.03385 https://e.org/a")
        self.assertEqual(P.requested_urls(body.replace("논문 PDF / 웹사이트 URL", "Paper PDF / website URL")), "https://arxiv.org/abs/1512.03385 https://e.org/a")
        self.assertEqual((P.requested_urls("### 논문 PDF / 웹사이트 URL\n\n(주소 없음 — 설명 칸에 PDF 첨부)"), P.requested_urls("")), ("", ""))


class BulkCommentsTest(unittest.TestCase):
    def test_groups_all_pages_in_order(self) -> None:
        pages = [[comment(i, i % 3) for i in range(100)], [comment(101, 1, "last")]]
        with mock.patch.object(E, "gh_get", side_effect=pages) as get:
            grouped = E.list_comments_by_issue("o/r", "t")
        self.assertEqual(get.call_count, 2)
        self.assertEqual(sum(map(len, grouped.values())), 101)
        self.assertEqual(grouped[1][-1]["body"], "last")

    def test_falls_back_to_per_issue_lookup(self) -> None:
        with mock.patch.object(E, "gh_get", side_effect=OSError("down")), redirect_stderr(StringIO()):
            self.assertIsNone(E.list_comments_by_issue("o/r", "t"))
        with mock.patch.object(E, "gh_get", return_value=["fetched"]) as get:
            self.assertEqual(E.issue_comments("o/r", {"number": 1, "comments": 1}, "t", None), ["fetched"])
            # 일괄 조회에서 일부가 빠졌으면 그 이슈만 다시 조회한다
            self.assertEqual(E.issue_comments("o/r", {"number": 1, "comments": 2}, "t", {1: ["one"]}), ["fetched"])
            self.assertEqual(get.call_count, 2)
            self.assertEqual(E.issue_comments("o/r", {"number": 1, "comments": 1}, "t", {1: ["one"]}), ["one"])
            self.assertEqual(E.issue_comments("o/r", {"number": 2, "comments": 0}, "t", {}), [])
            self.assertEqual(get.call_count, 2)


class ResultSelectionTest(unittest.TestCase):
    def test_a_valid_result_outranks_a_failed_run(self) -> None:
        for labels, status in ((["reviewed", "review-failed"], "reviewed"), (["review-failed"], "review-failed"), (["reviewing"], "reviewing"),
                               (["reviewed", "reviewing"], "reviewed"), (["review-failed", "reviewing"], "reviewing"), ([], "pending")):
            self.assertEqual(E.status_from_labels(["dataset-review", *labels]), status)
        self.assertIs(P.status_from_labels, E.status_from_labels)

    def test_only_the_workflow_can_publish_a_result(self) -> None:
        def by(login, body):
            return {"user": {"login": login}, "body": body}
        for module, pick, marker in ((E, E.latest_review_comment, E.REVIEW_MARKER), (P, P.latest_result_comment, "종합의견")):
            real, fake = by("github-actions[bot]", f"{marker} 진짜"), by("someone", f"{marker} 가짜")
            self.assertEqual(pick([real, fake]), real["body"], module.__name__)
            self.assertEqual(pick([fake, {"user": None, "body": marker}]), "")


class ReviewDateTest(unittest.TestCase):
    def test_date_of_the_latest_review_comment(self) -> None:
        bot = {"login": "github-actions[bot]"}
        comments = [{"user": bot, "body": f"{E.REVIEW_MARKER} 1", "created_at": "2026-01-01T00:00:00Z"},
                    {"user": bot, "body": f"{E.REVIEW_MARKER} 2", "created_at": "2026-02-01T00:00:00Z"},
                    {"user": bot, "body": "재검토를 시작합니다", "created_at": "2026-03-01T00:00:00Z"}]
        self.assertEqual(E.latest_review(comments)["created_at"], "2026-02-01T00:00:00Z")
        self.assertEqual(E.latest_review(comments[2:]), {})
        self.assertIn("reviewed_at", E.CSV_FIELDS)


class PreviousVerdictTest(unittest.TestCase):
    @staticmethod
    def review(verdict: str, login: str = "github-actions[bot]") -> dict:
        return {"user": {"login": login}, "body": f"## {E.REVIEW_MARKER}\n\n- **데이터셋명:** X\n- **종합 판정:** {verdict}\n"}

    def test_last_different_verdict_of_the_same_issue(self) -> None:
        ok, more, no = map(self.review, ("사용 가능", "추가 검토 필요", "사용 비권고"))
        note = {"user": {"login": "github-actions[bot]"}, "body": "재검토를 시작합니다"}
        for comments, expected in (([ok, note, more], "사용 가능"), ([no, ok, more, more], "사용 가능"), ([ok, ok], ""), ([ok], ""), ([], ""),
                                   ([self.review("사용 비권고", "someone"), ok], "")):
            self.assertEqual(E.previous_verdict(comments), expected)

    def test_when_the_current_verdict_began(self) -> None:
        ok, more = self.review("사용 가능"), self.review("추가 검토 필요")
        dated = [{**c, "created_at": f"d{i}"} for i, c in enumerate([ok, more, ok, ok])]
        self.assertEqual([E.verdict_since(dated[:n]) for n in range(5)], ["", "d0", "d1", "d2", "d2"])


class FeedTest(unittest.TestCase):
    NS = {"a": "http://www.w3.org/2005/Atom"}

    @staticmethod
    def row(issue: int, verdict: str = "사용 가능", **extra: object) -> dict:
        return {"issue": issue, "dataset": f"d{issue}", "verdict": verdict, "url": f"https://github.com/o/r/issues/{issue}",
                "reviewed_at": f"2026-01-{issue % 28 + 1:02d}T00:00:00Z", **extra}

    def entries(self, rows: list[dict]) -> list[ET.Element]:
        return ET.fromstring(build_feed.build(rows)).findall("a:entry", self.NS)

    def test_newest_first_with_the_change_in_the_title(self) -> None:
        rows = [self.row(1), self.row(2, "추가 검토 필요", previous_verdict="사용 가능", license_judgment="**확인** 필요 ([출처](https://x.y/a))"),
                self.row(3, ""), self.row(4, reviewed_at="")]
        first, second = self.entries(rows)
        same = self.entries([{**rows[1], "verdict_since": "2025-12-01T00:00:00Z"}])[0]
        self.assertEqual(same.find("a:title", self.NS).text, "d2: 추가 검토 필요")  # 이번 재검토로 바뀐 것이 아니다
        self.assertIn("재검토 전: 사용 가능", same.find("a:content", self.NS).text)
        self.assertEqual([e.find("a:title", self.NS).text for e in (first, second)], ["d2: 사용 가능 → 추가 검토 필요", "d1: 사용 가능"])
        self.assertIn("라이선스: 확인 필요\n", first.find("a:content", self.NS).text + "\n")

    def test_a_re_review_is_a_new_entry_and_the_same_data_gives_the_same_file(self) -> None:
        def ids(rows):
            return [e.find("a:id", self.NS).text for e in self.entries(rows)]
        self.assertNotEqual(ids([self.row(1)]), ids([self.row(1, reviewed_at="2026-02-01T00:00:00Z")]))
        self.assertEqual(build_feed.build([self.row(1), self.row(2)]), build_feed.build([self.row(2), self.row(1)]))

    def test_outside_text_cannot_break_the_feed(self) -> None:
        rows = [self.row(1, dataset="<b>&\x00\x1b\ud800x</b>", concerns="]]> <script>"), *(self.row(i) for i in range(2, 90))]
        self.assertEqual(len(self.entries(rows)), build_feed.MAX_ENTRIES)
        self.assertEqual(self.entries(rows[:1])[0].find("a:title", self.NS).text, "<b>&x</b>: 사용 가능")
        self.assertEqual(self.entries([]), [])


class WriteOutputsTest(unittest.TestCase):
    FIELDS = ["issue", "verdict"]

    def test_outside_text_is_not_run_as_a_formula(self) -> None:
        rows = [{"issue": 1, "verdict": '=HYPERLINK("http://x")'}, {"issue": 2, "verdict": "@SUM(1)"}, {"issue": 3, "verdict": "-"}, {"issue": 4, "verdict": "사용 가능"}]
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(self.write(Path(tmp), rows))
            with (Path(tmp) / "reviews.csv").open(encoding="utf-8-sig", newline="") as f:
                self.assertEqual([r["verdict"] for r in csv.DictReader(f)], ['\'=HYPERLINK("http://x")', "'@SUM(1)", "-", "사용 가능"])
            self.assertEqual(json.loads((Path(tmp) / "reviews.json").read_text(encoding="utf-8"))["rows"], rows)  # JSON 은 원문 그대로

    def write(self, out: Path, rows: list[dict], **env) -> bool:
        with mock.patch.dict(os.environ, env), redirect_stderr(StringIO()), redirect_stdout(StringIO()):
            return E.write_outputs("reviews", self.FIELDS, rows, "verdict", out)

    def test_suspicious_shrink_keeps_the_existing_files(self) -> None:
        rows = [{"issue": i, "verdict": "사용 가능"} for i in range(20)]
        broken = [{**r, "verdict": ""} for r in rows]  # 파싱이 깨진 경우: 건수는 같고 판정만 사라진다
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            self.assertTrue(self.write(out, rows))
            before = (out / "reviews.json").read_bytes(), (out / "reviews.csv").read_bytes()
            for bad in ([], rows[:10], broken):
                self.assertFalse(self.write(out, bad))
                self.assertEqual(before, ((out / "reviews.json").read_bytes(), (out / "reviews.csv").read_bytes()))
            self.assertTrue(self.write(out, rows[:19]))  # 이슈 한두 건 삭제는 정상
            self.assertTrue(self.write(out, rows[:5], EXPORT_ALLOW_SHRINK="1"))
            self.assertEqual(len(json.loads((out / "reviews.json").read_text(encoding="utf-8"))["rows"]), 5)
            self.assertEqual(sorted(p.name for p in out.iterdir()), ["reviews.csv", "reviews.json"])

    def test_small_collections_may_shrink(self) -> None:
        self.assertEqual(E.shrink_problem([{"verdict": "a"}] * 3, [], "verdict"), "")


class CommitDataTest(unittest.TestCase):
    """로컬 원격 저장소로 scripts/commit_data.sh 를 실제 실행한다."""

    def git(self, cwd: Path, *args: str) -> str:
        return subprocess.run(["git", *args], cwd=cwd, env=self.env, check=True, capture_output=True, text=True).stdout.strip()

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        who = {f"GIT_{r}_{k}": v for r in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "t"), ("EMAIL", "t@example.com"))}
        self.env = {**os.environ, **who, "GIT_CONFIG_GLOBAL": "/dev/null", "COMMIT_DATA_RETRY_SECONDS": "0"}
        self.git(self.tmp, "init", "-q", "--bare", "-b", "main", "remote.git")
        self.other = self.clone("other", full=True)
        (self.other / "docs/data").mkdir(parents=True)
        for name in ("reviews.csv", "reviews.json", "papers.csv", "papers.json"):
            (self.other / "docs/data" / name).write_text("old\n")
        self.push_other("README", "1")
        self.runner = self.clone("runner")

    def clone(self, name: str, full: bool = False) -> Path:
        depth = [] if full else ["--depth", "1"]  # actions/checkout 과 같은 얕은 복제
        self.git(self.tmp, "clone", "-q", *depth, f"file://{self.tmp}/remote.git", name)
        return self.tmp / name

    def push_other(self, path: str, text: str) -> None:
        (self.other / path).write_text(text)
        self.git(self.other, "add", "-A")
        self.git(self.other, "commit", "-qm", f"other {path}")
        self.git(self.other, "push", "-q", "origin", "HEAD:main")

    def commit_data(self) -> subprocess.CompletedProcess:
        return subprocess.run([str(ROOT / "scripts/commit_data.sh"), "main"], cwd=self.runner, env=self.env, capture_output=True, text=True)

    def remote(self, path: str) -> str:
        return self.git(self.tmp / "remote.git", "show", f"main:{path}")

    def test_pushes_on_top_of_concurrent_commits(self) -> None:
        (self.runner / "docs/data/reviews.json").write_text("new\n")
        (self.runner / "docs/data/licenses.json").write_text("checks\n")
        (self.runner / "docs/data/feed.xml").write_text("feed\n")
        self.push_other("code.py", "a")
        self.push_other("code2.py", "b")
        done = self.commit_data()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.remote("docs/data/reviews.json"), self.remote("code.py"), self.remote("code2.py")), ("new", "a", "b"))
        self.assertEqual((self.remote("docs/data/licenses.json"), self.remote("docs/data/feed.xml")), ("checks", "feed"))

    def test_a_network_error_between_attempts_does_not_give_up(self) -> None:
        """푸시가 거절된 직후의 fetch 까지 실패해도 다음 시도로 넘어간다."""
        shim = self.tmp / "bin"
        shim.mkdir()
        real = subprocess.run(["which", "git"], capture_output=True, text=True, check=True).stdout.strip()
        (shim / "git").write_text(f'#!/bin/bash\nif [ "$1" = fetch ] && [ ! -e "{shim}/failed" ]; then touch "{shim}/failed"; exit 128; fi\nexec "{real}" "$@"\n')
        (shim / "git").chmod(0o755)
        (self.runner / "docs/data/reviews.json").write_text("new\n")
        self.push_other("code.py", "a")
        self.env["PATH"] = f"{shim}:{self.env['PATH']}"
        done = self.commit_data()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((shim / "failed").exists())
        self.assertEqual((self.remote("docs/data/reviews.json"), self.remote("code.py")), ("new", "a"))

    def test_conflicting_data_uses_the_latest_export(self) -> None:
        (self.runner / "docs/data/reviews.json").write_text("new\n")
        self.push_other("docs/data/reviews.json", "other export\n")
        done = self.commit_data()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.remote("docs/data/reviews.json"), "new")

    def test_no_change_means_no_commit(self) -> None:
        before = self.git(self.tmp / "remote.git", "rev-parse", "main")
        self.assertEqual(self.commit_data().returncode, 0)
        self.assertEqual(self.git(self.tmp / "remote.git", "rev-parse", "main"), before)

    def test_time_only_changes_are_saved_at_most_every_three_hours(self) -> None:
        def export(at: datetime, rows: str = "[]") -> str:
            return f'{{\n  "exported_at": "{at.isoformat().replace("+00:00", "Z")}",\n  "rows": {rows}\n}}\n'

        now = datetime.now(timezone.utc)
        for saved_h, rows, committed in ((1, "[]", False), (4, "[]", True), (1, "[1]", True)):
            with self.subTest(saved_h=saved_h, rows=rows):
                for name in ("reviews.json", "papers.json"):
                    (self.other / "docs/data" / name).write_text(export(now - timedelta(hours=saved_h)))
                self.push_other(f"code{saved_h}{len(rows)}", "x")
                self.git(self.runner, "fetch", "-q", "origin", "main")
                self.git(self.runner, "reset", "-q", "--hard", "FETCH_HEAD")
                before = self.git(self.tmp / "remote.git", "rev-parse", "main")
                (self.runner / "docs/data/reviews.json").write_text(export(now, rows))
                (self.runner / "docs/data/papers.json").write_text(export(now))
                done = self.commit_data()
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIs(self.git(self.tmp / "remote.git", "rev-parse", "main") != before, committed, done.stdout)
                self.git(self.other, "pull", "-q", "--rebase", "origin", "main")

    def test_text_that_looks_like_a_diff_header_still_counts_as_a_change(self) -> None:
        (self.runner / "docs/data/reviews.csv").write_text("old\n++ 추가된 행\n")
        self.assertEqual(self.commit_data().returncode, 0)
        self.assertIn("++ 추가된 행", self.remote("docs/data/reviews.csv"))


class WatchdogTest(unittest.TestCase):
    NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)

    def issue(self, number: int = 1, created_h: float = 24, idle_h: float = 20, labels: tuple[str, ...] = (), **extra) -> dict:
        at = lambda h: (self.NOW - timedelta(hours=h)).isoformat().replace("+00:00", "Z")  # noqa: E731
        return {"number": number, "created_at": at(created_h), "updated_at": at(idle_h), "labels": [{"name": n} for n in labels], **extra}

    def test_selects_only_recent_idle_issues_without_a_result(self) -> None:
        for expected, issue in (
            (True, self.issue()), (True, self.issue(labels=("review-failed",))), (True, self.issue(labels=("reviewing",))),
            (False, self.issue(labels=("reviewed",))), (False, self.issue(labels=("reviewed", "review-failed"))),
            (False, self.issue(created_h=80, labels=("review-failed",))), (False, self.issue(idle_h=1)), (False, self.issue(pull_request={})),
            (False, self.issue(idle_h=1, labels=("reviewing",))),
            (True, self.issue(created_h=9000, labels=("reviewed", "reviewing"))),  # 재검토가 도중에 끊긴 이슈
            (True, self.issue(created_h=9000, idle_h=9000, labels=("dataset-review",))),  # 한 번도 시작되지 않은 이슈는 오래돼도 챙긴다
        ):
            self.assertIs(W.needs_check(issue, self.NOW), expected, issue)

    def test_decision_follows_the_order_of_comments(self) -> None:
        say = lambda *bodies: [{"user": {"login": "github-actions[bot]"}, "body": b} for b in bodies]  # noqa: E731
        start, fail = "🤖 자동 법적 리스크 검토를 시작합니다. 잠시만", "## ⚠️ 자동 법적 리스크 검토 실패\n\n429"
        done, empty = f"## {E.REVIEW_MARKER}\n본문", f"## ⚠️ 자동 법적 리스크 검토 실패\n\n{W.PERMANENT_FAILURES[0]}"
        for expected, labels, comments in (
            ("label", ("review-failed",), (start, fail, start, done)), ("label", (), (start, done)), ("label", ("reviewing",), (start, done)),
            ("retry", ("review-failed",), (start, done, start, fail)), ("retry", ("reviewing",), (start,)), ("retry", (), ()),
            ("retry", ("reviewed", "reviewing"), (start, done, start)), ("retry", ("reviewed", "reviewing"), (start, done, start, start)),
            ("stuck", ("reviewed", "reviewing"), (start, done, start, start, start)), ("", ("review-failed",), (start, empty)),
        ):
            self.assertEqual(W.decide(self.issue(labels=labels), "dataset-review", say(*comments), self.NOW), expected, (labels, comments))
        old = self.issue(created_h=9000, labels=("reviewed", "reviewing"))
        self.assertEqual(W.decide(old, "dataset-review", say(start, done, start), self.NOW), "retry")
        # 사람이 결과 양식을 흉내 낸 댓글로 '검토 완료'가 되지는 않는다.
        self.assertEqual(W.decide(self.issue(), "dataset-review", [{"user": {"login": "someone"}, "body": done}], self.NOW), "retry")
        self.assertEqual(W.decide(self.issue(), "paper-review", say("🤖 자동 논문 법무 검토를 시작합니다", "종합의견: 가능"), self.NOW), "label")

    def test_start_notices_match_the_workflows(self) -> None:
        for name in W.WORKFLOWS.values():
            text = (ROOT / ".github/workflows" / name).read_text(encoding="utf-8")
            for notice in W.START_NOTICES:
                self.assertIn(notice, text)

    def test_finished_review_without_a_label_is_labelled_instead_of_repeated(self) -> None:
        done = {"user": {"login": "github-actions[bot]"}, "body": f"## {E.REVIEW_MARKER}"}
        with mock.patch.object(W, "send") as send:
            self.assertEqual(self.run_main(1, comments=[done]).call_count, 0)
            self.assertEqual([c.args[0] for c in send.call_args_list], ["POST"])
            self.assertEqual(send.call_args.args[3], {"labels": ["reviewed"]})
            send.reset_mock()
            self.run_main(1, comments=[done], WATCHDOG_DRY_RUN="1")
            send.assert_not_called()
            W.mark_reviewed("o/r", self.issue(3, labels=("dataset-review", "review-failed", "reviewing")), "t")
            self.assertEqual([c.args[1].rsplit("/", 1)[1] for c in send.call_args_list], ["labels", "review-failed", "reviewing"])

    def test_one_unreadable_issue_does_not_stop_the_others_and_untried_ones_go_first(self) -> None:
        now = datetime.now(timezone.utc)
        self.NOW = now
        started = {"user": {"login": "github-actions[bot]"}, "body": "검토를 시작합니다"}

        def get(url: str, _token: str) -> list:
            if "/comments" in url:
                number = int(url.split("/issues/")[1].split("/")[0])
                if number == 3:
                    raise OSError("일시 오류")
                return [started] if number < 3 else []  # 오래된 0~2번은 이미 한 번 시도했다
            return [] if "paper-review" in url else [self.issue(n, created_h=30 - n) for n in range(9)]
        out = StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "WATCHDOG_DRY_RUN": ""}), \
                mock.patch.object(W, "gh_get", side_effect=get), mock.patch.object(W, "dispatch") as dispatch, \
                redirect_stdout(out), mock.patch("sys.stderr", StringIO()):
            self.assertEqual(W.main(), 1)  # 확인하지 못한 이슈가 있었음을 알린다
        self.assertEqual([c.args[2] for c in dispatch.call_args_list], [4, 5, 6, 7, 8])
        self.assertIn("이번에 실행하지 않은 이슈: #0, #1, #2", out.getvalue())

    def test_missing_input_is_not_retried(self) -> None:
        for script, text in zip(("dataset_review.py", "paper_review.py", "paper_review.py", "paper_review.py"), W.PERMANENT_FAILURES, strict=True):
            self.assertIn(text, (ROOT / "scripts" / script).read_text(encoding="utf-8"))  # 문구가 바뀌면 여기서 드러난다
            self.assertTrue(W.is_permanent_failure([{"body": f"## 검토 실패\n{text}"}]))
        self.assertFalse(W.is_permanent_failure([{"body": "## 검토 실패\n429"}]))
        self.assertFalse(W.is_permanent_failure([]))

    def run_main(self, count: int, comments=(), created_h: float = 24, **env) -> mock.Mock:
        now = datetime.now(timezone.utc)
        self.NOW = now
        issues = [self.issue(n, created_h=created_h) for n in range(count)]

        def get(url: str, _token: str) -> list:
            if "/comments" in url:
                return list(comments)
            page = int(url.split("&page=")[1].split("&")[0])
            return [] if "paper-review" in url else issues[(page - 1) * 100:page * 100]
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", **env}), \
                mock.patch.object(W, "gh_get", side_effect=get), mock.patch.object(W, "dispatch") as dispatch, redirect_stdout(StringIO()):
            self.assertEqual(W.main(), 0)
        return dispatch

    def test_retries_are_capped_and_dry_run_starts_nothing(self) -> None:
        self.assertEqual(self.run_main(9).call_count, W.MAX_PER_RUN)
        self.assertEqual(self.run_main(9, WATCHDOG_DRY_RUN="1").call_count, 0)

    def test_issues_about_to_pass_the_time_limit_go_first(self) -> None:
        now = datetime.now(timezone.utc)
        self.NOW = now
        data = [self.issue(n, created_h=30 - n) for n in range(6)] + [self.issue(90, created_h=9000)]
        paper = [self.issue(50, created_h=70)]
        get = lambda url, _t: [] if "/comments" in url else paper if "paper-review" in url else data  # noqa: E731
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", "WATCHDOG_DRY_RUN": ""}), \
                mock.patch.object(W, "gh_get", side_effect=get), mock.patch.object(W, "dispatch") as dispatch, redirect_stdout(StringIO()):
            W.main()
        self.assertEqual([c.args[1:3] for c in dispatch.call_args_list],
                         [(W.WORKFLOWS["paper-review"], 50), *((W.WORKFLOWS["dataset-review"], n) for n in range(4))])

    def test_old_issue_is_started_once_and_found_beyond_the_first_page(self) -> None:
        started = {"user": {"login": "github-actions[bot]"}, "body": "검토를 시작합니다"}
        question = {"user": {"login": "someone"}, "body": "언제 되나요?"}
        self.assertEqual(self.run_main(1, comments=[question], created_h=9000).call_count, 1)
        self.assertEqual(self.run_main(1, comments=[question, started], created_h=9000).call_count, 0)
        self.assertEqual(self.run_main(1, comments=[started], created_h=24).call_count, 1)  # 최근 이슈는 중단된 뒤에도 다시 시도
        with mock.patch.object(W, "gh_get", side_effect=[[{}] * 100, [{}] * 3]):
            self.assertEqual(len(W.list_open_issues("o/r", "dataset-review", "t")), 103)


class TitleTest(unittest.TestCase):
    """양식이 붙이는 제목 머리말(한국어·영어)은 이름에 남지 않는다."""

    def test_form_prefixes_are_removed_in_both_languages(self) -> None:
        for module, listing, field, cases in (
            (E, "list_review_issues", "dataset", ("[데이터셋검토] X", "[검토] X", "[Dataset Review] X", "[dataset review]X")),
            (P, "list_paper_issues", "title", ("[논문검토] X", "[Paper Review] X")),
        ):
            issues = [{"number": i, "title": t, "labels": []} for i, t in enumerate(cases, 1)]
            with mock.patch.object(module, listing, return_value=issues), \
                    mock.patch.object(module, "list_comments_by_issue", return_value={}), \
                    mock.patch.object(module, "issue_comments", return_value=[]), \
                    mock.patch.object(module, "write_outputs", return_value=True) as write, \
                    mock.patch.object(sys, "argv", ["x"]), \
                    mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r"}), redirect_stdout(StringIO()):
                self.assertEqual(module.main(), 0)
            self.assertEqual([r[field] for r in write.call_args.args[2]], ["X"] * len(cases))


class PaperFieldsTest(unittest.TestCase):
    """논문 대시보드의 항목 값: 뒤에 붙은 설명의 낱말이 판정을 뒤집으면 안 된다."""

    def test_the_stated_judgment_wins_over_words_in_the_explanation(self) -> None:
        for norm, cases in (
            (P.norm_privacy, {"미포함": "미포함", "포함": "포함", "확인 불가": "확인 불가", "": "확인 불가", "없음": "미포함",
                              "포함 — 얼굴 영상 (동의 절차 언급 없음)": "포함", "포함(이름). 익명화 조치 없음": "포함",
                              "확인 불가 (원문에 언급 없음)": "확인 불가", "미포함 (논문에 명시 없음)": "미포함", "포함되지 않음": "미포함", "개인정보가 포함되어 있지 않음": "미포함",
                              "논문에 명시 없음": "확인 불가", "얼굴 영상 포함": "포함",
                              "개인정보 없음": "미포함", "식별 가능한 개인 정보 없음": "미포함", "관련 정보 없음": "확인 불가"}),
            (P.norm_data_type, {"외부 Dataset(AI Dataset) 사용": "외부 Dataset", "연구자 자체 생성(실험) 데이터": "자체 생성", "혼합": "혼합",
                                "미사용 (외부 Dataset 없음)": "미사용", "확인 불가": "확인 불가", "자체 생성 (외부 데이터 없음)": "자체 생성"}),
            (P.norm_copyright, {"문제없음": "문제없음", "문제 없음 (추가 확인 필요 없음)": "문제없음", "검토 필요": "검토 필요",
                                "문제없음으로 단정할 수 없음": "검토 필요", "검토 필요 없음": "문제없음", "별도 검토 필요치 않음": "문제없음",
                                "문제없음 — 라이선스 명시, 추가 검토 필요성 없음": "문제없음", "문제없음 (CC BY 4.0 명시, 추가 검토 필요 사항 없음)": "문제없음",
                                "문제 없음 (라이선스 명시 → 검토 필요성 낮음)": "문제없음", "검토 필요 (문제없음 확인 불가)": "검토 필요",
                                "라이선스 명시 없음 → 검토 필요": "검토 필요", "저작권 정보 없음": "확인 불가",
                                "문제없음 (단, 라이선스 명시 없음 → 검토 필요)": "검토 필요", "문제 없음, 단 데이터 라이선스 언급 없어 검토 필요": "검토 필요"}),
            (P.norm_experiment, {"예": "예", "아니오": "아니오", "확인 불가 (예: 코드만 공개)": "확인 불가", "예 (ImageNet 사용)": "예",
                                 "아니오 — 예비 실험": "아니오", "": "확인 불가"}),
        ):
            for text, expected in cases.items():
                self.assertEqual(norm(text), expected, (norm.__name__, text))


    def test_labels_are_read_in_every_usual_form(self) -> None:
        tail = ("\n## 1. Personal Information Legal Review\n- **Result:** 포함\n## 2. Copyright Review\n- **Result:** 검토 필요\n"
                "## 3. Dataset Verification Result\n- **Result:** 혼합\n## 결론\n- **이 논문이 Dataset을 이용한 실험 논문인가?: 예**\n")
        for text, privacy, right in (
            ("- **개인정보: 미포함**\n- **저작권: 문제없음**", "미포함", "문제없음"), ("- **개인정보**: 미포함\n- **저작권**: 문제없음", "미포함", "문제없음"),
            ("- **개인정보(Personal Information): 미포함**", "미포함", "검토 필요"), ("- 🔐 **개인정보 포함 여부** — 미포함", "미포함", "검토 필요"),
            ("| 항목 | 판정 | 이유 |\n| --- | --- | --- |\n| **개인정보** | 미포함 | 얼굴: 포함 안 함 |", "미포함", "검토 필요"), ("", "포함", "검토 필요"),
            # 값이 빈 항목은 다음 항목의 값을 가져오지 않는다
            ("- **개인정보:**\n- **저작권: 문제없음**", "포함", "문제없음"), ("- **개인정보:**\n  - 미포함\n- **저작권:** 문제없음", "미포함", "문제없음"),
            ("(1) **개인정보:** 미포함\n(2) **저작권:** 문제없음", "미포함", "문제없음"), ("① **개인정보:** 미포함\n② **저작권:** 문제없음", "미포함", "문제없음"),
            ("| 개인정보: | 미포함 |\n| 저작권: | 문제없음 |", "미포함", "문제없음"), ("- `개인정보`: 미포함\n- *저작권*: 문제없음", "미포함", "문제없음"),
            ("- [개인정보]: 미포함\n- **저작권 검토 결과: 문제없음**", "미포함", "문제없음"),
        ):
            row = P.parse_paper("## 종합의견\n\n- **논문 초록:** 이 논문은 개인정보: 보호 기술, 저작권: 관리 체계를 다룬다.\n" + text + tail)
            self.assertEqual((row["privacy"], row["copyright"], row["experiment"], row["data_type"]), (privacy, right, "예", "혼합"), text)
        row = P.parse_paper("## 종합의견\n\n**AI 실험 데이터셋 사용 논문 여부: 예** / **사용 데이터 유형: 혼합** / **개인정보: 포함** / **저작권: 검토 필요**\n")
        self.assertEqual((row["privacy"], row["copyright"], row["experiment"], row["data_type"]), ("포함", "검토 필요", "예", "혼합"))


class SiteHealthTest(unittest.TestCase):
    NOW = datetime(2026, 12, 31, 8, tzinfo=timezone.utc)

    def data(self, hours: float, rows=({"issue": 1},)) -> bytes:
        return json.dumps({"exported_at": (self.NOW - timedelta(hours=hours)).isoformat(), "rows": list(rows)}).encode()

    def test_detects_stale_empty_and_broken_data(self) -> None:
        self.assertEqual(H.data_problem(self.data(20), self.NOW), "")
        self.assertEqual(H.check_warning(b'{"checked_at": "%s"}' % self.NOW.isoformat().encode(), self.NOW), "")
        self.assertIn("마지막 확인", H.check_warning(b'{"checked_at": "2020-01-01T00:00:00Z"}', self.NOW))
        self.assertIn("형식", H.check_warning(b"[]", self.NOW))
        self.assertIn("158건을 조회하지 못해", H.check_warning(b'{"checked_at": "%s", "failed": 158}' % self.NOW.isoformat().encode(), self.NOW))
        for raw, text in ((self.data(40), "36시간"), (self.data(1, ()), "0건"), (b"<html>", "형식"), (b"[]", "형식"), (b"{}", "형식")):
            self.assertIn(text, H.data_problem(raw, self.NOW))

    def test_reports_every_problem_and_fails(self) -> None:
        fresh = json.dumps({"exported_at": datetime.now(timezone.utc).isoformat(), "rows": [1]}).encode()

        def fetch(url: str) -> bytes:
            if url.endswith("app.js"):
                raise OSError("404")
            return fresh
        with mock.patch.object(H, "fetch", side_effect=fetch), redirect_stdout(StringIO()) as out:
            self.assertEqual(H.main(), 1)
        self.assertIn("app.js: 열 수 없습니다", out.getvalue())
        for screen, code in (("", 0), ("결과 표가 그려지지 않습니다", 1)):
            with mock.patch.object(H, "fetch", return_value=fresh), mock.patch.object(H, "render_problem", return_value=screen), redirect_stdout(StringIO()) as out:
                self.assertEqual(H.main(), code)
            self.assertIn("::warning::data/feed.xml", out.getvalue())  # 피드 문제는 경고만 한다

    def test_feed_and_screen_checks(self) -> None:
        self.assertEqual(H.feed_warning(build_feed.build([FeedTest.row(1)])), "")
        self.assertIn("없습니다", H.feed_warning(build_feed.build([])))
        self.assertIn("형식", H.feed_warning(b"<html>"))
        pages = iter(["", '<div id="dash-body">불러오는 중</div>', '<tr class="ds-row" data-idx="0">'])
        with mock.patch.object(H.shutil, "which", return_value="chrome"), mock.patch.object(H.time, "sleep"), \
                mock.patch.object(H.subprocess, "run", side_effect=lambda *a, **k: mock.Mock(stdout=next(pages))) as run:
            self.assertEqual(H.render_problem("https://e.org/"), "")
            self.assertEqual(run.call_count, 3)
        with mock.patch.object(H.shutil, "which", return_value="chrome"), mock.patch.object(H.time, "sleep"), \
                mock.patch.object(H.subprocess, "run", side_effect=subprocess.TimeoutExpired("chrome", 1)):
            self.assertIn("그려지지 않습니다", H.render_problem("https://e.org/"))


class GeminiHealthTest(unittest.TestCase):
    KEYS = [("GEMINI_API_KEY", "secret-a"), ("GEMINI_API_KEY_B", "secret-b")]
    CHAINS = {"검색": ["new", "old"], "예비": ["old"], "작성": []}

    def check(self, codes: dict, keys=KEYS) -> tuple[list[str], list[str]]:
        """codes: (경로 조각, 키) 또는 경로 조각 → 상태 코드. 없으면 200."""
        def probe(path: str, key: str) -> int:
            name = "key" if path.startswith("models?") else path.split("/")[1]
            return codes.get((name, key), codes.get(name, 200))
        with mock.patch.object(G, "probe", side_effect=probe):
            return G.check(keys, self.CHAINS)

    def test_healthy(self) -> None:
        self.assertEqual(self.check({}), ([], []))

    def test_partial_problems_only_warn(self) -> None:
        errors, warnings = self.check({("key", "secret-a"): 401, ("old", "secret-b"): 503})
        self.assertEqual((errors, len(warnings)), ([], 1))
        self.assertIn("GEMINI_API_KEY:", warnings[0])
        self.assertNotIn("secret", "".join(warnings))
        self.assertEqual(self.check({("old", "secret-a"): 404}), ([], []))  # 다른 키에서는 쓸 수 있다
        self.assertEqual(self.check({"key": 0})[0], [])  # 접속 장애는 고장으로 단정하지 않는다

    def test_unusable_states_fail(self) -> None:
        self.assertEqual(len(self.check({"key": 401})[0]), 1)
        self.assertEqual(len(self.check({}, keys=[])[0]), 1)
        errors, warnings = self.check({"old": 404})
        self.assertEqual((len(errors), len(warnings)), (1, 1))
        self.assertIn("예비", errors[0])

    def test_probe_never_leaks_the_key(self) -> None:
        def boom(request, timeout):
            self.assertNotIn("secret", request.full_url)
            raise OSError("secret-a")
        out = StringIO()
        with mock.patch.object(G.urllib.request, "urlopen", side_effect=boom), mock.patch.object(G.time, "sleep"), \
                redirect_stdout(out), redirect_stderr(out):
            self.assertEqual(G.probe("models/x", "secret-a"), 0)
        self.assertEqual(out.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
