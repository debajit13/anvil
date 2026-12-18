from __future__ import annotations

from pathlib import Path

import pytest

from anvil.briefs import protocols
from anvil.briefs.protocols import Dispatch

GOLDEN = Path(__file__).resolve().parent / "fixtures" / "dispatch"
BRIEF = "# [SBX-1] Add multiply\n\n## Acceptance\n- [ ] multiply works\n\nYou never merge."

CASES: dict[str, Dispatch] = {
    "feature-authorized": Dispatch(
        brief=BRIEF, workdir=Path("/w/sandbox-SBX-1"), key="SBX-1", issue_number=1,
        branch="SBX-1-add-multiply", base="main", behind=0,
        neighbours=("- w2 on `SBX-2-x`: changes `calc.py`",),
        conventions=("Python 3.12, pytest", "Commit messages start with the ticket key"),
        notes="Run tests with `python -m pytest`.", pr_authorized=True, ui_paths=("ui/",)),
    "feature-not-authorized": Dispatch(
        brief=BRIEF, workdir=Path("/w/sandbox-SBX-1"), key="SBX-1", issue_number=1,
        branch="SBX-1-add-multiply", base="main", behind=3,
        pr_body_path=Path("/a/sbx-1/PR.md")),
    "research": Dispatch(
        brief="# Which runner?\n\n## Deliverables\n- report.md", workdir=Path("/a/runner"),
        reading=True, base="main", neighbours=("- w2: changes `x`",), pr_authorized=True),
}


@pytest.mark.parametrize("name", sorted(CASES))
def test_dispatch_matches_its_golden_file(name: str) -> None:
    assert protocols.compose_dispatch(CASES[name]) == (GOLDEN / f"{name}.md").read_text()


def test_blocks_come_in_the_architecture_order() -> None:
    text = protocols.compose_dispatch(CASES["feature-authorized"])
    marks = ["Work in `", "# [SBX-1]", "## Finishing", "## The board", "## Working rules",
             "## Neighbours", "## Repository conventions", "## Repository notes",
             "## Base freshness", "## Review", "## Pull request", "## If your context",
             "## Authority"]
    positions = [text.index(mark) for mark in marks]
    assert positions == sorted(positions)
    assert text.rstrip().endswith("never edit this dispatch or Anvil's own files.")


def test_reading_work_has_no_code_blocks() -> None:
    text = protocols.compose_dispatch(CASES["research"])
    for mark in ("## Neighbours", "## Base freshness", "## Review", "## Pull request"):
        assert mark not in text


def test_an_unauthorized_pr_stops_at_pushed() -> None:
    text = protocols.compose_dispatch(CASES["feature-not-authorized"])
    assert "not authorized to open a pull request" in text
    assert "/a/sbx-1/PR.md" in text
    assert "`Closes #1`" in text
    assert "`## Spec` block" in text
    assert "## Review" not in text
    assert "3 commits behind `origin/main`" in text


def test_notes_and_conventions_are_capped() -> None:
    notes = "\n".join(f"line {n}" for n in range(30))
    block = protocols.repo_block([f"c{n}" for n in range(9)], notes)
    assert block.count("\n- c") == protocols.CONVENTION_LINES
    assert "line 11" in block
    assert "line 12" not in block
    assert len(protocols.trim_notes("x" * 3000).encode()) <= protocols.NOTE_BYTES


def test_the_dispatch_never_asks_for_environment_dumps() -> None:
    for dispatch in CASES.values():
        text = protocols.compose_dispatch(dispatch)
        assert "printenv" not in text
        assert "`env" not in text


def test_missing_lines_are_appended_once() -> None:
    with_line = protocols.ensure_no_merge_line("brief", has_no_merge=False)
    assert with_line.endswith(protocols.NO_MERGE_LINE + "\n")
    assert protocols.ensure_no_merge_line("brief", has_no_merge=True) == "brief"
    assert "under 30 files and 1,000 lines" in protocols.ensure_wip_line("b", False, 30, 1000)
