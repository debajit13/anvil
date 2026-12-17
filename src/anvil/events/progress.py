from __future__ import annotations

import sqlite3

from anvil.core import clock, db


def value(conn: sqlite3.Connection, name: str) -> str | None:
    row = conn.execute("SELECT value FROM producer_progress WHERE name = ?", (name,)).fetchone()
    return None if row is None else row["value"]


def cursor(conn: sqlite3.Connection, name: str) -> int:
    found = value(conn, name)
    return int(found) if found and found.isdigit() else 0


def advance(conn: sqlite3.Connection, name: str, new_value: str | int) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO producer_progress (name, value, last_ok, failures) "
                     "VALUES (?, ?, ?, 0) ON CONFLICT (name) DO UPDATE SET "
                     "value = excluded.value, last_ok = excluded.last_ok, failures = 0",
                     (name, str(new_value), clock.stamp()))


def failed(conn: sqlite3.Connection, name: str, error: str) -> int:
    with db.transaction(conn):
        conn.execute("INSERT INTO producer_progress (name, last_error, failures) "
                     "VALUES (?, ?, 1) ON CONFLICT (name) DO UPDATE SET "
                     "last_error = excluded.last_error, failures = failures + 1",
                     (name, error))
        row = conn.execute("SELECT failures FROM producer_progress WHERE name = ?",
                           (name,)).fetchone()
    return int(row["failures"])
