from __future__ import annotations

import logging
import sqlite3
from pathlib import Path

import pytest

from anvil.core import db, paths
from anvil.daemon.supervisor import Loop, Supervisor, heartbeats
from anvil.events import store
from tests.fakes.clock import FakeClock


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


class Counter:
    def __init__(self) -> None:
        self.calls = 0

    def __call__(self) -> None:
        self.calls += 1


class Flaky:
    def __init__(self, failing: int) -> None:
        self.failing = failing
        self.calls = 0

    def __call__(self) -> None:
        self.calls += 1
        if self.calls <= self.failing:
            raise RuntimeError(f"boom {self.calls}")


def supervisor(conn: sqlite3.Connection, loops: list[Loop], clock: FakeClock) -> Supervisor:
    return Supervisor(conn=conn, loops=loops, clock=clock, log=logging.getLogger("test"))


def advance_steps(sup: Supervisor, clock: FakeClock, seconds: float) -> None:
    end = clock.monotonic() + seconds
    while clock.monotonic() < end:
        clock.advance(min(sup.step(), 1.0) or 1.0)


def test_loops_run_on_their_own_intervals(conn: sqlite3.Connection) -> None:
    clock = FakeClock()
    fast, slow = Counter(), Counter()
    sup = supervisor(conn, [Loop("fast", 5, fast), Loop("slow", 30, slow)], clock)
    advance_steps(sup, clock, 60)
    assert fast.calls == 12
    assert slow.calls == 2


def test_a_loop_that_always_raises_leaves_the_others_running(conn: sqlite3.Connection) -> None:
    clock = FakeClock()
    good, bad = Counter(), Flaky(failing=10_000)
    sup = supervisor(conn, [Loop("bad", 5, bad), Loop("good", 5, good)], clock)
    advance_steps(sup, clock, 60)
    assert good.calls == 12
    assert bad.calls == 12
    failing = [e for e in store.listed(conn) if e.kind == "loop.failing"]
    assert len(failing) == 1
    assert failing[0].verdict == "wake"
    assert "failed 3 times in a row: RuntimeError: boom 3" in failing[0].text
    beats = {b.loop: b for b in heartbeats(conn)}
    assert (beats["bad"].ok, beats["bad"].failures) == (False, 12)
    assert (beats["good"].ok, beats["good"].ticks) == (True, 12)


def test_two_failures_are_not_news_and_a_recovery_after_three_is_logged(
        conn: sqlite3.Connection) -> None:
    clock = FakeClock()
    twice = Flaky(failing=2)
    sup = supervisor(conn, [Loop("twice", 5, twice)], clock)
    advance_steps(sup, clock, 30)
    assert [e.kind for e in store.listed(conn)] == []
    clock2 = FakeClock()
    thrice = Flaky(failing=3)
    sup2 = supervisor(conn, [Loop("thrice", 5, thrice)], clock2)
    advance_steps(sup2, clock2, 30)
    assert [e.kind for e in store.listed(conn)] == ["loop.failing", "loop.recovered"]


def test_run_forever_stops_when_asked_and_says_so(conn: sqlite3.Connection) -> None:
    clock = FakeClock()
    sup = supervisor(conn, [], clock)
    naps: list[float] = []

    def nap(seconds: float) -> None:
        naps.append(seconds)
        if len(naps) == 3:
            sup.stopping.set()

    sup.run_forever(sleep=nap)
    assert [e.kind for e in store.listed(conn)] == ["daemon.started", "daemon.stopped"]
