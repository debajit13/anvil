from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from anvil.core import clock, db, switches
from anvil.core.config import Config, DigestConfig
from anvil.events import digest, replay, store
from anvil.events.replay import Row
from anvil.fleet import seats
from anvil.runtime.print_call import PrintResult, PrintSpec

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


@dataclass
class FakeGate:
    answers: list[PrintResult]
    prompts: list[PrintSpec] = field(default_factory=list[PrintSpec])

    def __call__(self, spec: PrintSpec) -> PrintResult:
        self.prompts.append(spec)
        return self.answers.pop(0)


def said(text: str) -> PrintResult:
    return PrintResult(True, text, 3000, 0.0006)


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv("ANVIL_HOME", str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


def digest_row(conn: sqlite3.Connection, key: str, text: str = "a reminder") -> store.Event:
    return store.add(conn, "test", "seat.waiting.reminder", key, text, now=NOW,
                     verdict="digest").event


def run(conn: sqlite3.Connection, gate: FakeGate, config: Config | None = None,
        now: datetime = NOW) -> digest.Run | None:
    return digest.tick(digest.Deps(conn, config or Config(), call=gate,
                                   journal=lambda: "line one\nline two"), now)


def woken(conn: sqlite3.Connection) -> list[store.Event]:
    return [e for e in store.listed(conn, since=NOW - timedelta(days=1)) if e.verdict == "wake"]


def test_a_quiet_answer_acks_every_row_and_wakes_no_one(conn: sqlite3.Connection) -> None:
    digest_row(conn, "sbx-1")
    digest_row(conn, "sbx-2")
    gate = FakeGate([said('{"quiet": true}')])
    ran = run(conn, gate)
    assert ran is not None
    assert (ran.outcome, ran.rows) == ("quiet", 2)
    assert digest.pending(conn, 10) == []
    assert woken(conn) == []
    spec = gate.prompts[0]
    assert spec.model == Config().models.small
    assert "e1 [seat.waiting.reminder] sbx-1" in spec.prompt
    assert "line two" in spec.prompt


def test_needs_become_one_wake_split_by_who_acts(conn: sqlite3.Connection) -> None:
    one = digest_row(conn, "sbx-1", "sbx-1 has waited 40 min for an answer")
    two = digest_row(conn, "sbx-2")
    answer = {"needs": [{"key": f"e{one.id}", "for": "owner", "action": "answer sbx-1's ask"},
                        {"key": f"e{two.id}", "action": "nudge sbx-2"}],
              "record": ["sbx-3 finished its tests"]}
    ran = run(conn, FakeGate([said(json.dumps(answer))]))
    assert ran is not None
    assert (ran.outcome, ran.needs) == ("needs", 2)
    [event] = woken(conn)
    assert event.text == ("digest: NEEDS YOU — answer sbx-1's ask · FOR THE COORDINATOR — "
                          "nudge sbx-2 · for the record — sbx-3 finished its tests")


def test_a_need_said_within_two_hours_is_dropped(conn: sqlite3.Connection) -> None:
    first = digest_row(conn, "sbx-1")
    run(conn, FakeGate([said(json.dumps({"needs": [{"key": f"e{first.id}", "action": "x"}]}))]))
    again = store.add(conn, "test", "seat.waiting.reminder", "sbx-1", "still waiting",
                      now=NOW + timedelta(minutes=30), verdict="digest").event
    later = NOW + timedelta(minutes=31)
    ran = run(conn, FakeGate([said(json.dumps({"needs": [{"key": f"e{again.id}",
                                                           "action": "x"}]}))]), now=later)
    assert ran is not None
    assert (ran.outcome, ran.dropped) == ("quiet", 1)
    assert len(woken(conn)) == 1


def test_a_need_about_a_merged_seat_is_stale(conn: sqlite3.Connection) -> None:
    seats.create(conn, uuid="u1", label="sbx-1", workdir="/w", model="m", effort="",
                 brief_path="/b", brief_sha="s")
    conn.execute("UPDATE seats SET state = 'merged' WHERE uuid = 'u1'")
    row = digest_row(conn, "sbx-1")
    ran = run(conn, FakeGate([said(json.dumps({"needs": [{"key": f"e{row.id}",
                                                           "action": "x"}]}))]))
    assert ran is not None
    assert ran.dropped == 1
    assert woken(conn) == []


@pytest.mark.parametrize("answer", [
    PrintResult(False, "", 0, 0.0, error="timed out"),
    said("I think everything is fine"),
    said('{"needs": [{"key": "e999", "action": "x"}]}'),
    said('{"needs": "soon"}'),
])
def test_a_failed_or_bad_answer_wakes_the_rows_raw(conn: sqlite3.Connection,
                                                   answer: PrintResult) -> None:
    digest_row(conn, "sbx-1")
    ran = run(conn, FakeGate([answer]))
    assert ran is not None
    assert ran.outcome == "raw"
    assert [e.key for e in woken(conn)] == ["sbx-1"]


def test_a_spent_budget_or_an_off_switch_makes_no_call(conn: sqlite3.Connection) -> None:
    config = Config(digest=DigestConfig(budget_calls=1))
    digest_row(conn, "sbx-1")
    run(conn, FakeGate([said('{"quiet": true}')]), config)
    digest_row(conn, "sbx-2")
    gate = FakeGate([])
    ran = run(conn, gate, config, now=NOW + timedelta(minutes=10))
    assert ran is not None
    assert (ran.outcome, ran.error) == ("raw", "the digest budget is spent")
    switches.put(conn, switches.DIGEST, switches.OFF)
    digest_row(conn, "sbx-3")
    off = run(conn, gate, now=NOW + timedelta(hours=2))
    assert off is not None
    assert off.error == "the digest gate is off"
    assert gate.prompts == []


def test_the_prompt_stays_under_its_token_cap(conn: sqlite3.Connection) -> None:
    for n in range(40):
        digest_row(conn, f"k{n}", "x" * 400)
    config = Config(digest=DigestConfig(max_prompt_tokens=2000))
    ran = digest.tick(digest.Deps(conn, config), NOW, dry=True)
    assert ran is not None
    assert ran.prompt_tokens <= 2000
    assert 0 < ran.rows < 40


def test_nothing_pending_is_no_run(conn: sqlite3.Connection) -> None:
    assert run(conn, FakeGate([])) is None


def test_the_model_switch_wins_over_config(conn: sqlite3.Connection) -> None:
    switches.put(conn, digest.MODEL_SWITCH, "claude-sonnet-5-5")
    assert digest.model_for(conn, Config()) == "claude-sonnet-5-5"


def day(rows: list[tuple[int, str]]) -> list[Row]:
    return [Row(clock.stamp(NOW + timedelta(minutes=m)), "t", kind, f"k{i}", "text")
            for i, (m, kind) in enumerate(rows)]


def test_replay_counts_wakeups_per_rule_set() -> None:
    rows = day([(0, "seat.turn"), (0, "seat.state"), (5, "seat.waiting.reminder"),
                (7, "seat.waiting.reminder"), (30, "seat.dispatched"), (31, "pr.merged")])
    every = timedelta(minutes=10)
    current = replay.simulate(rows, "current", every)
    assert current.verdicts == {"wake": 2, "log": 2, "digest": 2}
    assert (current.printed, current.digest_windows) == (3, 1)
    assert (current.wakeups, current.wakeups_if_quiet) == (3, 2)
    assert replay.simulate(rows, "no-digest", every).wakeups == 4
    everything = replay.simulate(rows, "wake-all", every)
    assert (everything.printed, everything.wakeups) == (6, 5)


def test_a_wakeup_takes_every_line_pending_and_the_rest_wait_a_turn() -> None:
    start = NOW
    burst = [start + timedelta(seconds=s) for s in (0, 10, 20, 50, 70, 200)]
    assert replay.wakeups(burst, timedelta(seconds=60)) == 4


def test_export_and_load_round_trip(conn: sqlite3.Connection, tmp_path: Path) -> None:
    store.add(conn, "test", "seat.turn", "sbx-1", "sbx-1 finished a turn", now=NOW)
    target = tmp_path / "day.jsonl"
    target.write_text("\n".join(replay.export(conn, NOW - timedelta(hours=1))) + "\n")
    assert [r.kind for r in replay.load(target)] == ["seat.turn"]
