from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass, fields

from anvil.core import db


@dataclass
class Watch:
    uuid: str
    waiting_ticks: int = 0
    waiting_since: str | None = None
    waiting_told_at: str | None = None
    idle_ticks: int = 0
    error_record: str | None = None
    error_told: int = 0
    moved_at: str | None = None
    broken_told: int = 0
    draft_since: str | None = None
    draft_told: int = 0
    gone_told: int = 0


COLUMNS = tuple(f.name for f in fields(Watch))


def load(conn: sqlite3.Connection, uuid: str) -> Watch:
    row = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM seat_watch WHERE uuid = ?",
                       (uuid,)).fetchone()
    return Watch(**{name: row[name] for name in COLUMNS}) if row else Watch(uuid)


def save(conn: sqlite3.Connection, watch: Watch) -> None:
    values = asdict(watch)
    marks = ", ".join("?" for _ in COLUMNS)
    updates = ", ".join(f"{name} = excluded.{name}" for name in COLUMNS if name != "uuid")
    with db.transaction(conn):
        conn.execute(f"INSERT INTO seat_watch ({', '.join(COLUMNS)}) VALUES ({marks}) "
                     f"ON CONFLICT (uuid) DO UPDATE SET {updates}",
                     tuple(values[name] for name in COLUMNS))


def forget_missing(conn: sqlite3.Connection) -> None:
    with db.transaction(conn):
        conn.execute("DELETE FROM seat_watch WHERE uuid NOT IN (SELECT uuid FROM seats)")
