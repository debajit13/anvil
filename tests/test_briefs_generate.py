from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from anvil.briefs import generate, issues, rules
from anvil.briefs.document import parse
from anvil.briefs.issues import IssueRef
from anvil.core.config import RepoConfig, WipConfig
from tests.fakes.gh import FakeGh
from tests.gitrepo import make_clone

REF = IssueRef("owner/sandbox", 1, "SBX")
NOW = datetime(2026, 12, 17, tzinfo=UTC)


def issue(body: str, labels: list[str] | None = None, title: str = "Add multiply to calc"
          ) -> issues.Issue:
    return issues.parse_view(REF, {
        "title": title, "body": body, "state": "OPEN",
        "url": "https://github.com/owner/sandbox/issues/1",
        "labels": [{"name": n} for n in labels or []],
        "comments": [{"author": {"login": "owner"}, "body": "Keep it small.",
                      "createdAt": "2026-12-16T10:00:00Z"}],
        "assignees": [],
    })


@pytest.fixture
def target(tmp_path: Path) -> generate.Target:
    clone = make_clone(tmp_path)
    return generate.Target(name="sandbox", config=RepoConfig(path=str(clone),
                                                             github="owner/sandbox"),
                           branch="SBX-1-add-multiply-to-calc", report=tmp_path / "report.md")


BODY = ("`calc.py` has `add`. See `docs/adr/0001-calc.md` and `old/gone.py`.\n\n"
        "## Acceptance\n- [ ] `calc.multiply(a, b)` returns the product\n- [ ] tests pass\n")


def make(profile: str, target: generate.Target, body: str = BODY,
         labels: list[str] | None = None) -> str:
    return generate.generate(issue(body, labels), profile=profile, target=target,
                             wip=WipConfig(), gh=FakeGh())


def errors_of(text: str) -> list[str]:
    return [f.rule for f in rules.errors(rules.lint(parse(text), now=NOW))]


@pytest.mark.parametrize("profile", generate.PROFILES)
def test_every_profile_generates_a_brief_with_no_lint_error(profile: str,
                                                            target: generate.Target) -> None:
    text = make(profile, target)
    assert errors_of(text) == [], text
    document = parse(text)
    assert document.profile == profile
    assert document.title == "[SBX-1] Add multiply to calc"


def test_a_feature_brief_checks_named_paths_on_the_base(target: generate.Target) -> None:
    document = parse(make("feature", target))
    verify = document.section("verify first")
    assert verify is not None
    assert "`calc.py` is on `origin/main`" in verify.body
    assert "`old/gone.py` is not on `origin/main`" in verify.body
    builds = document.section("builds on")
    assert builds is not None
    assert "`docs/adr/0001-calc.md` (ADR)" in builds.body
    acceptance = document.section("acceptance")
    assert acceptance is not None
    assert acceptance.items == ["`calc.multiply(a, b)` returns the product", "tests pass"]


def test_the_issue_body_is_quoted_so_its_headings_are_not_sections(
        target: generate.Target) -> None:
    document = parse(make("feature", target))
    assert [s.title for s in document.sections].count("Acceptance") == 1
    context = document.section("context")
    assert context is not None
    assert "> ## Acceptance" in context.body
    assert "**owner** (2026-12-16): Keep it small." in context.body


def test_an_issue_without_acceptance_makes_a_brief_the_linter_refuses(
        target: generate.Target) -> None:
    assert "acceptance" in errors_of(make("feature", target, body="Make calc better."))


def test_a_bug_brief_is_reproduction_first(target: generate.Target) -> None:
    text = make("bug", target, labels=["bug"])
    reproduction = parse(text).section("reproduction")
    assert reproduction is not None
    assert "origin/main" in reproduction.body
    assert "STOP" in reproduction.body


def test_a_reading_brief_asks_for_a_report_and_no_code(target: generate.Target) -> None:
    text = make("research", target)
    assert str(target.report) in text
    assert parse(text).section("builds on") is None
    assert "reading-writes-code" not in errors_of(text)


def test_nothing_to_build_on_says_why(target: generate.Target) -> None:
    lonely = generate.generate(issue("Do it.\n- [ ] done", title="Teach zebras quantum"),
                               profile="feature", target=target, wip=WipConfig(), gh=FakeGh())
    builds = parse(lonely).section("builds on")
    assert builds is not None
    assert "looks new because" in builds.body


def test_an_unknown_profile_is_refused(target: generate.Target) -> None:
    with pytest.raises(generate.GenerateError, match="not one of"):
        make("poetry", target)


def test_default_profile_follows_the_bug_label() -> None:
    assert generate.default_profile(issue("x", ["bug"])) == "bug"
    assert generate.default_profile(issue("x")) == "feature"


def test_keywords_skip_short_and_common_words() -> None:
    assert generate.keywords(issue("x", title="Add a multiply function to calc")) == [
        "multiply", "calc"]
