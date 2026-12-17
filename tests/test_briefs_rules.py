from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from anvil.briefs import rules
from anvil.briefs.document import parse
from anvil.briefs.rules import Finding

BRIEFS = Path(__file__).resolve().parent / "fixtures" / "briefs"
NOW = datetime(2026, 12, 17, tzinfo=UTC)


def lint_text(text: str) -> list[Finding]:
    return rules.lint(parse(text), now=NOW)


def lint_file(name: str) -> list[Finding]:
    return lint_text((BRIEFS / name).read_text())


def ids(findings: list[Finding], severity: str | None = None) -> set[str]:
    return {f.rule for f in findings if severity is None or f.severity == severity}


def bug(body: str) -> str:
    return f"---\nprofile: bug\n---\n# Bug\n{body}\n"


def feature(body: str) -> str:
    return f"---\nprofile: feature\n---\n# Feature\n{body}\n"


GOOD_CODE_TAIL = ("\n## Builds on\n- `calc.py`\n\n## Searched\n- git grep\n\n"
                  "## Acceptance\n- [ ] works\n\nYou never merge.\n")


def test_the_good_fixtures_have_no_errors_or_warnings() -> None:
    for name in ("feature-good.md", "bug-good.md", "research-good.md"):
        found = lint_file(name)
        assert ids(found, "error") == set(), (name, found)
        assert ids(found, "warning") == set(), (name, found)


def test_a_research_brief_that_asks_for_code_is_refused() -> None:
    assert "reading-writes-code" in ids(lint_file("research-writes-code.md"), "error")


def test_a_brief_that_grants_a_merge_is_refused() -> None:
    found = lint_file("grants-merge.md")
    assert "merge-contradiction" in ids(found, "error")
    assert "no-merge" in ids(found, "error")


@pytest.mark.parametrize(("text", "fails"), [
    ("# T\n## Acceptance\n- x\nYou do not merge.", False),
    ("# T\n## Acceptance\n- x\nNever merge a pull request.", False),
    ("# T\n## Acceptance\n- x\nMerging is not yours.", False),
    ("# T\n## Acceptance\n- x\nResolve any merge conflicts.", True),
])
def test_no_merge(text: str, fails: bool) -> None:
    assert ("no-merge" in ids(lint_text(text))) is fails


@pytest.mark.parametrize(("text", "fails"), [
    ("Then merge the PR.", True),
    ("Run gh pr merge when green.", True),
    ("You may merge it.", True),
    ("Never merge the PR.", False),
    ("Do not run gh pr merge.", False),
    ("Fix the merge conflict, then push.", False),
    ("It merged yesterday.", False),
])
def test_merge_contradiction(text: str, fails: bool) -> None:
    found = lint_text(f"# T\n## Acceptance\n- x\n{text}\nYou never merge.")
    assert ("merge-contradiction" in ids(found)) is fails


@pytest.mark.parametrize(("body", "fails"), [
    ("## Acceptance\n- [ ] one", False),
    ("## Deliverables\n1. a report", False),
    ("## Scope\n- only calc.py", False),
    ("## Acceptance\nIt should work.", True),
    ("## Notes\n- [ ] one", True),
    ("Nothing here.", True),
])
def test_acceptance(body: str, fails: bool) -> None:
    found = lint_text(f"# T\n{body}\nYou never merge.")
    assert ("acceptance" in ids(found, "error")) is fails


REPRO_OK = ("## Reproduction\n1. On `origin/main` run `pytest tests/test_calc.py`; it fails.\n"
            "2. If it passes, STOP and report.\n")


@pytest.mark.parametrize(("section", "fails"), [
    (REPRO_OK, False),
    ("## Steps to reproduce\n- On origin/main run `make t`. If it passes, stop and report.\n",
     False),
    ("## Reproduction\nIt happens sometimes.\n", True),
    ("## Reproduction\n1. Run `pytest`; it fails.\n", True),
    ("## Reproduction\n1. On `origin/main` run `pytest`; it fails.\n", True),
    ("", True),
])
def test_reproduction(section: str, fails: bool) -> None:
    found = lint_text(bug(section + GOOD_CODE_TAIL))
    assert ("reproduction" in ids(found, "error")) is fails


def test_reproduction_is_only_for_bugs() -> None:
    assert "reproduction" not in ids(lint_text(feature(GOOD_CODE_TAIL)))


@pytest.mark.parametrize(("extra", "fails"), [
    ("Seen in the 2026-12-10 CI run.", False),
    ("Seen in the 2026-10-01 CI run.", True),
    ("Seen last week.", True),
])
def test_evidence_date_without_reproduction_first(extra: str, fails: bool) -> None:
    found = lint_text(bug(f"## Evidence\n{extra}\n" + GOOD_CODE_TAIL))
    assert ("evidence-date" in ids(found, "error")) is fails


def test_reproduction_first_satisfies_evidence_date() -> None:
    assert "evidence-date" not in ids(lint_text(bug(REPRO_OK + GOOD_CODE_TAIL)))


@pytest.mark.parametrize(("body", "missing"), [
    ("## Builds on\n- `calc.py`\n## Searched\n- git grep calc\n", set[str]()),
    ("## Builds on\nNothing: new because no module covers parsing.\n## Searched\n- grep\n",
     set[str]()),
    ("## Builds on\n\n## Searched\n- grep\n", {"builds-on"}),
    ("## Builds on\n- `calc.py`\n", {"reuse-search"}),
    ("", {"builds-on", "reuse-search"}),
])
def test_builds_on_and_reuse_search(body: str, missing: set[str]) -> None:
    found = lint_text(feature(body + "## Acceptance\n- x\nYou never merge."))
    assert ids(found, "error") & {"builds-on", "reuse-search"} == missing


@pytest.mark.parametrize(("body", "warns"), [
    ("## VERIFY FIRST\n- run `pytest -k calc`\n", False),
    ("## Verify first\n- calc.py:12 defines add\n", False),
    ("## VERIFY FIRST\n- look around\n", True),
    ("", True),
])
def test_verify_first_is_a_warning(body: str, warns: bool) -> None:
    found = lint_text(feature(body + GOOD_CODE_TAIL))
    assert ("verify-first" in ids(found, "warning")) is warns
    assert "verify-first" not in ids(found, "error")


@pytest.mark.parametrize(("text", "noted"), [
    ("If it fails, STOP and report.", False),
    ("Stop and ask if unsure.", False),
    ("Keep going.", True),
])
def test_stop_condition_is_info(text: str, noted: bool) -> None:
    found = lint_text(f"# T\n## Acceptance\n- x\n{text}\nYou never merge.")
    assert ("stop-condition" in ids(found, "info")) is noted


@pytest.mark.parametrize(("text", "noted"), [
    ("One open PR, under 30 files and 1,000 lines.", False),
    ("Keep a single pull request below 500 lines.", False),
    ("One open PR.", True),
    ("Small change.", True),
])
def test_wip_limits_is_info_for_pr_profiles(text: str, noted: bool) -> None:
    found = lint_text(feature(GOOD_CODE_TAIL + text))
    assert ("wip-limits" in ids(found, "info")) is noted


def test_reading_profiles_skip_code_rules() -> None:
    found = lint_file("research-good.md")
    assert not ids(found) & {"builds-on", "reuse-search", "verify-first", "wip-limits",
                             "reproduction"}


def test_reading_writes_code_near_miss() -> None:
    text = ("---\nprofile: review\n---\n# Review PR 3\n## Deliverables\n- notes in review.md\n"
            "Do not commit or push anything, and never merge. STOP when done.")
    assert "reading-writes-code" not in ids(lint_text(text))


def test_every_rule_is_registered_with_a_severity() -> None:
    names = {rule.name for rule in rules.RULES}
    assert names == {"no-merge", "merge-contradiction", "acceptance", "reproduction",
                     "evidence-date", "builds-on", "reuse-search", "verify-first",
                     "stop-condition", "wip-limits", "reading-writes-code"}


def test_front_matter_and_sections_parse() -> None:
    document = parse((BRIEFS / "feature-good.md").read_text())
    assert document.front == {"profile": "feature", "role": "mechanical"}
    assert document.profile == "feature"
    assert document.title == "[SBX-1] Add a multiply function to calc"
    assert [s.title for s in document.sections][:3] == ["Context", "VERIFY FIRST", "Builds on"]
    acceptance = document.section("acceptance")
    assert acceptance is not None
    assert len(acceptance.items) == 2


def test_a_brief_without_front_matter_has_no_profile() -> None:
    assert parse("# Just a task\nDo it.").profile is None
