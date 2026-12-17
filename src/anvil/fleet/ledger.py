from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from anvil.core import clock

BRIEF_REJECTED = "brief.rejected"
BRIEF_OVERRIDDEN = "brief.overridden"
SPAWN_REFUSED = "spawn.refused"
SEAT_REAPED = "seat.reaped"


@dataclass(frozen=True)
class Entry:
    id: int
    at: str
    kind: str
    seat: str | None
    ticket: str | None
    detail: str | None


def record(conn: sqlite3.Connection, kind: str, detail: str, *, seat: str | None = None,
           ticket: str | None = None) -> None:
    conn.execute("INSERT INTO ledger (at, kind, seat, ticket, detail) VALUES (?, ?, ?, ?, ?)",
                 (clock.stamp(), kind, seat, ticket, detail))


def recent(conn: sqlite3.Connection, limit: int = 50) -> list[Entry]:
    rows = conn.execute("SELECT id, at, kind, seat, ticket, detail FROM ledger "
                        "ORDER BY id DESC LIMIT ?", (limit,))
    return [Entry(*tuple(row)) for row in rows]
