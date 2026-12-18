from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from anvil.core import db, paths
from anvil.events import store
from anvil.events.producers import board, comments, questions, seatcheck
from anvil.fleet import jobs, ledger, seats
from tests.fakes.gh import FakeGh
from tests.fakes.runtime import FakeRuntime

T0 = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
PREFIXES = {"SBX": "owner/sandbox"}


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


def make_seat(conn: sqlite3.Connection, label: str = "w1", **placement: object) -> seats.Seat:
    return seats.create(conn, uuid=f"u-{label}", label=label, workdir="/w", model="m", effort="",
                        brief_path="/b", brief_sha="s", placement=placement)


def events(conn: sqlite3.Connection) -> list[store.Event]:
    return store.listed(conn)


def test_state_flips_become_log_lines_once(conn: sqlite3.Connection) -> None:
    seat = make_seat(conn)
    seats.set_fields(conn, seat.uuid, {"state": "working"}, actor="worker")
    assert board.flips(conn, now=T0) == 2
    assert board.flips(conn, now=T0) == 0
    found = events(conn)
    assert [e.text for e in found] == ["w1: new → dispatched (by anvil)",
                                       "w1: dispatched → working (by worker)"]
    assert {e.verdict for e in found} == {"log"}


def test_ledger_rows_become_log_lines(conn: sqlite3.Connection) -> None:
    ledger.record(conn, ledger.SPAWN_REFUSED, "brief: no acceptance", ticket="SBX-1")
    ledger.record(conn, ledger.SEAT_REAPED, "worktree removed", seat="u-gone")
    assert board.ledger(conn, now=T0) == 2
    found = events(conn)
    assert [(e.kind, e.verdict) for e in found] == [("ledger.spawn.refused", "log"),
                                                    ("seat.reaped", "log")]
    assert found[0].text == "SBX-1: brief: no acceptance"


def question_row(conn: sqlite3.Connection, session: str, tool: str = "AskUserQuestion") -> None:
    payload = {"session_id": session, "tool_name": tool, "tool_use_id": "toolu_1",
               "tool_input": {"questions": [{"question": "Which base branch?", "header": "Base",
                                             "options": [{"label": "main"}, {"label": "dev"}],
                                             "multiSelect": False}]}}
    conn.execute("INSERT INTO hook_events (session_id, event, payload, at) VALUES (?, ?, ?, ?)",
                 (session, "PreToolUse", json.dumps(payload), "2026-12-17T09:00:00.000Z"))


def test_a_question_from_the_hook_wakes_with_its_text_and_options(
        conn: sqlite3.Connection) -> None:
    seat = make_seat(conn)
    question_row(conn, seat.uuid)
    question_row(conn, seat.uuid, tool="Bash")
    question_row(conn, "not-a-seat")
    assert questions.collect(conn, now=T0) == 1
    assert questions.collect(conn, now=T0) == 0
    event = events(conn)[0]
    assert (event.kind, event.verdict) == ("seat.question", "wake")
    assert event.text.startswith("w1 asks: (Base) Which base branch? Options: main / dev.")
    assert "anvil send w1 --force" in event.text


def test_a_worker_silent_for_twenty_minutes_is_broken_once(conn: sqlite3.Connection) -> None:
    seat = make_seat(conn)
    seats.update(conn, seat.uuid, {"state": "working", "live_status": "busy"}, actor="w")
    runtime = FakeRuntime()
    runtime.worker(seat.uuid).moved_at = T0.timestamp()
    assert seatcheck.broken(conn, runtime, now=T0 + timedelta(minutes=19)) == 0
    assert seatcheck.broken(conn, runtime, now=T0 + timedelta(minutes=21)) == 1
    assert seatcheck.broken(conn, runtime, now=T0 + timedelta(minutes=40)) == 0
    runtime.worker(seat.uuid).moved_at = (T0 + timedelta(minutes=41)).timestamp()
    assert seatcheck.broken(conn, runtime, now=T0 + timedelta(minutes=42)) == 0
    assert seatcheck.broken(conn, runtime, now=T0 + timedelta(minutes=62)) == 1


def test_a_pushed_worker_is_never_broken(conn: sqlite3.Connection) -> None:
    seat = make_seat(conn)
    seats.update(conn, seat.uuid, {"state": "pushed", "live_status": "idle"}, actor="w")
    runtime = FakeRuntime()
    runtime.worker(seat.uuid).moved_at = T0.timestamp()
    assert seatcheck.broken(conn, runtime, now=T0 + timedelta(hours=2)) == 0


def test_text_left_in_the_box_for_two_minutes_is_one_digest(conn: sqlite3.Connection) -> None:
    seat = make_seat(conn)
    runtime = FakeRuntime()
    worker = runtime.worker(seat.uuid)
    worker.status, worker.draft = "idle", True
    assert seatcheck.unsent(conn, runtime, now=T0) == 0
    assert seatcheck.unsent(conn, runtime, now=T0 + timedelta(seconds=60)) == 0
    assert seatcheck.unsent(conn, runtime, now=T0 + timedelta(seconds=121)) == 1
    assert seatcheck.unsent(conn, runtime, now=T0 + timedelta(seconds=300)) == 0
    assert events(conn)[0].verdict == "digest"


def issue_reply(*comments_: tuple[str, str, str]) -> dict[str, object]:
    return {"title": "t", "body": "b", "labels": [], "assignees": [], "state": "OPEN",
            "url": "u", "comments": [{"author": {"login": a}, "body": b, "createdAt": at}
                                     for a, b, at in comments_]}


def test_new_issue_comments_on_active_jobs_wake_after_a_baseline(
        conn: sqlite3.Connection) -> None:
    jobs.create_job(conn, label="sbx-1", ticket="SBX-1", brief_sha="s", brief_path="/b")
    gh = FakeGh()
    gh.on("issue", "view", reply=issue_reply(("owner", "old note", "2026-12-17T08:00:00Z")))
    assert comments.collect(conn, gh, PREFIXES, now=T0) == 0
    gh.on("issue", "view", reply=issue_reply(
        ("owner", "old note", "2026-12-17T08:00:00Z"),
        ("owner", "Anvil opened https://x for this issue.", "2026-12-17T09:01:00Z"),
        ("owner", "Please also handle zero.", "2026-12-17T09:02:00Z")))
    assert comments.collect(conn, gh, PREFIXES, now=T0) == 1
    assert comments.collect(conn, gh, PREFIXES, now=T0) == 0
    event = events(conn)[0]
    assert (event.kind, event.verdict) == ("issue.comment", "wake")
    assert event.text == "SBX-1 (sbx-1): @owner commented: Please also handle zero."
