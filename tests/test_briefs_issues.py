from __future__ import annotations

import pytest

from anvil.briefs import issues
from anvil.briefs.issues import IssueRef
from tests.fakes.gh import FakeGh

PREFIXES = {"SBX": "owner/sandbox"}
REF = IssueRef("owner/sandbox", 1, "SBX")
VIEW = {
    "title": "Add a multiply function to calc",
    "body": "`calc.py` has `add`.\n\n## Acceptance\n- [ ] `multiply` works\n- [x] tests pass\n",
    "labels": [{"name": "points:1"}, {"name": "enhancement"}],
    "comments": [{"author": {"login": f"u{i}"}, "body": f"c{i}", "createdAt": f"2026-12-0{i}"}
                 for i in range(1, 8)],
    "assignees": [], "state": "OPEN", "url": "https://github.com/owner/sandbox/issues/1",
}


@pytest.mark.parametrize(("text", "expected"), [
    ("SBX-1", IssueRef("owner/sandbox", 1, "SBX")),
    ("sbx-12", IssueRef("owner/sandbox", 12, "SBX")),
    ("owner/sandbox#3", IssueRef("owner/sandbox", 3, "SBX")),
    ("other/repo#4", IssueRef("other/repo", 4, None)),
])
def test_keys(text: str, expected: IssueRef) -> None:
    assert issues.parse_key(text, PREFIXES) == expected


@pytest.mark.parametrize(("text", "problem"), [
    ("ME-1", "no repository for prefix ME"),
    ("SBX1", "expected owner/repo#N"),
    ("#4", "expected owner/repo#N"),
])
def test_bad_keys(text: str, problem: str) -> None:
    with pytest.raises(issues.IssueError, match=problem):
        issues.parse_key(text, PREFIXES)


def test_keys_and_branches() -> None:
    assert REF.key == "SBX-1"
    branch = REF.branch("Add a multiply function to calc!")
    assert branch == "SBX-1-add-a-multiply-function-to-calc"
    plain = IssueRef("other/repo", 4)
    assert (plain.key, plain.branch("Fix it")) == ("other/repo#4", "issue-4-fix-it")
    assert REF.branch("!!!") == "SBX-1"


def test_view_reads_title_labels_newest_comments_and_acceptance() -> None:
    gh = FakeGh()
    gh.on("issue", "view", reply=VIEW)
    issue = issues.view(gh, REF)
    assert issue.title == "Add a multiply function to calc"
    assert issue.points == 1
    assert not issue.is_bug
    assert [c.body for c in issue.comments] == ["c3", "c4", "c5", "c6", "c7"]
    assert issue.acceptance == ["`multiply` works", "tests pass"]
    assert gh.calls[0][:5] == ["issue", "view", "1", "--repo", "owner/sandbox"]


def test_a_gh_failure_is_an_issue_error() -> None:
    gh = FakeGh()
    gh.fail("issue", "view", message="Could not resolve to an issue")
    with pytest.raises(issues.IssueError, match="Could not resolve"):
        issues.view(gh, REF)


@pytest.mark.parametrize(("body", "items"), [
    ("## Acceptance\n- one\n- two\n\n## Notes\n- not this", ["one", "two"]),
    ("### Done when:\n1. built\n2) shipped", ["built", "shipped"]),
    ("Some text\n- a stray item", []),
    ("- [ ] anywhere\n## Other\n- no", ["anywhere"]),
])
def test_acceptance_items(body: str, items: list[str]) -> None:
    assert issues.acceptance_items(body) == items


def test_bug_label() -> None:
    issue = issues.parse_view(REF, {**VIEW, "labels": [{"name": "bug"}]})
    assert issue.is_bug
    assert issue.points is None


def test_open_prs_naming_the_ticket() -> None:
    gh = FakeGh()
    gh.on("pr", "list", reply=[
        {"url": "u1", "title": "[SBX-1] Add multiply", "headRefName": "x", "body": ""},
        {"url": "u2", "title": "Other", "headRefName": "SBX-1-multiply", "body": ""},
        {"url": "u3", "title": "Other", "headRefName": "y", "body": "Closes #1"},
        {"url": "u4", "title": "SBX-10 thing", "headRefName": "SBX-10-thing", "body": "#1"},
    ])
    assert issues.open_prs_naming(gh, REF) == ["u1", "u2", "u3"]


def test_search_open_issues_skips_the_ticket_itself() -> None:
    gh = FakeGh()
    gh.on("issue", "list", reply=[{"number": 1, "title": "self"}, {"number": 7, "title": "x"}])
    assert issues.search_open_issues(gh, "owner/sandbox", ["calc"], exclude=1) == [(7, "x")]
    assert issues.search_open_issues(gh, "owner/sandbox", []) == []


def test_mark_working_makes_the_label_then_assigns_and_labels() -> None:
    gh = FakeGh()
    issues.mark_working(gh, REF)
    assert [c[:3] for c in gh.writes()] == [["label", "create", "anvil:working"],
                                           ["issue", "edit", "1"]]
    assert "--add-assignee" in gh.writes()[1]
