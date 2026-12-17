from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from anvil.core import clock, db

OPEN_VERDICTS = ("queued", "running", "waiting")
COLUMNS = ("id", "url", "head_sha", "round", "model", "verdict", "summary", "findings",
           "review_id", "status_id", "tokens", "cost", "attempts", "pid", "error", "started_at",
           "ended_at", "created_at")


@dataclass(frozen=True)
class ReviewRow:
    id: int
    url: str
    head_sha: str
    round: int
    model: str | None
    verdict: str
    summary: str | None
    findings: str | None
    review_id: str | None
    status_id: str | None
    tokens: int | None
    cost: float | None
    attempts: int
    pid: int | None
    error: str | None
    started_at: str | None
    ended_at: str | None
    created_at: str


def _row(row: sqlite3.Row) -> ReviewRow:
    return ReviewRow(**{name: row[name] for name in COLUMNS})


def _select(where: str) -> str:
    return f"SELECT {', '.join(COLUMNS)} FROM reviews {where}"


def for_head(conn: sqlite3.Connection, url: str, head: str) -> ReviewRow | None:
    row = conn.execute(_select("WHERE url = ? AND head_sha = ? ORDER BY round DESC, id DESC "
                               "LIMIT 1"), (url, head)).fetchone()
    return _row(row) if row is not None else None


def of_url(conn: sqlite3.Connection, url: str) -> list[ReviewRow]:
    return [_row(r) for r in conn.execute(_select("WHERE url = ? ORDER BY round, id"), (url,))]


def get(conn: sqlite3.Connection, review_id: int) -> ReviewRow:
    row = conn.execute(_select("WHERE id = ?"), (review_id,)).fetchone()
    if row is None:
        raise KeyError(review_id)
    return _row(row)


def rounds(conn: sqlite3.Connection, url: str) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM reviews WHERE url = ? AND verdict IN "
                       "('pass', 'changes')", (url,)).fetchone()
    return int(row["n"])


def queue(conn: sqlite3.Connection, url: str, head: str, *, now: datetime | None = None,
          force: bool = False) -> ReviewRow:
    at = clock.stamp(now)
    with db.transaction(conn):
        existing = for_head(conn, url, head)
        if existing is not None and not force:
            return existing
        if existing is not None and existing.verdict in OPEN_VERDICTS:
            return existing
        number = max(rounds(conn, url), existing.round if existing else 0) + 1
        conn.execute("INSERT INTO reviews (url, head_sha, round, verdict, created_at) "
                     "VALUES (?, ?, ?, 'queued', ?)", (url, head, number, at))
    found = for_head(conn, url, head)
    assert found is not None
    return found


def mark(conn: sqlite3.Connection, row_id: int, /, **changes: object) -> None:
    if not changes:
        return
    names = ", ".join(f"{name} = ?" for name in changes)
    with db.transaction(conn):
        conn.execute(f"UPDATE reviews SET {names} WHERE id = ?", (*changes.values(), row_id))


def next_queued(conn: sqlite3.Connection) -> ReviewRow | None:
    row = conn.execute(_select("WHERE verdict IN ('queued', 'waiting') ORDER BY id LIMIT 1")
                       ).fetchone()
    return _row(row) if row is not None else None


def running(conn: sqlite3.Connection) -> list[ReviewRow]:
    return [_row(r) for r in conn.execute(_select("WHERE verdict = 'running' ORDER BY id"))]


def passed_status_ids(conn: sqlite3.Connection, url: str, head: str) -> frozenset[str]:
    rows = conn.execute("SELECT status_id FROM reviews WHERE url = ? AND head_sha = ? AND "
                        "verdict = 'pass' AND status_id IS NOT NULL", (url, head))
    return frozenset(str(r["status_id"]) for r in rows)


def tokens_since(conn: sqlite3.Connection, since: datetime) -> int:
    row = conn.execute("SELECT COALESCE(SUM(tokens), 0) AS n FROM reviews WHERE ended_at >= ?",
                       (clock.stamp(since),)).fetchone()
    return int(row["n"])


def tokens_today(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    moment = now or clock.utc_now()
    return tokens_since(conn, moment - timedelta(hours=24))
