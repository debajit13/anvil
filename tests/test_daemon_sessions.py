from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from anvil.core import db, paths
from anvil.daemon import sessions
from anvil.events import store
from anvil.fleet import seats
from anvil.runtime.transcript import ApiStop
from tests.fakes.runtime import FakeRuntime

T0 = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


@pytest.fixture
def runtime() -> FakeRuntime:
    return FakeRuntime()


def make_seat(conn: sqlite3.Connection, label: str = "w1") -> seats.Seat:
    return seats.create(conn, uuid=f"u-{label}", label=label, workdir="/w", model="m", effort="",
                        brief_path="/b", brief_sha="s")


def run(conn: sqlite3.Connection, runtime: FakeRuntime, ticks: int = 1,
        start: float = 0) -> list[str]:
    found: list[str] = []
    for n in range(ticks):
        found += sessions.tick(conn, runtime, now=T0 + timedelta(seconds=start + 5 * n)).events
    return found


def kinds(conn: sqlite3.Connection) -> list[str]:
    return [e.kind for e in store.listed(conn)]


def test_a_finished_turn_is_one_wake_with_the_last_words(conn: sqlite3.Connection,
                                                         runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    worker = runtime.worker(seat.uuid)
    worker.status, worker.count, worker.done = "idle", 4, True
    worker.words = "All done.\nTASK_COMPLETE"
    assert run(conn, runtime, ticks=1) == []
    assert run(conn, runtime, ticks=3, start=5) == [f"seat.turn {seat.uuid}:4"]
    event = store.listed(conn)[0]
    assert event.verdict == "wake"
    assert event.text.startswith("w1 [done] finished: All done.")
    assert seats.get(conn, seat.uuid).notified_count == 4


def test_a_turn_that_ends_without_the_sentinel_says_so(conn: sqlite3.Connection,
                                                       runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    seats.update(conn, seat.uuid, {"state": "blocked", "note": "which base?"}, actor="w")
    worker = runtime.worker(seat.uuid)
    worker.status, worker.count, worker.words = "idle", 2, "Which base branch should I use?"
    run(conn, runtime, ticks=2)
    assert store.listed(conn)[0].text == ("w1 [blocked: which base?] ended its turn: Which base "
                                          "branch should I use?")


def test_no_new_messages_means_no_turn_event(conn: sqlite3.Connection,
                                             runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    worker = runtime.worker(seat.uuid)
    worker.status, worker.count = "idle", 3
    run(conn, runtime, ticks=2)
    worker.status = "busy"
    run(conn, runtime, ticks=1, start=10)
    worker.status = "idle"
    run(conn, runtime, ticks=4, start=15)
    assert kinds(conn).count("seat.turn") == 1


def test_waiting_for_two_ticks_is_one_episode_with_reminders(conn: sqlite3.Connection,
                                                            runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    worker = runtime.worker(seat.uuid)
    worker.status, worker.snippet = "waiting", "Allow this command?"
    assert run(conn, runtime, ticks=1) == []
    assert run(conn, runtime, ticks=1, start=5)[0].startswith("seat.waiting ")
    run(conn, runtime, ticks=10, start=10)
    assert kinds(conn) == ["seat.waiting"]
    run(conn, runtime, ticks=1, start=5 + 15 * 60)
    assert kinds(conn) == ["seat.waiting", "seat.waiting.reminder"]
    assert store.listed(conn)[-1].verdict == "digest"


def test_a_question_already_filed_covers_the_waiting_episode(conn: sqlite3.Connection,
                                                             runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    store.add(conn, "anvild", "seat.question", f"{seat.uuid}:t1", "w1 asks: which?", now=T0)
    runtime.worker(seat.uuid).status = "waiting"
    run(conn, runtime, ticks=3)
    assert kinds(conn) == ["seat.question"]


def test_an_api_error_gets_one_continue_then_a_wake(conn: sqlite3.Connection,
                                                    runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    worker = runtime.worker(seat.uuid)
    worker.status, worker.count = "idle", 1
    worker.stop = ApiStop("error", "r1", "API Error: 529 Overloaded")
    run(conn, runtime, ticks=3)
    assert runtime.typed == [(seat.uuid, "continue", "force")]
    assert kinds(conn) == ["seat.continued"]
    worker.stop = ApiStop("error", "r2", "API Error: 529 Overloaded")
    worker.count = 2
    run(conn, runtime, ticks=3, start=20)
    assert len(runtime.typed) == 1
    assert kinds(conn) == ["seat.continued", "seat.api_error"]
    assert store.listed(conn)[-1].verdict == "wake"


def test_a_good_turn_resets_the_continue_allowance(conn: sqlite3.Connection,
                                                   runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    worker = runtime.worker(seat.uuid)
    worker.status = "idle"
    worker.stop = ApiStop("error", "r1", "oops")
    run(conn, runtime, ticks=1)
    worker.stop = None
    run(conn, runtime, ticks=1, start=5)
    worker.stop = ApiStop("error", "r2", "oops")
    run(conn, runtime, ticks=1, start=10)
    assert len(runtime.typed) == 2


def test_a_usage_limit_wakes_without_a_continue(conn: sqlite3.Connection,
                                                runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    worker = runtime.worker(seat.uuid)
    worker.status = "idle"
    worker.stop = ApiStop("limit", "r1", "You've hit your limit")
    run(conn, runtime, ticks=3)
    assert runtime.typed == []
    assert kinds(conn) == ["seat.limit"]


def test_a_vanished_session_is_told_once(conn: sqlite3.Connection,
                                         runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    runtime.worker(seat.uuid).status = "gone"
    run(conn, runtime, ticks=3)
    assert kinds(conn) == ["seat.gone"]
    assert seats.get(conn, seat.uuid).is_gone


def test_a_merged_seat_closing_its_terminal_is_kept_for_the_record(
        conn: sqlite3.Connection, runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    seats.update(conn, seat.uuid, {"state": "merged"}, actor="anvild")
    runtime.worker(seat.uuid).status = "gone"
    run(conn, runtime, ticks=2)
    gone = [e for e in store.listed(conn) if e.kind == "seat.gone"]
    assert [e.verdict for e in gone] == ["log"]


def test_a_killed_seat_going_away_is_not_news(conn: sqlite3.Connection,
                                              runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    seats.update(conn, seat.uuid, {"paused": 1}, actor="owner")
    runtime.worker(seat.uuid).status = "gone"
    run(conn, runtime, ticks=2)
    assert kinds(conn) == []


def test_every_tick_flushes_held_messages(conn: sqlite3.Connection,
                                          runtime: FakeRuntime) -> None:
    make_seat(conn)
    run(conn, runtime, ticks=3)
    assert runtime.flushes == 3


def test_the_watch_survives_a_restart(conn: sqlite3.Connection, runtime: FakeRuntime) -> None:
    seat = make_seat(conn)
    runtime.worker(seat.uuid).status = "waiting"
    run(conn, runtime, ticks=1)
    restarted = FakeRuntime(workers=runtime.workers)
    run(conn, restarted, ticks=1, start=5)
    assert kinds(conn) == ["seat.waiting"]
