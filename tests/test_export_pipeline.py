"""집계(export) 파이프라인: 댓글 일괄 조회, 비정상 감소 차단, 푸시 충돌 재시도, 중단된 검토 재시도 대상 선정."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import export_dataset_reviews as E  # noqa: E402
import review_watchdog as W  # noqa: E402
import site_health as H  # noqa: E402


def comment(cid: int, issue: int, body: str = "x") -> dict:
    return {"id": cid, "issue_url": f"https://api.github.com/repos/o/r/issues/{issue}", "body": body}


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


class WriteOutputsTest(unittest.TestCase):
    FIELDS = ["issue", "verdict"]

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
        self.push_other("code.py", "a")
        self.push_other("code2.py", "b")
        done = self.commit_data()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.remote("docs/data/reviews.json"), self.remote("code.py"), self.remote("code2.py")), ("new", "a", "b"))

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


class WatchdogTest(unittest.TestCase):
    NOW = datetime(2026, 12, 31, tzinfo=timezone.utc)

    def issue(self, number: int = 1, created_h: float = 24, idle_h: float = 20, labels: tuple[str, ...] = (), **extra) -> dict:
        at = lambda h: (self.NOW - timedelta(hours=h)).isoformat().replace("+00:00", "Z")  # noqa: E731
        return {"number": number, "created_at": at(created_h), "updated_at": at(idle_h), "labels": [{"name": n} for n in labels], **extra}

    def test_selects_only_recent_idle_issues_without_a_result(self) -> None:
        for expected, issue in (
            (True, self.issue()), (True, self.issue(labels=("review-failed",))), (True, self.issue(labels=("reviewing",))),
            (False, self.issue(labels=("reviewed",))), (False, self.issue(labels=("reviewed", "review-failed"))),
            (False, self.issue(created_h=80)), (False, self.issue(idle_h=1)), (False, self.issue(pull_request={})),
        ):
            self.assertIs(W.needs_retry(issue, self.NOW), expected, issue)

    def test_missing_input_is_not_retried(self) -> None:
        for script, text in zip(("dataset_review.py", "paper_review.py"), W.PERMANENT_FAILURES):
            self.assertIn(text, (ROOT / "scripts" / script).read_text(encoding="utf-8"))  # 문구가 바뀌면 여기서 드러난다
            self.assertTrue(W.is_permanent_failure([{"body": f"## 검토 실패\n{text}"}]))
        self.assertFalse(W.is_permanent_failure([{"body": "## 검토 실패\n429"}]))
        self.assertFalse(W.is_permanent_failure([]))

    def run_main(self, count: int, **env) -> mock.Mock:
        now = datetime.now(timezone.utc)
        self.NOW = now
        issues = [self.issue(n) for n in range(count)]
        get = lambda url, _t: [] if "/comments" in url or "paper-review" in url else issues  # noqa: E731
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", **env}), \
                mock.patch.object(W, "gh_get", side_effect=get), mock.patch.object(W, "dispatch") as dispatch, redirect_stdout(StringIO()):
            self.assertEqual(W.main(), 0)
        return dispatch

    def test_retries_are_capped_and_dry_run_starts_nothing(self) -> None:
        self.assertEqual(self.run_main(9).call_count, W.MAX_PER_RUN)
        self.assertEqual(self.run_main(9, WATCHDOG_DRY_RUN="1").call_count, 0)


class SiteHealthTest(unittest.TestCase):
    NOW = datetime(2026, 12, 31, 8, tzinfo=timezone.utc)

    def data(self, hours: float, rows=({"issue": 1},)) -> bytes:
        return json.dumps({"exported_at": (self.NOW - timedelta(hours=hours)).isoformat(), "rows": list(rows)}).encode()

    def test_detects_stale_empty_and_broken_data(self) -> None:
        self.assertEqual(H.data_problem(self.data(20), self.NOW), "")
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
        with mock.patch.object(H, "fetch", return_value=fresh), redirect_stdout(StringIO()):
            self.assertEqual(H.main(), 0)


if __name__ == "__main__":
    unittest.main()
