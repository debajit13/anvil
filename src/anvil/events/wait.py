from __future__ import annotations

import secrets
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from anvil.core import clock, db
from anvil.core.clock import Clock
from anvil.events import store
from anvil.events.store import Event

POLL = 2.0
RAW_DIGEST_AFTER = timedelta(minutes=25)
GENERATION_ONLY = frozenset({"coord.context"})
REPLAY_WINDOW = timedelta(seconds=120)
BATCH_LIMIT = 200


class WaitRefused(Exception):
    pass


class UnknownBatch(Exception):
    pass


@dataclass(frozen=True)
class Batch:
    id: str
    role: str
    events: tuple[Event, ...]
    again: bool = False

    def render(self) -> str:
        head = f"BATCH_ID={self.id}"
        if self.again:
            head += "  (printed before and not acked yet)"
        return "\n".join([head, *(event.line() for event in self.events)])


@dataclass(frozen=True)
class Claim:
    retired: str | None


def generation(conn: sqlite3.Connection, coord: str | None) -> int:
    if not coord:
        return 0
    row = conn.execute("SELECT generation FROM coordinators WHERE uuid = ?", (coord,)).fetchone()
    return int(row["generation"]) if row else 0


def claim(conn: sqlite3.Connection, role: str, pid: int, *, coord: str | None,
          alive: Callable[[int], bool]) -> Claim:
    with db.transaction(conn):
        row = conn.execute("SELECT holder_pid, holder_coord FROM waits WHERE role = ?",
                           (role,)).fetchone()
        retired: str | None = None
        if row is not None and int(row["holder_pid"]) != pid and alive(int(row["holder_pid"])):
            holder = row["holder_coord"]
            if generation(conn, coord) <= generation(conn, holder):
                raise WaitRefused(f"another `anvil events wait --role {role}` is running "
                                  f"(pid {row['holder_pid']})")
            retired = holder
        conn.execute("INSERT INTO waits (role, holder_pid, holder_coord, started_at) "
                     "VALUES (?, ?, ?, ?) ON CONFLICT (role) DO UPDATE SET "
                     "holder_pid = excluded.holder_pid, holder_coord = excluded.holder_coord, "
                     "started_at = excluded.started_at",
                     (role, pid, coord, clock.stamp()))
    return Claim(retired)


def release(conn: sqlite3.Connection, role: str, pid: int) -> None:
    with db.transaction(conn):
        conn.execute("DELETE FROM waits WHERE role = ? AND holder_pid = ?", (role, pid))


def _events_of(conn: sqlite3.Connection, batch_id: str) -> tuple[Event, ...]:
    rows = conn.execute(f"SELECT {', '.join(store.COLUMNS)} FROM events WHERE batch = ? "
                        "ORDER BY id", (batch_id,))
    return tuple(store.Event(**{n: row[n] for n in store.COLUMNS}) for row in rows)


def open_batch(conn: sqlite3.Connection, role: str) -> Batch | None:
    row = conn.execute("SELECT id FROM batches WHERE role = ? AND acked_at IS NULL "
                       "ORDER BY created_at LIMIT 1", (role,)).fetchone()
    if row is None:
        return None
    return Batch(str(row["id"]), role, _events_of(conn, str(row["id"])), again=True)


def _pending_ids(conn: sqlite3.Connection, role: str, now: datetime,
                 raw_after: timedelta) -> list[int]:
    stale = clock.stamp(now - raw_after)
    rows = conn.execute(
        "SELECT id FROM events WHERE role = ? AND batch IS NULL AND acked_at IS NULL AND "
        "(verdict = 'wake' OR (verdict = 'digest' AND ts <= ?)) ORDER BY id LIMIT ?",
        (role, stale, BATCH_LIMIT))
    return [int(row["id"]) for row in rows]


def collect(conn: sqlite3.Connection, role: str, *, now: datetime | None = None,
            raw_after: timedelta = RAW_DIGEST_AFTER) -> Batch | None:
    moment = now or clock.utc_now()
    with db.transaction(conn):
        ids = _pending_ids(conn, role, moment, raw_after)
        if not ids:
            return None
        batch_id = f"b{ids[-1]}-{secrets.token_hex(2)}"
        at = clock.stamp(moment)
        conn.execute("INSERT INTO batches (id, role, created_at) VALUES (?, ?, ?)",
                     (batch_id, role, at))
        conn.executemany("UPDATE events SET batch = ? WHERE id = ?",
                         [(batch_id, event_id) for event_id in ids])
    return Batch(batch_id, role, _events_of(conn, batch_id))


def mark_printed(conn: sqlite3.Connection, batch: Batch, *, now: datetime | None = None,
                 coord: str | None = None) -> None:
    with db.transaction(conn):
        conn.execute("UPDATE batches SET printed_at = ?, printed_to = ? WHERE id = ?",
                     (clock.stamp(now), coord, batch.id))


def next_batch(conn: sqlite3.Connection, role: str, *, now: datetime | None = None,
               raw_after: timedelta = RAW_DIGEST_AFTER) -> Batch | None:
    return open_batch(conn, role) or collect(conn, role, now=now, raw_after=raw_after)


def wait(conn: sqlite3.Connection, role: str, waiter_clock: Clock, *, poll: float = POLL,
         timeout: float | None = None, raw_after: timedelta = RAW_DIGEST_AFTER,
         coord: str | None = None) -> Batch | None:
    deadline = None if timeout is None else waiter_clock.monotonic() + timeout
    while True:
        batch = next_batch(conn, role, now=waiter_clock.now(), raw_after=raw_after)
        if batch is not None:
            mark_printed(conn, batch, now=waiter_clock.now(), coord=coord)
            return batch
        if deadline is not None and waiter_clock.monotonic() >= deadline:
            return None
        waiter_clock.sleep(poll)


def ack(conn: sqlite3.Connection, batch_id: str, *, now: datetime | None = None) -> int:
    at = clock.stamp(now)
    with db.transaction(conn):
        row = conn.execute("SELECT acked_at FROM batches WHERE id = ?", (batch_id,)).fetchone()
        if row is None:
            raise UnknownBatch(f"no batch {batch_id!r}")
        conn.execute("UPDATE batches SET acked_at = COALESCE(acked_at, ?) WHERE id = ?",
                     (at, batch_id))
        cursor = conn.execute("UPDATE events SET acked_at = ? WHERE batch = ? AND "
                              "acked_at IS NULL", (at, batch_id))
        return cursor.rowcount


def replay(conn: sqlite3.Connection, role: str, *, now: datetime | None = None,
           window: timedelta = REPLAY_WINDOW, coord: str | None = None) -> list[Event]:
    floor = clock.stamp((now or clock.utc_now()) - window)
    rows = conn.execute("SELECT id FROM batches WHERE role = ? AND printed_at >= ? "
                        "AND acked_at IS NOT NULL AND (? IS NULL OR printed_to IS NOT ?) "
                        "ORDER BY printed_at", (role, floor, coord, coord))
    return [event for row in rows for event in _events_of(conn, str(row["id"]))
            if event.kind not in GENERATION_ONLY]
