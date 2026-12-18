from __future__ import annotations

import logging
import os
import sqlite3
import threading
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

from anvil.core import clock, db
from anvil.core.clock import Clock
from anvil.events import store

SOURCE = "anvild"
REPORT_AFTER = 3
ERROR_CHARS = 300
IDLE_CAP = 1.0
LOOP_INTERVALS = {"sessions": 5, "questions": 5, "board": 30, "seatcheck": 60, "waits": 60,
                  "comments": 120, "prs": 60, "reviews": 15, "steward": 300, "accounts": 300,
                  "digest": 600, "context": 60}
DEFAULT_INTERVAL = 60.0
STALE_FACTOR = 3.0
MIN_STALE_S = 90.0


@dataclass(frozen=True)
class Loop:
    name: str
    interval: float
    run: Callable[[], object]


@dataclass
class _Slot:
    loop: Loop
    due: float
    failures: int = 0


@dataclass
class Supervisor:
    conn: sqlite3.Connection
    loops: list[Loop]
    clock: Clock
    log: logging.Logger
    stopping: threading.Event = field(default_factory=threading.Event)
    report_after: int = REPORT_AFTER
    _slots: list[_Slot] = field(default_factory=list[_Slot])

    def __post_init__(self) -> None:
        start = self.clock.monotonic()
        self._slots = [_Slot(loop, start) for loop in self.loops]

    def step(self) -> float:
        now = self.clock.monotonic()
        for slot in self._slots:
            if self.stopping.is_set():
                break
            if slot.due <= now:
                self._run(slot)
                slot.due = self.clock.monotonic() + slot.loop.interval
        upcoming = min((slot.due for slot in self._slots), default=now + IDLE_CAP)
        return max(0.0, upcoming - self.clock.monotonic())

    def run_forever(self, sleep: Callable[[float], object] | None = None) -> None:
        nap = sleep or self.stopping.wait
        store.add(self.conn, SOURCE, "daemon.started", str(os.getpid()),
                  f"anvild started with loops {', '.join(s.loop.name for s in self._slots)}")
        while not self.stopping.is_set():
            nap(min(self.step(), IDLE_CAP))
        store.add(self.conn, SOURCE, "daemon.stopped", str(os.getpid()), "anvild stopped")

    def _run(self, slot: _Slot) -> None:
        name = slot.loop.name
        try:
            slot.loop.run()
        except Exception as failure:
            slot.failures += 1
            error = f"{type(failure).__name__}: {failure}"[:ERROR_CHARS]
            self.log.error("loop %s failed (%d in a row): %s\n%s", name, slot.failures, error,
                           traceback.format_exc())
            self._beat(name, ok=False, error=error, failures=slot.failures)
            if slot.failures == self.report_after:
                store.add(self.conn, SOURCE, "loop.failing", name,
                          f"anvild loop `{name}` failed {slot.failures} times in a row: {error}. "
                          "It keeps retrying; `anvil daemon logs` has the traceback.")
            return
        if slot.failures >= self.report_after:
            store.add(self.conn, SOURCE, "loop.recovered", name,
                      f"anvild loop `{name}` ran again after {slot.failures} failures")
        slot.failures = 0
        self._beat(name, ok=True, error=None, failures=0)

    def _beat(self, name: str, *, ok: bool, error: str | None, failures: int) -> None:
        at = clock.stamp(self.clock.now())
        with db.transaction(self.conn):
            self.conn.execute(
                "INSERT INTO heartbeats (loop, at, ok, error, failures, ticks, last_ok, pid) "
                "VALUES (?, ?, ?, ?, ?, 1, ?, ?) ON CONFLICT (loop) DO UPDATE SET "
                "at = excluded.at, ok = excluded.ok, error = excluded.error, "
                "failures = excluded.failures, ticks = ticks + 1, "
                "last_ok = COALESCE(excluded.last_ok, last_ok), pid = excluded.pid",
                (name, at, int(ok), error, failures, at if ok else None, os.getpid()))


@dataclass(frozen=True)
class Heartbeat:
    loop: str
    at: str
    ok: bool
    error: str | None
    failures: int
    ticks: int
    last_ok: str | None
    pid: int | None


def heartbeats(conn: sqlite3.Connection) -> list[Heartbeat]:
    rows = conn.execute("SELECT loop, at, ok, error, failures, ticks, last_ok, pid "
                        "FROM heartbeats ORDER BY loop")
    return [Heartbeat(str(r["loop"]), str(r["at"]), bool(r["ok"]), r["error"],
                      int(r["failures"]), int(r["ticks"]), r["last_ok"], r["pid"])
            for r in rows]


def is_stale(beat: Heartbeat, now: datetime) -> bool:
    interval = LOOP_INTERVALS.get(beat.loop, DEFAULT_INTERVAL)
    age = (now - clock.parse(beat.at)).total_seconds()
    return age > max(interval * STALE_FACTOR, MIN_STALE_S)
