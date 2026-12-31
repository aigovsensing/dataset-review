"""어떤 이벤트가 어떤 워크플로를 실행시키는지, 워크플로 파일의 실제 조건식을 계산해 검증한다.

GitHub 표현식 중 이 저장소가 쓰는 문법만 지원한다. 지원하지 않는 함수가 조건식에 새로 쓰이면 오류로 드러난다.
"""

from __future__ import annotations

import json
import re
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

try:
    import yaml
except ImportError:  # 로컬에 PyYAML 이 없으면 건너뛴다(CI 에는 설치한다)
    yaml = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import recheck_unsourced as RU  # noqa: E402

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
TOKEN = re.compile(r"\s*(?:('(?:[^']|'')*')|(&&|\|\||==|!=|!|[(),])|([A-Za-z_][\w.*-]*))")
FUNCTIONS = {
    "contains": lambda haystack, needle: needle in haystack,
    "startsWith": lambda text, prefix: str(text).startswith(prefix),
    "fromJSON": json.loads,
}


def lookup(context: dict, path: str):
    """없는 값은 GitHub 처럼 빈 값으로 본다."""
    value = context
    parts = path.split(".")
    for i, part in enumerate(parts):
        if part == "*":
            return [lookup(item, ".".join(parts[i + 1:])) for item in value or []]
        value = value.get(part) if isinstance(value, dict) else None
    return "" if value is None else value


def evaluate(expression: str, context: dict):
    code, at = [], 0
    expression = expression.strip()
    while at < len(expression):
        m = TOKEN.match(expression, at)
        if not m:
            raise ValueError(f"해석할 수 없는 표현식: {expression[at:at + 40]}")
        text, op, name = m.groups()
        at = m.end()
        if text:
            code.append(repr(text[1:-1].replace("''", "'")))
        elif op:
            code.append({"&&": " and ", "||": " or ", "!": " not "}.get(op, op))
        elif expression[at:].lstrip().startswith("("):
            code.append(f"F[{name!r}]")
        else:
            code.append(f"V({name!r})")
    return eval("".join(code), {"F": FUNCTIONS, "V": lambda path: lookup(context, path)})  # noqa: S307 - 저장소 파일만 입력


def render(template: str, context: dict) -> str:
    return re.sub(r"\$\{\{(.*?)\}\}", lambda m: str(evaluate(m.group(1), context)), template, flags=re.S)


def load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text(encoding="utf-8"))


def issue_event(name: str, *, labels=(), author="requester", **event) -> dict:
    return {"github": {"event_name": name, "run_id": "R1", "event": {
        "issue": {"number": 7, "user": {"login": author}, "labels": [{"name": n} for n in labels]}, **event}}}


def comment_event(body: str, *, by="requester", association="NONE", labels=("dataset-review",), pull=False) -> dict:
    ctx = issue_event("issue_comment", labels=labels, action="created",
                      comment={"body": body, "user": {"login": by}, "author_association": association})
    if pull:
        ctx["github"]["event"]["issue"]["pull_request"] = {"url": "x"}
    return ctx


@unittest.skipUnless(yaml, "PyYAML 필요")
class ReviewTriggerTest(unittest.TestCase):
    def cases(self, label: str, other: str):
        opened = lambda *labels: issue_event("issues", labels=labels, action="opened")  # noqa: E731
        labeled = lambda name, *labels: issue_event("issues", labels=(*labels, name), action="labeled", label={"name": name})  # noqa: E731
        comment = lambda body, **kw: comment_event(body, **{"labels": (label,), **kw})  # noqa: E731
        return (
            ("새 이슈", True, opened(label)),
            ("다른 종류의 이슈", False, opened(other)),
            ("라벨 없는 이슈", False, opened()),
            ("이미 검토된 채로 열린 이슈", False, opened(label, "reviewed")),
            ("이슈 생성 때 함께 오는 라벨 이벤트", False, labeled(label)),
            ("재검토 라벨", True, labeled("rerun-review", label, "reviewed")),
            ("다른 종류 이슈의 재검토 라벨", False, labeled("rerun-review", other)),
            ("만족도 라벨", False, labeled("ai-review-confidence-high", label, "reviewed")),
            ("번호를 지정한 실행", True, {"github": {"event_name": "workflow_dispatch", "run_id": "R1"}, "inputs": {"issue_number": "7"}}),
            ("작성자의 /재검토", True, comment("/재검토")),
            ("작성자의 /rerun 과 설명", True, comment("/rerun\nfixed the URL")),
            ("검토가 끝난 이슈의 /재검토", True, comment("/재검토", labels=(label, "reviewed"))),
            ("구성원의 /재검토", True, comment("/재검토", by="staff", association="MEMBER")),
            ("남의 이슈에 단 /재검토", False, comment("/재검토", by="stranger")),
            ("기여 이력만 있는 사람의 /재검토", False, comment("/재검토", by="stranger", association="CONTRIBUTOR")),
            ("일반 댓글", False, comment("감사합니다. /재검토 는 필요 없습니다")),
            ("다른 종류 이슈의 /재검토", False, comment("/재검토", labels=(other,))),
            ("PR 의 /재검토", False, comment("/재검토", pull=True)),
        )

    def test_each_event_runs_exactly_the_intended_reviews(self) -> None:
        for name, other in (("dataset-review", "paper-review"), ("paper-review", "dataset-review")):
            workflow = load(name)
            for title, runs, context in self.cases(name, other):
                with self.subTest(workflow=name, event=title):
                    self.assertIs(bool(evaluate(workflow["jobs"]["review"]["if"], context)), runs)
                    group = render(workflow["concurrency"]["group"], context)
                    if runs:
                        self.assertEqual(group, f"{name}-7-review")  # 같은 이슈의 검토는 차례로

    def test_irrelevant_events_never_wait_in_the_review_group(self) -> None:
        """검토를 하지 않는 흔한 이벤트가 검토 그룹에 들어가면 대기 중인 검토를 밀어낸다."""
        harmless = {"이슈 생성 때 함께 오는 라벨 이벤트", "만족도 라벨", "일반 댓글", "남의 이슈에 단 /재검토", "기여 이력만 있는 사람의 /재검토"}
        for name, other in (("dataset-review", "paper-review"), ("paper-review", "dataset-review")):
            group = load(name)["concurrency"]["group"]
            for title, _runs, context in self.cases(name, other):
                if title in harmless:
                    self.assertEqual(render(group, context), f"{name}-7-R1", title)

    def test_every_used_event_is_subscribed(self) -> None:
        for name in ("dataset-review", "paper-review"):
            triggers = load(name)[True]  # YAML 1.1 에서 키 `on` 은 True 로 읽힌다
            self.assertEqual(set(triggers), {"issues", "issue_comment", "workflow_dispatch"})
            self.assertEqual(triggers["issue_comment"], {"types": ["created"]})
            self.assertIn("issue_number", triggers["workflow_dispatch"]["inputs"])


@unittest.skipUnless(yaml, "PyYAML 필요")
class ExportTriggerTest(unittest.TestCase):
    def test_export_runs_after_reviews_but_not_after_skipped_ones(self) -> None:
        workflow = load("export-reviews")
        finished = lambda conclusion: {"github": {"event_name": "workflow_run", "run_id": "R1", "event": {  # noqa: E731
            "workflow_run": {"conclusion": conclusion}}}}
        for context, runs in ((finished("success"), True), (finished("failure"), True), (finished("skipped"), False),
                              ({"github": {"event_name": "schedule", "run_id": "R1"}}, True),
                              ({"github": {"event_name": "workflow_dispatch", "run_id": "R1"}, "inputs": {"allow_shrink": False}}, True),
                              (issue_event("issues", action="labeled"), True)):
            self.assertIs(bool(evaluate(workflow["jobs"]["export"]["if"], context)), runs)
            self.assertEqual(render(workflow["concurrency"]["group"], context), "export-reviews-" + ("main" if runs else "R1"))


    def test_a_run_that_allows_shrinking_is_not_replaced_while_waiting(self) -> None:
        group = load("export-reviews")["concurrency"]["group"]
        context = {"github": {"event_name": "workflow_dispatch", "run_id": "R1"}, "inputs": {"allow_shrink": True}}
        self.assertEqual(render(group, context), "export-reviews-R1")


class RecheckUnsourcedTest(unittest.TestCase):
    """확인이 필요한 검토의 일괄 재검토: 사람이 실행하거나 하루 건수를 정했을 때만, 정한 건수만."""

    ROWS = [{"issue": n, "dataset": f"d{n}", "verdict": v, "evidence": e, "state": s} for n, v, e, s in (
        (1, "사용 비권고", "없음", "open"), (2, "사용 가능", "없음", "open"), (3, "사용 가능", "공개 자료", "open"),
        (4, "사용 가능", "없음", "closed"), (5, "추가 검토 필요", "없음", "open"), (6, "사용 가능", "없음", "open"), (7, "", "", "open"))]

    def run_main(self, env: dict, stale=(), checks=None, sources=None, failures=()):
        sent, issue = [], {"state": "open", "labels": [{"name": "dataset-review"}, {"name": "reviewed"}], "updated_at": "2026-01-01T00:00:00Z"}
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        busy = {**issue, "labels": issue["labels"] + [{"name": "reviewing"}], "updated_at": now}
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "reviews.json"
            data.write_text(json.dumps({"rows": self.ROWS}), encoding="utf-8")
            licenses = Path(tmp) / "licenses.json"
            if checks is not None:
                licenses.write_text(json.dumps({"rows": [{"issue": n, "result": r} for n, r in checks]}), encoding="utf-8")
            links = Path(tmp) / "sources.json"
            if sources is not None:
                links.write_text(json.dumps({"rows": [{"issue": n, "problems": [{}]} for n in sources]}), encoding="utf-8")
            with mock.patch.object(RU, "SOURCES", links), mock.patch.object(RU, "LICENSES", licenses), mock.patch.object(RU, "DATA", data), mock.patch.object(RU, "INTERVAL", 0), \
                    mock.patch.object(RU, "gh_get", lambda url, _t: list(failures) if "labels=review-failed" in url else busy if int(url.rsplit("/", 1)[1]) in stale else issue), \
                    mock.patch.object(RU, "dispatch", lambda _r, w, n, _t: sent.append((w, n))), \
                    mock.patch.dict("os.environ", {"GITHUB_TOKEN": "t", "GITHUB_REPOSITORY": "o/r", **env}):
                code = RU.main()
        return code, [n for _, n in sent]

    def test_risky_verdicts_first_and_only_unsourced_open_issues(self) -> None:
        self.assertEqual([r["issue"] for r in RU.candidates(self.ROWS, RU.find_problems(self.ROWS, [], []))], [6, 2, 5, 1])
        self.assertEqual(self.run_main({"RECHECK_LIMIT": "3", "RECHECK_VERDICT": "전체"}), (0, [6, 2, 5]))
        self.assertEqual(self.run_main({"RECHECK_VERDICT": "사용 가능"}), (0, [6, 2]))

    def test_recently_tried_issues_move_to_the_back(self) -> None:
        """다시 검토해도 해결되지 않는 이슈가 매번 앞자리를 차지하면 나머지는 순서가 오지 않는다."""
        ago = lambda days: (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")  # noqa: E731
        rows = [{**r, "updated_at": ago(2 if r["issue"] in (6, 2) else 30 + r["issue"])} for r in self.ROWS]
        self.assertEqual([r["issue"] for r in RU.candidates(rows, RU.find_problems(rows, [], []))], [5, 1, 6, 2])

    def test_license_mismatches_can_be_chosen_instead(self) -> None:
        env = {"RECHECK_TARGET": "라이선스 불일치"}
        checks = [(1, "더 엄격"), (2, "다름"), (3, "더 엄격"), (4, "다름"), (5, "일치"), (6, "열 수 없음")]
        self.assertEqual(self.run_main(env, checks=checks), (0, [3, 2, 1]))
        self.assertEqual(self.run_main({**env, "RECHECK_VERDICT": "사용 비권고"}, checks=checks), (0, [1]))
        self.assertEqual(self.run_main(env), (1, []))  # 대조 기록이 아직 없음
        self.assertEqual(self.run_main({"RECHECK_TARGET": "?"}), (2, []))

    def test_reviews_with_bad_sources_can_be_chosen_instead(self) -> None:
        env = {"RECHECK_TARGET": "출처 링크 문제", "RECHECK_VERDICT": "전체"}
        self.assertEqual(self.run_main(env, sources=[1, 3, 4]), (0, [3, 1]))
        self.assertEqual(self.run_main(env), (1, []))  # 확인 기록이 아직 없음

    def test_reviews_with_a_stricter_item_can_be_chosen_instead(self) -> None:
        rows = [{**r, "verdict_gap": "개인정보: 추가 검토 필요" if r["issue"] in (3, 4, 5) else ""} for r in self.ROWS]
        with mock.patch.object(self, "ROWS", rows, create=True):
            self.assertEqual(self.run_main({"RECHECK_TARGET": "항목 판단 불일치", "RECHECK_VERDICT": "전체"}), (0, [3, 5]))

    def test_reviews_with_doubtful_content_can_be_chosen_instead(self) -> None:
        rows = [{**r, "concerns": "개인정보 포함 여부를 확인하지 못함" if r["issue"] in (3, 5) else ""} for r in self.ROWS]
        with mock.patch.object(self, "ROWS", rows, create=True):
            self.assertEqual(self.run_main({"RECHECK_TARGET": "내용 점검", "RECHECK_VERDICT": "전체"}), (0, [3, 5]))

    def test_every_target_in_the_menu_is_accepted(self) -> None:
        menu = re.search(r'options: \[("근거 없음".*)\]', (Path(__file__).resolve().parents[1] / ".github/workflows/recheck-unsourced.yml").read_text(encoding="utf-8")).group(1)
        self.assertEqual(tuple(json.loads(f"[{menu}]")), RU.TARGETS)
        self.assertLessEqual({*RU.TARGETS[:1], *RU.MISMATCH, *RU.TARGETS[2:-1]}, set(RU.SEVERITY))

    def test_the_run_page_lists_what_would_be_reviewed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / "summary.md"
            self.run_main({"RECHECK_DRY_RUN": "1", "RECHECK_LIMIT": "2", "GITHUB_STEP_SUMMARY": str(page)})
            text = page.read_text(encoding="utf-8")
        self.assertIn("| [#6](https://github.com/o/r/issues/6) | d6 | 사용 가능 | 근거 없음 |", text)
        self.assertIn("대상 2건 (남은 대상 약 2건)", text)

    def test_all_problems_can_be_chosen_at_once_worst_first(self) -> None:
        env = {"RECHECK_TARGET": "전체", "RECHECK_VERDICT": "전체"}
        # 6·2 는 근거 없음, 3 은 저장소가 더 엄격함(사용 가능), 5 는 근거 없음 + 출처 문제, 1 은 근거 없음(비권고)
        self.assertEqual(self.run_main(env, checks=[(3, "더 엄격"), (6, "일치")], sources=[5, 2]), (0, [3, 2, 6, 5, 1]))
        self.assertEqual(self.run_main(env), (0, [6, 2, 5, 1]))  # 대조 기록이 없어도 나머지는 고른다

    def test_daily_run_is_off_by_default_and_never_repeats_itself(self) -> None:
        old, new = "2026-11-01T00:00:00Z", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = [{**r, "reviewed_at": {6: new, 1: ""}.get(r["issue"], old)} for r in self.ROWS]
        auto = {"RECHECK_AUTO": "1", "RECHECK_TARGET": "전체"}
        with mock.patch.object(self, "ROWS", rows, create=True):
            for limit in ("", "0", "00", "-1", " "):
                self.assertEqual(self.run_main({**auto, "RECHECK_LIMIT": limit}), (0, []))
            self.assertEqual(self.run_main({**auto, "RECHECK_LIMIT": "5"}), (0, [2, 5]))  # 6 은 새 방식으로 이미 다시 썼고, 1 은 날짜를 모른다
            self.assertEqual(self.run_main({**auto, "RECHECK_LIMIT": "1"}), (0, [2]))
            self.assertEqual(self.run_main({**auto, "RECHECK_LIMIT": "5"}, failures=[{"number": 9}]), (0, []))  # 한도가 부족한 날은 쉰다

    def test_a_review_that_died_midway_can_be_chosen_again(self) -> None:
        now = datetime(2026, 1, 3, tzinfo=timezone.utc)
        labels = [{"name": n} for n in ("dataset-review", "reviewed", "reviewing")]
        ready = [RU.is_ready({"state": "open", "labels": labels, "updated_at": at}, now) for at in ("2026-01-01T00:00:00Z", "2026-01-02T23:00:00Z")]
        self.assertEqual(ready, [True, False])

    def test_reviews_in_progress_are_skipped_and_dry_run_sends_nothing(self) -> None:
        self.assertEqual(self.run_main({"RECHECK_LIMIT": "1"}, stale=(6,)), (0, [2]))
        self.assertEqual(self.run_main({"RECHECK_DRY_RUN": "1"}), (0, []))
        self.assertEqual(self.run_main({"RECHECK_LIMIT": "x"}), (2, []))
        self.assertEqual(self.run_main({"RECHECK_LIMIT": "0"}), (0, []))

    @unittest.skipUnless(yaml, "PyYAML 필요")
    def test_workflow_runs_by_hand_or_only_when_a_daily_number_is_set(self) -> None:
        workflow = load("recheck-unsourced")
        self.assertEqual(set(workflow[True]), {"workflow_dispatch", "schedule"})
        job = workflow["jobs"]["recheck"]
        daily = lambda number: {"github": {"event_name": "schedule"}, "vars": {"RECHECK_PER_DAY": number} if number else {}, "inputs": {}}  # noqa: E731
        by_hand = {"github": {"event_name": "workflow_dispatch"}, "vars": {}, "inputs": {"target": "근거 없음", "limit": "5"}}
        self.assertEqual([bool(evaluate(job["if"], c)) for c in (daily(""), daily("3"), by_hand)], [False, True, True])
        keys = ("RECHECK_AUTO", "RECHECK_TARGET", "RECHECK_LIMIT")
        self.assertEqual([render(job["steps"][-1]["env"][k], daily("3")) for k in keys], ["1", "전체", "3"])
        self.assertEqual([render(job["steps"][-1]["env"][k], by_hand) for k in keys], ["", "근거 없음", "5"])
        self.assertIs(workflow[True]["workflow_dispatch"]["inputs"]["dry_run"]["default"], True)
        self.assertEqual(tuple(workflow[True]["workflow_dispatch"]["inputs"]["target"]["options"]), RU.TARGETS)
        env = workflow["jobs"]["recheck"]["steps"][-1]["env"]
        self.assertEqual([render(env["RECHECK_DRY_RUN"], {"inputs": {"dry_run": v}}) for v in (True, False)], ["1", ""])


class EvaluatorTest(unittest.TestCase):
    def test_unknown_syntax_is_an_error(self) -> None:
        for bad in ("unknown(github.x)", "github.x > 1"):
            with self.assertRaises((ValueError, KeyError)):
                evaluate(bad, {})
        self.assertEqual(evaluate("inputs.a && '1' || ''", {"inputs": {"a": True}}), "1")
        self.assertEqual(evaluate("github.event.issue.number || inputs.n", {"inputs": {"n": "3"}}), "3")


if __name__ == "__main__":
    unittest.main()
