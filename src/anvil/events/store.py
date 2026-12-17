from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from anvil.core import clock, db
from anvil.events import wake
from anvil.events.redact import redact
from anvil.events.wake import Verdict

DEDUPE_WINDOW = timedelta(minutes=10)
MAX_TEXT = 1900
COORDINATOR = "coordinator"
COLUMNS = ("id", "ts", "role", "source", "kind", "key", "text", "verdict", "repeats",
           "last_seen", "batch", "acked_at")


@dataclass(frozen=True)
class Event:
    id: int
    ts: str
    role: str
    source: str
    kind: str
    key: str
    text: str
    verdict: Verdict
    repeats: int
    last_seen: str
    batch: str | None
    acked_at: str | None

    def line(self) -> str:
        at = self.ts[11:19]
        again = f" (seen {self.repeats + 1} times)" if self.repeats else ""
        return f"{at} {self.kind} {self.key}: {self.text}{again}"


@dataclass(frozen=True)
class Added:
    event: Event
    new: bool


def _event(row: sqlite3.Row) -> Event:
    return Event(**{name: row[name] for name in COLUMNS})


def _select(where: str) -> str:
    return f"SELECT {', '.join(COLUMNS)} FROM events {where}"


def clip(text: str) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= MAX_TEXT else flat[:MAX_TEXT - 1] + "…"


def add(conn: sqlite3.Connection, source: str, kind: str, key: str, text: str, *,
        role: str = COORDINATOR, now: datetime | None = None,
        verdict: Verdict | None = None) -> Added:
    moment = now or clock.utc_now()
    at = clock.stamp(moment)
    since = clock.stamp(moment - DEDUPE_WINDOW)
    body = clip(redact(text))
    chosen = verdict or wake.verdict_for(source, kind, body)
    with db.transaction(conn):
        row = conn.execute(_select("WHERE source = ? AND kind = ? AND key = ? AND role = ? "
                                   "AND ts >= ? ORDER BY id DESC LIMIT 1"),
                           (source, kind, key, role, since)).fetchone()
        if row is not None:
            conn.execute("UPDATE events SET repeats = repeats + 1, last_seen = ? WHERE id = ?",
                         (at, row["id"]))
            return Added(get(conn, int(row["id"])), new=False)
        cursor = conn.execute(
            "INSERT INTO events (ts, role, source, kind, key, text, verdict, last_seen) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", (at, role, source, kind, key, body, chosen, at))
        return Added(get(conn, int(cursor.lastrowid or 0)), new=True)


def get(conn: sqlite3.Connection, event_id: int) -> Event:
    row = conn.execute(_select("WHERE id = ?"), (event_id,)).fetchone()
    if row is None:
        raise KeyError(event_id)
    return _event(row)


def listed(conn: sqlite3.Connection, *, since: datetime | None = None,
           verdicts: tuple[str, ...] = wake.VERDICTS, kind: str | None = None,
           after_id: int = 0, limit: int = 500) -> list[Event]:
    floor = clock.stamp(since) if since else ""
    marks = ", ".join("?" for _ in verdicts)
    params: list[object] = [floor, after_id, *verdicts]
    where = f"WHERE ts >= ? AND id > ? AND verdict IN ({marks})"
    if kind:
        where += " AND kind GLOB ?"
        params.append(kind)
    rows = conn.execute(_select(f"{where} ORDER BY id DESC LIMIT ?"), (*params, limit))
    return [_event(row) for row in reversed(rows.fetchall())]


def recent(conn: sqlite3.Connection, kind: str, key_prefix: str, *, within: timedelta,
           now: datetime | None = None) -> list[Event]:
    floor = clock.stamp((now or clock.utc_now()) - within)
    rows = conn.execute(_select("WHERE kind = ? AND key GLOB ? AND last_seen >= ? ORDER BY id"),
                        (kind, f"{key_prefix}*", floor))
    return [_event(row) for row in rows]
