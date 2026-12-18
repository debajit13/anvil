from __future__ import annotations

import fcntl
import os
import shlex
import signal
import sqlite3
import subprocess
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO

from anvil.core import clock, db, paths
from anvil.core.config import HeavyConfig

NO_SLOT = 75
TIMED_OUT = 124
STOPPED = 130
LOCK_PREFIX = "heavy-"


@dataclass(frozen=True)
class Machine:
    cores: Callable[[], int] = lambda: os.cpu_count() or 1
    load: Callable[[], float] = lambda: os.getloadavg()[0]
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


@dataclass(frozen=True)
class Request:
    command: Sequence[str]
    wait: float | None = None
    timeout: float | None = None
    seat: str | None = None


@dataclass
class Result:
    exit_code: int
    slot: int | None
    waited: float
    ran: float
    outcome: str
    detail: str = ""


@dataclass
class _Held:
    slot: int
    handle: IO[str]
    released: bool = field(default=False)

    def release(self) -> None:
        if not self.released:
            fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()
            self.released = True


def slot_count(config: HeavyConfig, machine: Machine) -> int:
    if config.slots > 0:
        return config.slots
    return max(1, machine.cores() // max(1, config.cores_per_slot))


def lock_path(slot: int) -> Path:
    return paths.locks_dir() / f"{LOCK_PREFIX}{slot}.lock"


def try_slot(slot: int) -> _Held | None:
    target = lock_path(slot)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = target.open("a")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return _Held(slot, handle)


def busy_slots(count: int) -> list[int]:
    busy: list[int] = []
    for slot in range(count):
        held = try_slot(slot)
        if held is None:
            busy.append(slot)
        else:
            held.release()
    return busy


def _too_loaded(config: HeavyConfig, machine: Machine) -> bool:
    return machine.load() > machine.cores() * config.load_factor


def acquire(config: HeavyConfig, machine: Machine, wait: float | None) -> _Held | None:
    deadline = None if wait is None else machine.monotonic() + wait
    count = slot_count(config, machine)
    while True:
        if not _too_loaded(config, machine):
            for slot in range(count):
                held = try_slot(slot)
                if held is not None:
                    return held
        if deadline is not None and machine.monotonic() >= deadline:
            return None
        machine.sleep(config.poll)


def _stop_group(process: subprocess.Popen[bytes], grace: float) -> None:
    with suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGTERM)
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        with suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        process.wait()


def _record(conn: sqlite3.Connection, request: Request) -> int:
    with db.transaction(conn):
        cursor = conn.execute("INSERT INTO heavy_runs (command, seat, queued_at, outcome) "
                              "VALUES (?, ?, ?, 'waiting')",
                              (shlex.join(request.command), request.seat, clock.stamp()))
        return int(cursor.lastrowid or 0)


def _update(conn: sqlite3.Connection, run_id: int, **values: object) -> None:
    names = ", ".join(f"{k} = ?" for k in values)
    with db.transaction(conn):
        conn.execute(f"UPDATE heavy_runs SET {names} WHERE id = ?", (*values.values(), run_id))


def run(conn: sqlite3.Connection, config: HeavyConfig, request: Request,
        machine: Machine | None = None) -> Result:
    box = machine or Machine()
    run_id = _record(conn, request)
    queued = box.monotonic()
    held = acquire(config, box, request.wait)
    waited = box.monotonic() - queued
    if held is None:
        _update(conn, run_id, outcome="no_slot", waited_s=waited, ended_at=clock.stamp())
        return Result(NO_SLOT, None, waited, 0.0, "no_slot",
                      f"no heavy slot within {request.wait:.0f}s")
    _update(conn, run_id, outcome="running", slot=held.slot, waited_s=waited,
            started_at=clock.stamp())
    try:
        return _supervise(conn, config, request, held=held, run_id=run_id, waited=waited,
                          box=box)
    finally:
        held.release()


def _supervise(conn: sqlite3.Connection, config: HeavyConfig, request: Request, *,
               held: _Held, run_id: int, waited: float, box: Machine) -> Result:
    started = box.monotonic()
    process = subprocess.Popen(list(request.command), start_new_session=True)
    outcome, detail = "done", ""
    previous = signal.getsignal(signal.SIGTERM)

    def stop(_signum: int, _frame: object) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        code = process.wait(timeout=request.timeout)
        outcome = "done" if code == 0 else "failed"
    except subprocess.TimeoutExpired:
        _stop_group(process, config.kill_grace)
        code, outcome = TIMED_OUT, "timed_out"
        detail = f"stopped after {request.timeout:.0f}s"
    except KeyboardInterrupt:
        _stop_group(process, config.kill_grace)
        code, outcome, detail = STOPPED, "stopped", "stopped by a signal"
    finally:
        signal.signal(signal.SIGTERM, previous)
    ran = box.monotonic() - started
    _update(conn, run_id, outcome=outcome, exit_code=code, ran_s=ran, ended_at=clock.stamp())
    return Result(code, held.slot, waited, ran, outcome, detail)


@dataclass(frozen=True)
class Performance:
    cores: int
    slots: int
    busy: list[int]
    load: float
    recent: list[sqlite3.Row]


def performance(conn: sqlite3.Connection, config: HeavyConfig, machine: Machine | None = None,
                limit: int = 10) -> Performance:
    box = machine or Machine()
    count = slot_count(config, box)
    rows = conn.execute("SELECT * FROM heavy_runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return Performance(box.cores(), count, busy_slots(count), box.load(), rows)
