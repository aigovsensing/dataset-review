"""검토 워크플로의 셸 단계를 가짜 gh 로 실제 실행해, 어떤 상황에서도 이슈에 결과와 라벨이 올바로 남는지 검증한다.

GitHub 에 접속하지 않는다. 단계의 `if` 는 아래 CONDITIONS 에 있는 것만 허용해, 조건이 바뀌면 테스트도 함께 고치게 한다.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

try:
    import yaml
except ImportError:  # 로컬에 PyYAML 이 없으면 건너뛴다(CI 에는 설치한다)
    yaml = None

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
FAKE_GH = r'''#!/usr/bin/env bash
if [ "$1" = api ] && [[ "$*" != *"/comments"* ]]; then cat "$FAKE_ISSUE"; exit 0; fi
if [ "$1" = api ] && [[ "$2" == *"?since="* ]]; then # 이미 등록된 댓글 조회. GitHub 은 줄바꿈을 CRLF 로 돌려주기도 한다
  echo LOOKUP >> "$GH_LOG"
  if [ -n "$FAKE_POSTED" ]; then jq -n --rawfile b review.md '[{body: "다른 댓글"}, {body: ($b | gsub("\n"; "\r\n") | rtrimstr("\r\n"))}]'; else echo '[{"body":"다른 댓글"}]'; fi
  exit 0
fi
if [ "$1" = api ]; then
  echo POST >> "$GH_LOG"
  if [ -n "$FAKE_COMMENT_FAIL" ] && [ "$(grep -c "^POST" "$GH_LOG")" -le "$FAKE_COMMENT_FAIL" ]; then echo "gh: ${FAKE_ERROR:-Bad Gateway (HTTP 502)}" >&2; exit 1; fi
  { echo "RESULT $2"; cat review.md; } >> "$GH_LOG"; echo 1; exit 0
fi
echo "$*" >> "$GH_LOG"
if [ "$2" = comment ] && [ -n "$FAKE_NOTICE_FAIL" ]; then exit 1; fi
if [ -n "$FAKE_LABEL_FAIL" ] && [[ "$*" == *"--add-label reviewed"* ]] && [ "$(grep -c "add-label reviewed" "$GH_LOG")" -le "$FAKE_LABEL_FAIL" ]; then exit 1; fi
'''
LOADED = "steps.load_issue.outcome != 'failure'"
CONDITIONS = {
    "": lambda s: s["ok"],
    "github.event_name == 'workflow_dispatch'": lambda s: s["ok"] and s["dispatch"],
    "github.event_name != 'workflow_dispatch'": lambda s: s["ok"] and not s["dispatch"],
    f"${{{{ !cancelled() && {LOADED} }}}}": lambda s: s["outcome"].get("load_issue") != "failure",
    f"${{{{ always() && {LOADED} }}}}": lambda s: s["outcome"].get("load_issue") != "failure",
    "steps.run_review.outcome != 'success'": lambda s: s["ok"] and s["outcome"].get("run_review") != "success",
}


@unittest.skipUnless(yaml and shutil.which("jq") and shutil.which("bash"), "PyYAML·jq·bash 필요")
class ReviewStepsTest(unittest.TestCase):
    def run_job(self, name: str, review: str, *, dispatch: bool = False, labels: tuple[str, ...] = (), pip_fails=False,
                body: str = "이벤트 본문", checkout: bool = True, **env):
        """워크플로의 단계를 순서대로 실행하고 (성공 여부, gh 호출 기록)을 돌려준다. review 는 검토 스크립트 대역."""
        job = yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))["jobs"]["review"]
        state = {"ok": checkout, "dispatch": dispatch, "outcome": {}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bin").mkdir()
            for tool, code in (("gh", FAKE_GH), ("python", "#!/usr/bin/env bash\n" + review), ("sleep", "#!/bin/sh\n"),
                               ("pip", f"#!/bin/sh\nexit {int(pip_fails)}\n")):
                (root / "bin" / tool).write_text(code, encoding="utf-8")
                (root / "bin" / tool).chmod(0o755)
            (root / "issue-src.json").write_text(json.dumps({
                "title": "불러온 제목", "body": "불러온 본문\n\"따옴표\" $HOME `id`", "labels": [{"name": n} for n in labels],
            }), encoding="utf-8")
            (root / "event.json").write_text(json.dumps({"issue": {"title": "이벤트 제목", "body": body}, "action": "opened"}), encoding="utf-8")
            if checkout:
                (root / "scripts").symlink_to(WORKFLOWS.parents[1] / "scripts")
            log = root / "gh.log"
            log.touch()
            base = {**os.environ, "PATH": f"{root / 'bin'}:{os.environ['PATH']}", "GH_LOG": str(log), "RUNNER_TEMP": tmp,
                    "GITHUB_EVENT_PATH": str(root / "event.json"),
                    "FAKE_ISSUE": str(root / "issue-src.json"), "GITHUB_REPOSITORY": "o/r", "ISSUE_NUMBER": "7", **env}
            for step in job["steps"]:
                if "uses" in step or not CONDITIONS[str(step.get("if", ""))](state):
                    continue
                values = {"ISSUE_FILE": f"{tmp}/issue.json",
                          "REVIEW_OUTCOME": state["outcome"].get("run_review", "skipped"),
                          "COMMENT_OUTCOME": state["outcome"].get("post_comment", "skipped")}
                step_env = {k: values.get(k, "") if "${{" in str(v) else str(v) for k, v in step.get("env", {}).items()}
                self.assertNotIn("${{", step["run"], "셸에 표현식을 직접 넣으면 이슈 내용이 명령으로 실행될 수 있다")
                done = subprocess.run(["bash", "-e", "-c", step["run"]], cwd=tmp, env={**base, **step_env}, capture_output=True, text=True)
                outcome = "success" if done.returncode == 0 else "failure"
                if "id" in step:
                    state["outcome"][step["id"]] = outcome
                if outcome == "failure" and not step.get("continue-on-error"):
                    state["ok"] = False
            return state["ok"], log.read_text(encoding="utf-8")

    def each(self):
        for name in ("dataset-review", "paper-review"):
            with self.subTest(workflow=name):
                yield name

    def test_success_posts_result_and_clears_previous_failure(self) -> None:
        for name in self.each():
            ok, log = self.run_job(name, 'echo "결과: $(jq -r .title "$ISSUE_FILE")" > review.md')
            self.assertTrue(ok)
            self.assertIn("RESULT repos/o/r/issues/7/comments\n결과: 이벤트 제목", log)
            self.assertIn("--add-label reviewed", log)
            self.assertIn("--remove-label review-failed", log)
            self.assertNotIn("--add-label review-failed", log)

    def test_reported_failure_keeps_its_own_message(self) -> None:
        for name in self.each():
            ok, log = self.run_job(name, 'echo "한도 소진" > review.md; exit 1')
            self.assertFalse(ok)
            self.assertIn("한도 소진", log)
            self.assertIn("--add-label review-failed", log)
            self.assertNotIn("--add-label reviewed", log)

    def test_a_failed_checkout_still_tells_the_requester(self) -> None:
        for name in self.each():
            ok, log = self.run_job(name, "echo x > review.md", checkout=False)
            self.assertFalse(ok)
            self.assertIn("검토가 결과를 만들지 못하고 중단되었습니다", log)
            self.assertIn("--add-label review-failed", log)

    def test_crash_or_install_failure_still_explains_itself(self) -> None:
        for name in self.each():
            for kwargs in ({"review": "exit 1"}, {"review": "echo x > review.md", "pip_fails": True}):
                ok, log = self.run_job(name, **kwargs)
                self.assertFalse(ok)
                self.assertIn("검토가 결과를 만들지 못하고 중단되었습니다", log)
                self.assertIn("`/재검토`", log)
                self.assertIn("--remove-label reviewing", log)
                self.assertIn("--add-label review-failed", log)

    def test_failed_start_notice_does_not_stop_the_review(self) -> None:
        for name in self.each():
            ok, log = self.run_job(name, "echo ok > review.md", FAKE_NOTICE_FAIL="1")
            self.assertTrue(ok)
            self.assertIn("--add-label reviewed", log)

    def test_unposted_result_is_not_marked_reviewed(self) -> None:
        for name in self.each():
            with tempfile.TemporaryDirectory() as tmp:
                summary = Path(tmp) / "summary.md"
                ok, log = self.run_job(name, "echo 끝난 검토 > review.md", FAKE_COMMENT_FAIL="99", GITHUB_STEP_SUMMARY=str(summary))
                self.assertIn("끝난 검토", summary.read_text(encoding="utf-8"))  # 검토 내용을 잃지 않는다
            self.assertFalse(ok)
            self.assertNotIn("--add-label reviewed", log)
            self.assertIn("--add-label review-failed", log)
            self.assertEqual(log.count("POST"), 5)

    def test_posting_survives_an_outage_without_duplicates(self) -> None:
        for name in self.each():
            ok, log = self.run_job(name, "echo ok > review.md", FAKE_COMMENT_FAIL="4")
            self.assertTrue(ok)
            self.assertEqual(log.count("RESULT"), 1)
            # 서버가 오류를 돌려줬지만 실제로는 등록된 경우: 다시 올리지 않고 성공으로 처리한다.
            ok, log = self.run_job(name, "printf '첫 줄\n둘째 줄\n' > review.md", FAKE_COMMENT_FAIL="4", FAKE_POSTED="1")
            self.assertTrue(ok)
            self.assertEqual((log.count("POST"), log.count("RESULT")), (1, 0))
            self.assertIn("--add-label reviewed", log)

    def test_a_deleted_issue_is_not_retried(self) -> None:
        for name in self.each():
            ok, log = self.run_job(name, "echo ok > review.md", FAKE_COMMENT_FAIL="99", FAKE_ERROR="This issue was deleted (HTTP 410)")
            self.assertFalse(ok)
            self.assertEqual(log.count("POST"), 1)

    def test_a_very_long_issue_body_still_starts_the_review(self) -> None:
        for name in self.each():  # 환경변수로 넘기면 128KB(한글 약 4만 3천 자)에서 단계가 시작되지 않는다
            ok, log = self.run_job(name, 'jq ".body|length" "$ISSUE_FILE" > review.md', body="가" * 65000)
            self.assertTrue(ok)
            self.assertIn("comments\n65000", log)

    def test_the_result_label_is_retried(self) -> None:
        for name in self.each():
            ok, log = self.run_job(name, "echo ok > review.md", FAKE_LABEL_FAIL="1")
            self.assertTrue(ok)
            self.assertEqual(log.count("--add-label reviewed"), 2)
            self.assertIn("label create reviewed", log)  # 저장소에 라벨이 없어서 실패했을 수도 있다
            ok, log = self.run_job(name, "echo ok > review.md", FAKE_LABEL_FAIL="99")
            self.assertFalse(ok)  # 라벨이 없으면 목록에 '대기'로 보인다. 성공으로 표시하지 않는다
            self.assertIn("RESULT", log)

    def test_dispatch_loads_the_issue_by_number(self) -> None:
        for name in self.each():
            ok, log = self.run_job(name, 'jq -r \'.title + "|" + .body\' "$ISSUE_FILE" > review.md', dispatch=True, labels=(name,))
            self.assertTrue(ok)
            self.assertIn('불러온 제목|불러온 본문\n"따옴표" $HOME `id`', log)

    def test_dispatch_for_a_wrong_issue_touches_nothing(self) -> None:
        for name in self.each():
            for number, labels in (("7", ("bug",)), ("7; id", (name,)), ("", (name,))):
                ok, log = self.run_job(name, "echo x > review.md", dispatch=True, labels=labels, ISSUE_NUMBER=number)
                self.assertFalse(ok)
                self.assertEqual(log, "")


@unittest.skipUnless(yaml, "PyYAML 필요")
class WorkflowWiringTest(unittest.TestCase):
    def test_export_listens_to_the_real_review_workflow_names(self) -> None:
        names = {yaml.safe_load((WORKFLOWS / f"{n}.yml").read_text(encoding="utf-8"))["name"] for n in ("dataset-review", "paper-review")}
        # YAML 1.1 에서 키 `on` 은 True 로 읽힌다.
        trigger = yaml.safe_load((WORKFLOWS / "export-reviews.yml").read_text(encoding="utf-8"))[True]["workflow_run"]
        self.assertEqual(set(trigger["workflows"]), names)

    def test_every_job_has_a_time_limit(self) -> None:
        for path in WORKFLOWS.glob("*.yml"):
            for job in yaml.safe_load(path.read_text(encoding="utf-8"))["jobs"].values():
                self.assertIn("timeout-minutes", job, path.name)

    def test_running_jobs_are_never_cancelled_by_later_events(self) -> None:
        for name in ("dataset-review", "paper-review", "export-reviews"):
            concurrency = yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))["concurrency"]
            self.assertIs(concurrency["cancel-in-progress"], False)
            self.assertRegex(re.sub(r"\s+", " ", concurrency["group"]), r"github\.run_id")


if __name__ == "__main__":
    unittest.main()
