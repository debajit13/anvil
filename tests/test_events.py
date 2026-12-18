from __future__ import annotations

import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from anvil.core import db, paths
from anvil.events import store, wait, wake
from anvil.events.redact import MASK, redact
from anvil.events.wake import Rule
from tests.fakes.clock import FakeClock

T0 = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


def at(seconds: float) -> datetime:
    return T0 + timedelta(seconds=seconds)


@pytest.mark.parametrize(("kind", "verdict"), [
    ("seat.turn", "wake"), ("seat.question", "wake"), ("seat.waiting", "wake"),
    ("seat.gone", "wake"), ("seat.broken", "wake"), ("seat.api_error", "wake"),
    ("seat.limit", "wake"), ("issue.comment", "wake"), ("loop.failing", "wake"),
    ("seat.state", "log"), ("seat.dispatched", "log"), ("seat.reaped", "log"),
    ("seat.continued", "log"), ("daemon.started", "log"), ("loop.recovered", "log"),
    ("seat.waiting.reminder", "digest"), ("seat.unsent", "digest"),
    ("something.new", "wake"),
])
def test_the_wake_table(kind: str, verdict: str) -> None:
    assert wake.verdict_for("anvild", kind, "text") == verdict


def test_the_first_matching_rule_wins_and_can_match_text() -> None:
    rules = (Rule("log", kind="note", text=re.compile("fyi")), Rule("digest", kind="note"))
    assert wake.verdict_for("cli", "note", "fyi: nothing", rules) == "log"
    assert wake.verdict_for("cli", "note", "please look", rules) == "digest"
    assert wake.verdict_for("cli", "other", "x", rules) == "wake"


def test_a_repeat_within_ten_minutes_is_one_row(conn: sqlite3.Connection) -> None:
    first = store.add(conn, "anvild", "seat.gone", "w1", "w1 is gone", now=at(0))
    again = store.add(conn, "anvild", "seat.gone", "w1", "w1 is gone", now=at(300))
    later = store.add(conn, "anvild", "seat.gone", "w1", "w1 is gone", now=at(301 + 600))
    assert first.new
    assert not again.new
    assert again.event.id == first.event.id
    assert again.event.repeats == 1
    assert later.new


def test_event_text_is_redacted_and_flattened(conn: sqlite3.Connection) -> None:
    token = "ghp_" + "a" * 36
    added = store.add(conn, "cli", "note", "k", f"pushed with {token}\nand more", now=at(0))
    assert token not in added.event.text
    assert added.event.text == f"pushed with {MASK} and more"


def test_redaction_keeps_the_name_of_a_secret_assignment() -> None:
    assert redact("password=hunter22 ok") == f"password={MASK} ok"
    assert redact("nothing secret here") == "nothing secret here"


def test_a_batch_takes_wakes_skips_logs_and_holds_fresh_digests(
        conn: sqlite3.Connection) -> None:
    store.add(conn, "anvild", "seat.state", "w1", "working → pushed", now=at(0))
    store.add(conn, "anvild", "seat.unsent", "w1", "text in the box", now=at(0))
    assert wait.next_batch(conn, "coordinator", now=at(5)) is None
    store.add(conn, "anvild", "seat.turn", "w1", "w1 finished", now=at(10))
    batch = wait.next_batch(conn, "coordinator", now=at(11))
    assert batch is not None
    assert [e.kind for e in batch.events] == ["seat.turn"]
    assert batch.render().splitlines()[0] == f"BATCH_ID={batch.id}"


def test_a_digest_row_older_than_25_minutes_is_printed_raw(conn: sqlite3.Connection) -> None:
    store.add(conn, "anvild", "seat.unsent", "w1", "text in the box", now=at(0))
    assert wait.next_batch(conn, "coordinator", now=at(24 * 60)) is None
    batch = wait.next_batch(conn, "coordinator", now=at(25 * 60))
    assert batch is not None
    assert [e.kind for e in batch.events] == ["seat.unsent"]


def test_an_unacked_batch_is_printed_again_until_acked(conn: sqlite3.Connection) -> None:
    store.add(conn, "anvild", "seat.turn", "w1", "w1 finished", now=at(0))
    first = wait.next_batch(conn, "coordinator", now=at(1))
    store.add(conn, "anvild", "seat.turn", "w2", "w2 finished", now=at(2))
    again = wait.next_batch(conn, "coordinator", now=at(3))
    assert first is not None
    assert again is not None
    assert again.id == first.id
    assert again.again
    assert wait.ack(conn, first.id, now=at(4)) == 1
    following = wait.next_batch(conn, "coordinator", now=at(5))
    assert following is not None
    assert [e.key for e in following.events] == ["w2"]


def test_acking_an_unknown_batch_is_refused(conn: sqlite3.Connection) -> None:
    with pytest.raises(wait.UnknownBatch):
        wait.ack(conn, "b0-0000")


def test_wait_polls_until_a_wake_row_arrives(conn: sqlite3.Connection) -> None:
    clock = FakeClock(T0)

    def arrive_on_third_sleep(seconds: float) -> None:
        FakeClock.sleep(clock, seconds)
        if len(clock.sleeps) == 3:
            store.add(conn, "anvild", "seat.gone", "w1", "gone", now=clock.now())

    clock.sleep = arrive_on_third_sleep  # type: ignore[method-assign]
    batch = wait.wait(conn, "coordinator", clock, poll=2.0)
    assert batch is not None
    assert clock.sleeps == [2.0, 2.0, 2.0]


def test_wait_gives_up_at_its_timeout(conn: sqlite3.Connection) -> None:
    assert wait.wait(conn, "coordinator", FakeClock(T0), poll=2.0, timeout=5) is None


def test_replay_returns_lines_printed_and_acked_in_the_last_two_minutes(
        conn: sqlite3.Connection) -> None:
    store.add(conn, "anvild", "seat.turn", "old", "long ago", now=at(0))
    old = wait.next_batch(conn, "coordinator", now=at(0))
    assert old is not None
    wait.mark_printed(conn, old, now=at(0))
    wait.ack(conn, old.id, now=at(1))
    store.add(conn, "anvild", "seat.turn", "new", "just now", now=at(500))
    new = wait.next_batch(conn, "coordinator", now=at(500))
    assert new is not None
    wait.mark_printed(conn, new, now=at(500))
    wait.ack(conn, new.id, now=at(501))
    assert [e.key for e in wait.replay(conn, "coordinator", now=at(560))] == ["new"]


def test_replay_leaves_out_the_old_coordinator_s_context_warning(
        conn: sqlite3.Connection) -> None:
    store.add(conn, "context", "coord.context", "old-coord", "restart now", now=at(500))
    store.add(conn, "anvild", "seat.turn", "sbx-1", "a turn ended", now=at(500))
    batch = wait.next_batch(conn, "coordinator", now=at(500))
    assert batch is not None
    wait.mark_printed(conn, batch, now=at(500), coord="old-coord")
    wait.ack(conn, batch.id, now=at(501))
    replayed = wait.replay(conn, "coordinator", now=at(560), coord="new-coord")
    assert [e.kind for e in replayed] == ["seat.turn"]


def test_replay_leaves_out_what_this_coordinator_was_printed_itself(
        conn: sqlite3.Connection) -> None:
    store.add(conn, "anvild", "seat.turn", "theirs", "for the old one", now=at(500))
    theirs = wait.next_batch(conn, "coordinator", now=at(500))
    assert theirs is not None
    wait.mark_printed(conn, theirs, now=at(500), coord="old-coord")
    wait.ack(conn, theirs.id, now=at(501))
    store.add(conn, "anvild", "seat.turn", "mine", "already handled", now=at(510))
    mine = wait.next_batch(conn, "coordinator", now=at(510))
    assert mine is not None
    wait.mark_printed(conn, mine, now=at(510), coord="new-coord")
    wait.ack(conn, mine.id, now=at(511))
    replayed = wait.replay(conn, "coordinator", now=at(560), coord="new-coord")
    assert [e.key for e in replayed] == ["theirs"]


def add_coordinator(conn: sqlite3.Connection, uuid: str) -> None:
    conn.execute("INSERT INTO coordinators (uuid, tmux_session, started_at) VALUES (?, ?, ?)",
                 (uuid, "anvil-coord", "2026-12-17T09:00:00.000Z"))


def test_a_second_waiter_is_refused_while_the_first_lives(conn: sqlite3.Connection) -> None:
    wait.claim(conn, "coordinator", 100, coord=None, alive=lambda _pid: True)
    with pytest.raises(wait.WaitRefused, match="pid 100"):
        wait.claim(conn, "coordinator", 200, coord=None, alive=lambda _pid: True)
    assert wait.claim(conn, "coordinator", 200, coord=None,
                      alive=lambda _pid: False).retired is None


def test_a_newer_coordinator_takes_the_wait_and_names_the_old_one(
        conn: sqlite3.Connection) -> None:
    add_coordinator(conn, "old")
    add_coordinator(conn, "new")
    wait.claim(conn, "coordinator", 100, coord="old", alive=lambda _pid: True)
    taken = wait.claim(conn, "coordinator", 200, coord="new", alive=lambda _pid: True)
    assert taken.retired == "old"
    with pytest.raises(wait.WaitRefused):
        wait.claim(conn, "coordinator", 300, coord="old", alive=lambda _pid: True)


def test_release_only_drops_its_own_claim(conn: sqlite3.Connection) -> None:
    wait.claim(conn, "coordinator", 100, coord=None, alive=lambda _pid: True)
    wait.release(conn, "coordinator", 999)
    with pytest.raises(wait.WaitRefused):
        wait.claim(conn, "coordinator", 200, coord=None, alive=lambda _pid: True)
    wait.release(conn, "coordinator", 100)
    wait.claim(conn, "coordinator", 200, coord=None, alive=lambda _pid: True)


def test_listed_filters_by_time_verdict_and_kind(conn: sqlite3.Connection) -> None:
    store.add(conn, "anvild", "seat.state", "w1", "a", now=at(0))
    store.add(conn, "anvild", "seat.turn", "w1", "b", now=at(100))
    store.add(conn, "anvild", "issue.comment", "SBX-1", "c", now=at(200))
    assert [e.text for e in store.listed(conn, since=at(50))] == ["b", "c"]
    assert [e.text for e in store.listed(conn, verdicts=("log",))] == ["a"]
    assert [e.text for e in store.listed(conn, kind="seat.*")] == ["a", "b"]
