from __future__ import annotations

import sqlite3

from anvil.core import clock, db

MERGE = "merge"
DIGEST = "digest"
REVIEW = "review"
ON, OFF = "on", "off"


def get(conn: sqlite3.Connection, name: str, default: str = ON) -> str:
    row = conn.execute("SELECT value FROM switches WHERE name = ?", (name,)).fetchone()
    return str(row["value"]) if row is not None else default


def is_on(conn: sqlite3.Connection, name: str, default: str = ON) -> bool:
    return get(conn, name, default) == ON


def put(conn: sqlite3.Connection, name: str, value: str, *, by: str = "owner") -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO switches (name, value, at, by) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT (name) DO UPDATE SET value = excluded.value, "
                     "at = excluded.at, by = excluded.by", (name, value, clock.stamp(), by))
