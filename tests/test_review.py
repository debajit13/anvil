from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from anvil.core import db, paths
from anvil.core.config import Config, RepoConfig, ReviewConfig
from anvil.core.proc import Result
from anvil.daemon import reviews as launcher
from anvil.events import store as events
from anvil.github.facts import Issue, PullFacts
from anvil.github.gh import GhRunner
from anvil.review import diffmap, post, prompt
from anvil.review import parse as answers
from anvil.review import run as review_run
from anvil.review import store as reviews
from anvil.runtime import print_call
from anvil.runtime.print_call import PrintResult, PrintSpec
from tests.fakes.gh import FakeGh
from tests.pullfacts import HEAD, pull

FIXTURES = Path(__file__).parent / "fixtures" / "review"
DIFF = (FIXTURES / "calc.diff").read_text()
URL = "https://github.com/owner/sandbox/pull/7"
REVIEWS_PATH = "repos/owner/sandbox/pulls/7/reviews"
STATUS_PATH = f"repos/owner/sandbox/statuses/{HEAD}"
ISSUE = Issue(3, "Add a divide function to calc",
              "## Acceptance\n- [ ] divide(a, b) returns a / b\n- [ ] b == 0 is handled\n")
GOOD: dict[str, object] = {
    "verdict": "pass", "summary": "Divide is right and tested.", "findings": [],
    "acceptance": [{"line": "divide(a, b) returns a / b", "met": True, "evidence": "calc.py"}]}


def facts() -> PullFacts:
    return pull(url=URL, repo="owner/sandbox", issues=(ISSUE,))


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    connection = db.open_db()
    db.migrate(connection)
    yield connection
    connection.close()


def test_a_good_answer_parses() -> None:
    answer = answers.parse(json.dumps(GOOD))
    assert answer.verdict == "pass"
    assert answer.acceptance[0].met


def test_a_fenced_answer_with_prose_around_it_parses() -> None:
    text = "Here is my review:\n```json\n" + json.dumps(GOOD) + "\n```\nThanks."
    assert answers.parse(text).summary == "Divide is right and tested."


@pytest.mark.parametrize("text", [
    "",
    "I looked and it seems fine.",
    '{"verdict": "pass", "summary": "x", "findings": [',
    json.dumps({**GOOD, "verdict": "approve"}),
    json.dumps({**GOOD, "summary": ""}),
    json.dumps({**GOOD, "findings": [{"severity": "major", "path": "a", "claim": "b"}]}),
    json.dumps({**GOOD, "acceptance": [{"line": "x"}]}),
])
def test_bad_or_truncated_answers_are_refused(text: str) -> None:
    with pytest.raises(answers.ParseError):
        answers.parse(text)


def test_the_verdict_follows_the_findings_not_the_claim() -> None:
    blocked = {**GOOD, "findings": [{"severity": "should", "path": "calc.py", "line": 9,
                                     "claim": "no test for zero", "fix": "add one"}]}
    assert answers.parse(json.dumps(blocked)).verdict == "changes"
    unmet = {**GOOD, "acceptance": [{"line": "b == 0", "met": False, "evidence": ""}]}
    assert answers.parse(json.dumps(unmet)).verdict == "changes"
    nits = {**GOOD, "verdict": "changes",
            "findings": [{"severity": "nit", "path": "calc.py", "line": 8, "claim": "name"}]}
    assert answers.parse(json.dumps(nits)).verdict == "pass"


def test_new_side_lines_follow_the_hunks() -> None:
    lines = diffmap.new_side_lines(DIFF)
    assert {8, 9, 10, 11, 12} <= lines["calc.py"]
    assert 100 not in lines["calc.py"]


def golden(name: str, text: str) -> str:
    path = FIXTURES / name
    if not path.exists():
        path.write_text(text)
    return path.read_text()


def test_the_prompt_matches_its_golden_file() -> None:
    built = prompt.build(prompt.Inputs(facts(), DIFF, ("python3 -m pytest -q",)), 60_000)
    assert built.text == golden("prompt-round1.txt", built.text)
    assert built.generated == ("uv.lock",)
    assert "revision = 2" not in built.text
    assert not built.trimmed


def test_round_two_carries_the_findings_and_replies() -> None:
    previous = prompt.Previous(1, '[{"claim": "no zero test"}]', ("calc.py:9 resolved: added",))
    built = prompt.build(prompt.Inputs(facts(), DIFF, previous=previous), 60_000)
    assert built.text == golden("prompt-round2.txt", built.text)
    assert "no zero test" in built.text


def test_the_prompt_is_capped() -> None:
    big = DIFF + "".join(f"diff --git a/f{i}.py b/f{i}.py\n+x = {i}\n" for i in range(4000))
    built = prompt.build(prompt.Inputs(facts(), big), 3_000)
    assert built.trimmed
    assert built.tokens <= 3_100
    assert "diff trimmed to fit" in built.text


def answer_with(*findings: dict[str, object]) -> answers.Answer:
    return answers.parse(json.dumps({**GOOD, "findings": list(findings)}))


def posting_gh() -> FakeGh:
    gh = FakeGh()
    gh.on("api", "-X", "POST", REVIEWS_PATH, reply={"node_id": "PRR_1"})
    gh.on("api", "-X", "POST", STATUS_PATH, reply={"node_id": "SC_1"})
    return gh


def test_a_finding_outside_the_diff_goes_into_the_summary_and_the_review_posts() -> None:
    gh = posting_gh()
    answer = answer_with(
        {"severity": "blocker", "path": "calc.py", "line": 10, "claim": "message unclear"},
        {"severity": "should", "path": "README.md", "line": 3, "claim": "document divide"})
    posted = post.publish(gh, facts(), answer, DIFF, 1)
    assert (posted.review_id, posted.status_id) == ("PRR_1", "SC_1")
    assert (posted.inline, posted.folded) == (1, 1)
    payload = json.loads(gh.inputs[0] or "{}")
    assert [c["path"] for c in payload["comments"]] == ["calc.py"]
    assert payload["comments"][0]["side"] == "RIGHT"
    assert post.FINDING_MARK in payload["comments"][0]["body"]
    assert "README.md:3: document divide" in payload["body"]
    assert payload["body"].startswith(f"<!-- anvil-review head={HEAD} round=1 -->")
    status = gh.calls[-1]
    assert "state=failure" in status
    assert "context=anvil/claude-review" in status


class RejectFirst(FakeGh):
    def __init__(self) -> None:
        super().__init__()
        self.review_posts = 0

    def run(self, args: list[str], stdin: str | None = None) -> Result:
        if REVIEWS_PATH in args:
            self.calls.append(args)
            self.inputs.append(stdin)
            self.review_posts += 1
            if self.review_posts == 1:
                return Result(("gh",), 1, "", "HTTP 422: Line could not be resolved", 0.0)
            return Result(("gh",), 0, '{"node_id": "PRR_2"}', "", 0.0)
        return super().run(args, stdin)


def test_a_422_is_retried_once_with_every_finding_in_the_summary() -> None:
    gh = RejectFirst()
    answer = answer_with({"severity": "blocker", "path": "calc.py", "line": 10, "claim": "x"})
    assert post.post_review(gh, facts(), answer, DIFF, 1) == ("PRR_2", 0, 1)
    assert json.loads(gh.inputs[1] or "{}")["comments"] == []


def test_the_print_call_is_lean_and_read_only() -> None:
    spec = PrintSpec(claude_bin="claude", model="m", prompt="p", cwd=Path("/tmp"), timeout=5,
                     effort="high", max_turns=40, read_only_tools=True)
    args = print_call.argv(spec)
    for flag in ("--safe-mode", "--strict-mcp-config", "--disable-slash-commands",
                 "--no-session-persistence"):
        assert flag in args
    assert args[args.index("--tools") + 1] == "Read,Grep,Glob,Bash"
    assert args[args.index("--permission-mode") + 1] == "dontAsk"
    assert args[args.index("--max-turns") + 1] == "40"
    cleaned = print_call.environment(spec, {"ANVIL_SEAT": "x", "TMUX": "y", "HOME": "/h"})
    assert cleaned == {"HOME": "/h"}


def test_the_print_result_is_read_from_the_envelope() -> None:
    envelope: dict[str, object] = {
        "type": "result", "subtype": "success", "is_error": False, "result": "{}",
        "num_turns": 3, "total_cost_usd": 0.02,
        "usage": {"input_tokens": 100, "output_tokens": 50, "cache_read_input_tokens": 1000}}
    parsed = print_call.parse(Result(("claude",), 0, json.dumps(envelope), "", 1.0))
    assert (parsed.ok, parsed.tokens, parsed.turns) == (True, 1150, 3)
    capped = {**envelope, "subtype": "error_max_turns", "is_error": True,
              "errors": ["Reached maximum number of turns (40)"]}
    failed = print_call.parse(Result(("claude",), 1, json.dumps(capped), "", 1.0))
    assert not failed.ok
    assert "maximum number of turns" in failed.error


class Run:
    def __init__(self, answer: str | None) -> None:
        self.gh = FakeGh()
        self.gh.on("api", "-X", "POST", REVIEWS_PATH, reply={"node_id": "PRR_9"})
        self.gh.on("api", "-X", "POST", STATUS_PATH, reply={"node_id": "SC_9"})
        self.config = Config(repos={"sandbox": RepoConfig(path="/r", github="owner/sandbox",
                                                          conventions=["pytest"])},
                             review=ReviewConfig(daily_budget=10_000))
        self.prompts: list[str] = []
        self.answer = answer

    def call(self, spec: PrintSpec) -> PrintResult:
        self.prompts.append(spec.prompt)
        assert spec.read_only_tools
        if self.answer is None:
            return PrintResult(False, "", 500, 0.01, error="error_max_turns")
        return PrintResult(True, self.answer, 2_000, 0.05)

    def deps(self, conn: sqlite3.Connection) -> review_run.Deps:
        def read(_gh: GhRunner, _url: str) -> PullFacts:
            return facts()

        def checkout(_repo: Path, _facts: PullFacts, _where: Path) -> str:
            return DIFF

        return review_run.Deps(conn, self.gh, self.config, call=self.call, read=read,
                               checkout=checkout)


def test_a_review_run_posts_and_records_the_status_id(conn: sqlite3.Connection) -> None:
    run = Run(json.dumps(GOOD))
    row = reviews.queue(conn, URL, HEAD)
    assert review_run.run_one(run.deps(conn), row.id).verdict == "pass"
    done = reviews.get(conn, row.id)
    assert (done.verdict, done.status_id, done.review_id) == ("pass", "SC_9", "PRR_9")
    assert done.tokens == 2_000
    assert reviews.passed_status_ids(conn, URL, HEAD) == frozenset({"SC_9"})
    assert "Add a divide function to calc" in run.prompts[0]


def test_a_failed_review_is_retried_once_then_wakes_the_coordinator(
        conn: sqlite3.Connection) -> None:
    run = Run(None)
    row = reviews.queue(conn, URL, HEAD)
    assert review_run.run_one(run.deps(conn), row.id).verdict == "queued"
    assert review_run.run_one(run.deps(conn), row.id).verdict == "error"
    assert reviews.get(conn, row.id).verdict == "error"
    assert reviews.passed_status_ids(conn, URL, HEAD) == frozenset()
    errors = [e for e in events.listed(conn) if e.kind == "review.error"]
    assert errors
    assert errors[0].verdict == "wake"
    assert any("state=error" in c for c in run.gh.calls)


def test_bad_json_never_counts_as_a_pass(conn: sqlite3.Connection) -> None:
    run = Run("looks good to me!")
    row = reviews.queue(conn, URL, HEAD)
    review_run.run_one(run.deps(conn), row.id)
    review_run.run_one(run.deps(conn), row.id)
    assert reviews.get(conn, row.id).verdict == "error"


def test_a_spent_budget_makes_the_review_wait(conn: sqlite3.Connection) -> None:
    run = Run(json.dumps(GOOD))
    first = reviews.queue(conn, URL, "c" * 40)
    reviews.mark(conn, first.id, verdict="pass", tokens=20_000,
                 ended_at="2999-01-01T00:00:00.000Z")
    row = reviews.queue(conn, URL, HEAD)
    assert review_run.run_one(run.deps(conn), row.id).verdict == "waiting"
    assert any("state=pending" in c for c in run.gh.calls)


def test_the_launcher_runs_one_review_at_a_time_and_requeues_a_lost_one(
        conn: sqlite3.Connection) -> None:
    started: list[int] = []

    def start(review_id: int) -> int:
        started.append(review_id)
        return 4242

    first = reviews.queue(conn, URL, HEAD)
    second = reviews.queue(conn, URL, "d" * 40)
    assert launcher.tick(conn, start=start, is_alive=lambda _pid: True) == first.id
    assert launcher.tick(conn, start=start, is_alive=lambda _pid: True) is None
    reviews.mark(conn, first.id, attempts=1)
    assert launcher.tick(conn, start=start, is_alive=lambda _pid: False) == first.id
    assert started == [first.id, first.id]
    assert reviews.get(conn, second.id).verdict == "queued"


def test_the_marker_names_head_and_round() -> None:
    assert post.marker(HEAD, 2) == f"<!-- anvil-review head={HEAD} round=2 -->"
