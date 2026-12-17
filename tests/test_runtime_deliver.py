from __future__ import annotations

import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from anvil.core import db, io
from anvil.runtime import deliver, pane, status
from anvil.runtime.status import Verdict
from tests.fakes.clock import FakeClock
from tests.fakes.tmux import FakePane, FakeTmux

SEAT = "seat-1"


class World:
    def __init__(self, tmp_path: Path) -> None:
        self.tmux = FakeTmux()
        self.tmux.new_session(SEAT, "claude", 250, 50)
        self.clock = FakeClock()
        self.conn = db.open_db(tmp_path / "anvil.db")
        db.migrate(self.conn)
        self.tmp = tmp_path
        self.on_sleep: Callable[[float], None] | None = None
        original = self.clock.sleep

        def sleep(seconds: float) -> None:
            original(seconds)
            if self.on_sleep:
                self.on_sleep(self.clock.monotonic())

        self.clock.sleep = sleep

    @property
    def pane(self) -> FakePane:
        return self.tmux.panes[SEAT]

    def verdict(self, target: str) -> Verdict:
        raw = self.tmux.capture(target)
        if raw is None:
            return Verdict("gone", False, "pane")
        return status.idle_verdict(True, [], None, pane.parse(raw))

    def context(self, relay_limit: int = 700) -> deliver.Context:
        return deliver.Context(tmux=self.tmux, verdict_of=self.verdict, clock=self.clock,
                               conn=self.conn, relays_dir=self.tmp / "relays",
                               locks_dir=self.tmp / "locks", relay_limit=relay_limit)

    def message(self, message_id: int) -> sqlite3.Row:
        return self.conn.execute("SELECT * FROM messages WHERE id = ?", (message_id,)).fetchone()


@pytest.fixture
def world(tmp_path: Path) -> World:
    return World(tmp_path)


def test_an_idle_target_gets_escape_text_and_a_separate_enter(world: World) -> None:
    result = deliver.deliver(world.context(), SEAT, "hello", "coordinator", "when_idle")
    assert result.outcome == "delivered"
    assert world.pane.submitted == ["[from coordinator] hello"]
    keys = [args[1:] for kind, args in world.tmux.calls if kind in ("send_keys", "send_literal")]
    assert keys == [("Escape",), ("[from coordinator] hello",), ("Enter",)]
    row = world.message(result.message_id)
    assert (row["status"], row["attempts"]) == ("delivered", 1)
    assert row["delivered_at"] is not None


def test_a_busy_target_is_waited_for_then_typed(world: World) -> None:
    world.pane.busy = True
    started = world.clock.monotonic()

    def finish_turn(now: float) -> None:
        if now - started >= 10:
            world.pane.busy = False

    world.on_sleep = finish_turn
    result = deliver.deliver(world.context(), SEAT, "after the turn", None, "when_idle",
                             timeout=60)
    assert result.outcome == "delivered"
    assert world.clock.monotonic() - started >= 10
    assert world.pane.submitted == ["after the turn"]


def test_a_target_that_stays_busy_gets_the_message_held(world: World) -> None:
    world.pane.busy = True
    result = deliver.deliver(world.context(), SEAT, "later", None, "when_idle", timeout=5)
    assert result.outcome == "held"
    assert "busy" in result.detail
    row = world.message(result.message_id)
    assert row["status"] == "held"
    assert row["expires_at"] is not None
    assert world.tmux.typed_lines(SEAT) == []


def test_a_held_message_is_delivered_at_the_next_idle_prompt(world: World) -> None:
    world.pane.busy = True
    held = deliver.deliver(world.context(), SEAT, "queued", None, "when_idle", timeout=1)
    assert deliver.flush_held(world.context()) == []
    world.pane.busy = False
    flushed = deliver.flush_held(world.context())
    assert [d.outcome for d in flushed] == ["delivered"]
    assert world.message(held.message_id)["status"] == "delivered"
    assert world.pane.submitted == ["queued"]


def test_held_messages_go_oldest_first_one_per_idle_prompt(world: World) -> None:
    for text in ("first", "second"):
        deliver.deliver(world.context(), SEAT, text, None, "hold")

    def go_busy(found: FakePane, _text: str) -> None:
        found.busy = True

    world.pane.on_submit = go_busy
    deliver.flush_held(world.context())
    assert world.pane.submitted == ["first"]
    world.pane.busy = False
    deliver.flush_held(world.context())
    assert world.pane.submitted == ["first", "second"]


def test_an_expired_held_message_is_not_typed(world: World) -> None:
    held = deliver.deliver(world.context(), SEAT, "stale", None, "hold")
    world.clock.advance(3601)
    flushed = deliver.flush_held(world.context())
    assert [d.detail for d in flushed] == ["expired"]
    assert world.message(held.message_id)["status"] == "expired"
    assert world.pane.submitted == []


def test_force_refuses_to_type_over_a_draft(world: World) -> None:
    world.pane.box = "the owner is typing"
    result = deliver.deliver(world.context(), SEAT, "push", None, "force")
    assert result.outcome == "refused"
    assert world.pane.box == "the owner is typing"
    assert world.tmux.typed_lines(SEAT) == []


def test_when_idle_waits_out_a_draft_and_then_holds(world: World) -> None:
    world.pane.box = "draft"
    result = deliver.deliver(world.context(), SEAT, "x", None, "when_idle", timeout=3)
    assert result.outcome == "held"
    assert "draft" in result.detail
    assert world.pane.box == "draft"


def test_a_dim_suggestion_is_typed_over(world: World) -> None:
    world.pane.box, world.pane.box_dim = "Try something", True
    result = deliver.deliver(world.context(), SEAT, "real text", None, "when_idle")
    assert result.outcome == "delivered"
    assert world.pane.submitted == ["real text"]


def test_a_long_message_goes_through_a_relay_file(world: World) -> None:
    body = "x" * 3000 + "\nend"
    result = deliver.deliver(world.context(), SEAT, body, "coordinator", "when_idle")
    assert result.outcome == "delivered"
    assert result.relay_path is not None
    assert result.relay_path.read_text() == body + "\n"
    typed = world.pane.submitted[0]
    assert typed.startswith("[from coordinator] Read ")
    assert str(result.relay_path) in typed
    assert len(typed.encode()) < 700


def test_a_short_multi_line_message_also_uses_a_relay(world: World) -> None:
    result = deliver.deliver(world.context(), SEAT, "one\ntwo", None, "when_idle")
    assert result.relay_path is not None


def test_a_swallowed_enter_is_pressed_again(world: World) -> None:
    world.pane.swallow_enters = 1
    result = deliver.deliver(world.context(), SEAT, "retry me", None, "when_idle")
    assert result.outcome == "delivered"
    assert world.pane.submitted == ["retry me"]
    enters = [a for k, a in world.tmux.calls if k == "send_keys" and a[1:] == ("Enter",)]
    assert len(enters) == 2


def test_a_lost_head_is_cleared_and_retyped_once(world: World) -> None:
    world.pane.eat_head = 3
    world.pane.swallow_enters = 1
    result = deliver.deliver(world.context(), SEAT, "important words", None, "when_idle")
    assert result.outcome == "delivered"
    assert world.pane.submitted == ["important words"]
    assert world.tmux.typed_lines(SEAT) == ["important words", "important words"]


def test_text_that_never_leaves_the_box_fails(world: World) -> None:
    world.pane.swallow_enters = 99
    result = deliver.deliver(world.context(), SEAT, "stuck", None, "when_idle")
    assert result.outcome == "failed"
    assert world.message(result.message_id)["status"] == "failed"


def test_a_gone_target_fails_at_once(world: World) -> None:
    world.tmux.kill_session(SEAT)
    result = deliver.deliver(world.context(), SEAT, "hi", None, "when_idle")
    assert (result.outcome, result.detail) == ("failed", "the session is gone")


def test_a_second_typist_waits_for_the_typing_lock(world: World) -> None:
    with io.file_lock(world.tmp / "locks" / f"typing-{SEAT}.lock"):
        result = deliver.deliver(world.context(), SEAT, "blocked", None, "when_idle", timeout=2)
    assert result.outcome == "held"
    assert "another message" in result.detail


def test_compose_keeps_short_text_inline(tmp_path: Path) -> None:
    composed = deliver.compose("hi", "w1", SEAT, relays_dir=tmp_path, relay_limit=700, now_ms=1)
    assert (composed.line, composed.relay_path) == ("[from w1] hi", None)
