from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from anvil.core import db
from anvil.fleet import seats
from anvil.runtime.status import Verdict


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    connection = db.open_db(tmp_path / "anvil.db")
    db.migrate(connection)
    return connection


def make(conn: sqlite3.Connection, label: str = "w1", uuid: str = "u1") -> seats.Seat:
    return seats.create(conn, uuid=uuid, label=label, workdir="/tmp/x", model="m", effort="low",
                        brief_path="/b", brief_sha="s")


class StubRuntime:
    def __init__(self, verdict: Verdict, done: bool = False, count: int = 0) -> None:
        self.verdict, self.done, self.count = verdict, done, count

    def status(self, uuid: str) -> Verdict:
        return self.verdict

    def declared_done(self, uuid: str) -> bool:
        return self.done

    def assistant_count(self, uuid: str) -> int:
        return self.count

    def transcript_path(self, uuid: str) -> Path:
        return Path("/t") / f"{uuid}.jsonl"


@pytest.mark.parametrize(("current", "changes", "problem"), [
    ({}, {"colour": "red"}, "unknown field colour"),
    ({}, {"state": "merged"}, "state merged comes only from"),
    ({}, {"state": "flying"}, "not a state"),
    ({}, {"state": "pr-open"}, "needs pr_url"),
    ({}, {"state": "blocked"}, "needs note"),
    ({}, {"pr_url": "not a url"}, "pr_url must be"),
])
def test_bad_updates_are_refused(current: dict[str, str], changes: dict[str, str],
                                 problem: str) -> None:
    assert any(problem in p for p in seats.validate_update(current, changes))


@pytest.mark.parametrize("changes", [
    {"state": "working"},
    {"state": "pushed", "branch": "SBX-1-add"},
    {"state": "pr-open", "pr_url": "https://github.com/o/r/pull/3"},
    {"state": "blocked", "note": "which colour?"},
    {"state": "done"},
    {"note": "half way"},
])
def test_good_updates_pass(changes: dict[str, str]) -> None:
    assert seats.validate_update({}, changes) == []


def test_pr_open_may_reuse_a_pr_url_already_on_the_seat() -> None:
    current = {"pr_url": "https://github.com/o/r/pull/3"}
    assert seats.validate_update(current, {"state": "pr-open"}) == []


def test_parse_assignments() -> None:
    assert seats.parse_assignments(["state=blocked", "note=a = b"]) == {
        "state": "blocked", "note": "a = b"}
    with pytest.raises(ValueError, match="key=value"):
        seats.parse_assignments(["state"])


def test_create_then_find_by_label_or_uuid(conn: sqlite3.Connection) -> None:
    made = make(conn)
    assert made.state == "dispatched"
    assert seats.find(conn, "w1") == made
    assert seats.find(conn, "u1") == made
    assert seats.find(conn, "nobody") is None


def test_a_live_label_is_unique(conn: sqlite3.Connection) -> None:
    make(conn)
    with pytest.raises(seats.SeatError, match="already"):
        make(conn, uuid="u2")


@pytest.mark.parametrize("label", ["", "has space", "UPPER", "x" * 41, "-lead"])
def test_a_bad_label_is_refused(conn: sqlite3.Connection, label: str) -> None:
    with pytest.raises(seats.SeatError, match="label"):
        make(conn, label=label)


def test_leaving_blocked_clears_what_the_worker_was_waiting_for(conn: sqlite3.Connection) -> None:
    make(conn)
    seats.update(conn, "u1", {"state": "blocked", "note": "asked the owner"}, actor="worker")
    assert seats.update(conn, "u1", {"state": "working"}, actor="worker").note is None


def test_a_note_given_on_leaving_blocked_is_kept(conn: sqlite3.Connection) -> None:
    make(conn)
    seats.update(conn, "u1", {"state": "blocked", "note": "asked the owner"}, actor="worker")
    moved = seats.update(conn, "u1", {"state": "working", "note": "half way"}, actor="worker")
    assert moved.note == "half way"


def test_update_records_history(conn: sqlite3.Connection) -> None:
    make(conn)
    updated = seats.update(conn, "u1", {"state": "working", "note": "go"}, actor="worker")
    assert (updated.state, updated.note) == ("working", "go")
    rows = conn.execute("SELECT field, old, new, actor FROM seat_history WHERE actor = 'worker' "
                        "ORDER BY rowid").fetchall()
    assert [tuple(r) for r in rows] == [("state", "dispatched", "working", "worker"),
                                       ("note", None, "go", "worker")]


def test_refresh_stamps_completion_and_done(conn: sqlite3.Connection) -> None:
    make(conn)
    seats.update(conn, "u1", {"state": "working"}, actor="worker")
    runtime = StubRuntime(Verdict("idle", False, "hook"), done=True, count=3)
    refreshed = seats.refresh(conn, runtime, seats.get(conn, "u1"))
    assert (refreshed.state, refreshed.live_status, refreshed.live_source) == (
        "done", "idle", "hook")
    assert refreshed.completed_at is not None
    assert refreshed.assistant_count == 3
    assert refreshed.transcript_path == "/t/u1.jsonl"


def test_refresh_keeps_a_pr_state_when_done(conn: sqlite3.Connection) -> None:
    make(conn)
    seats.update(conn, "u1", {"state": "pr-open", "pr_url": "https://github.com/o/r/pull/1"},
                 actor="worker")
    runtime = StubRuntime(Verdict("idle", False, "hook"), done=True)
    assert seats.refresh(conn, runtime, seats.get(conn, "u1")).state == "pr-open"


def test_refresh_does_not_complete_a_busy_seat(conn: sqlite3.Connection) -> None:
    make(conn)
    runtime = StubRuntime(Verdict("busy", False, "hook"), done=True)
    refreshed = seats.refresh(conn, runtime, seats.get(conn, "u1"))
    assert refreshed.completed_at is None


def test_a_gone_seat_frees_its_label(conn: sqlite3.Connection) -> None:
    make(conn)
    seats.refresh(conn, StubRuntime(Verdict("gone", False, "pane")), seats.get(conn, "u1"))
    make(conn, uuid="u2")
    assert seats.find(conn, "w1") is not None
    assert seats.find(conn, "w1").uuid == "u2"  # type: ignore[union-attr]
