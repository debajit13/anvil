from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest

from anvil.asks import store as asks
from anvil.core import db, paths
from anvil.events import store
from anvil.fleet import jobs, seats
from anvil.handoff import state
from anvil.handoff.state import HandoffError

NOW = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
NOTES = "## In flight\n- sbx-1 is adding multiply\n\n## Next\n- review sbx-1's branch\n"


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


def busy_fleet(conn: sqlite3.Connection) -> None:
    job = jobs.create_job(conn, label="sbx-1", ticket="SBX-1", brief_sha="s", brief_path="/b")
    jobs.add_leg(conn, job.id, repo="sandbox", repo_path="/r", branch="SBX-1-x", base="main",
                 worktree="/w", created_worktree=True)
    seats.create(conn, uuid="u1", label="sbx-1", workdir="/w", model="m", effort="",
                 brief_path="/b", brief_sha="s",
                 placement={"job_id": job.id, "ticket": "SBX-1", "branch": "SBX-1-x"})
    store.add(conn, "anvild", "seat.turn", "u1:3", "sbx-1 [pushed] finished: done", now=NOW)


def test_the_state_carries_board_jobs_holds_events_and_notes(conn: sqlite3.Connection) -> None:
    busy_fleet(conn)
    written = state.write(conn, NOTES, now=NOW)
    text = written.path.read_text()
    assert text.startswith("# Anvil state, written 2026-12-17T10:00:00.000Z")
    assert "| sbx-1 | dispatched | booting | SBX-1 | SBX-1-x |" in text
    assert "- SBX-1 (job" in text
    assert "leg 1 sandbox: branch `SBX-1-x`, PR none (open)" in text
    assert "spawning them again is refused): SBX-1" in text
    assert "seat.turn u1:3: sbx-1 [pushed] finished: done" in text
    assert text.endswith("## Next\n- review sbx-1's branch\n")
    assert state.check(conn) == []


def test_notes_without_a_next_section_are_refused(conn: sqlite3.Connection) -> None:
    with pytest.raises(HandoffError, match="## Next"):
        state.write(conn, "## In flight\n- nothing\n", now=NOW)


def test_long_notes_are_trimmed_to_eight_kilobytes(conn: sqlite3.Connection) -> None:
    busy_fleet(conn)
    notes = "## Next\n" + "- a line of notes that goes on\n" * 600
    written = state.write(conn, notes, now=NOW)
    assert written.size <= state.MAX_BYTES
    assert written.path.read_text().endswith("(trimmed to fit 8 KB)\n")


def test_writing_again_archives_the_previous_state(conn: sqlite3.Connection) -> None:
    state.write(conn, NOTES, now=NOW)
    state.write(conn, NOTES, now=datetime(2026, 12, 17, 11, 0, tzinfo=UTC))
    archived = list((paths.handoff_dir() / "archive").iterdir())
    assert [p.name for p in archived] == ["STATE-2026-12-17T100000.000Z.md"]


def test_check_reports_a_missing_file_and_a_stale_board(conn: sqlite3.Connection) -> None:
    assert "does not exist" in state.check(conn)[0]
    state.write(conn, NOTES, now=NOW)
    seats.create(conn, uuid="u2", label="late", workdir="/w", model="m", effort="",
                 brief_path="/b", brief_sha="s")
    assert any("late" in problem for problem in state.check(conn))


def test_open_asks_are_handed_over(conn: sqlite3.Connection) -> None:
    assert "- Open asks: none" in state.compose(conn, NOTES, now=NOW)
    asks.file(conn, asks.Draft("Divide by zero?", "The issue leaves it open.",
                               ("Raise an error", "Return None"), 1))
    assert "- Open asks: #1 Divide by zero?" in state.compose(conn, NOTES, now=NOW)
