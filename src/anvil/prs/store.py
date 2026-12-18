from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from anvil.core import clock, db
from anvil.github import facts as pr_facts
from anvil.github.facts import PullFacts


@dataclass(frozen=True)
class Pull:
    url: str
    repo: str
    number: int
    head_sha: str | None
    state: str | None
    etag: str | None
    facts: PullFacts | None
    source: str
    checked_at: str | None
    read_at: str | None
    held_by: str | None
    hold_reason: str | None


@dataclass(frozen=True)
class InboxLine:
    id: int
    url: str
    kind: str
    line: str
    at: str
    acked_at: str | None


def _pull(row: sqlite3.Row) -> Pull:
    raw = row["facts"]
    return Pull(url=row["url"], repo=row["repo"], number=row["number"], head_sha=row["head_sha"],
                state=row["state"], etag=row["etag"],
                facts=pr_facts.from_json(raw) if raw else None, source=row["source"],
                checked_at=row["checked_at"], read_at=row["read_at"], held_by=row["held_by"],
                hold_reason=row["hold_reason"])


def get(conn: sqlite3.Connection, url: str) -> Pull | None:
    row = conn.execute("SELECT * FROM pulls WHERE url = ?", (url,)).fetchone()
    return _pull(row) if row is not None else None


def all_pulls(conn: sqlite3.Connection, *, open_only: bool = False) -> list[Pull]:
    where = "WHERE state IS NULL OR state = 'OPEN'" if open_only else ""
    return [_pull(r) for r in conn.execute(f"SELECT * FROM pulls {where} ORDER BY url")]


def track(conn: sqlite3.Connection, url: str, source: str) -> None:
    ref = pr_facts.parse_url(url)
    at = clock.stamp()
    with db.transaction(conn):
        conn.execute("INSERT INTO pulls (url, repo, number, source, created_at, updated_at) "
                     "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (url) DO NOTHING",
                     (ref.url, ref.repo, ref.number, source, at, at))


def save_facts(conn: sqlite3.Connection, facts: PullFacts, *, by_pass: bool,
               now: datetime | None = None) -> None:
    at = clock.stamp(now)
    track(conn, facts.url, "leg")
    with db.transaction(conn):
        conn.execute("UPDATE pulls SET head_sha = ?, state = ?, facts = ?, "
                     "read_at = COALESCE(?, read_at), "
                     "checked_at = ?, updated_at = ? WHERE url = ?",
                     (facts.head_sha, facts.state, facts.to_json(),
                      at if by_pass else None, at, at, facts.url))


def save_probe(conn: sqlite3.Connection, url: str, etag: str) -> None:
    at = clock.stamp()
    with db.transaction(conn):
        conn.execute("UPDATE pulls SET etag = ?, checked_at = ?, updated_at = ? WHERE url = ?",
                     (etag, at, at, url))


def hold(conn: sqlite3.Connection, url: str, by: str, reason: str) -> None:
    track(conn, url, "hold")
    with db.transaction(conn):
        conn.execute("UPDATE pulls SET held_by = ?, hold_reason = ?, updated_at = ? "
                     "WHERE url = ?", (by, reason, clock.stamp(), pr_facts.parse_url(url).url))


def unhold(conn: sqlite3.Connection, url: str) -> None:
    with db.transaction(conn):
        conn.execute("UPDATE pulls SET held_by = NULL, hold_reason = NULL, updated_at = ? "
                     "WHERE url = ?", (clock.stamp(), pr_facts.parse_url(url).url))


def first_sight(conn: sqlite3.Connection, url: str, keys: list[str]) -> list[str]:
    at = clock.stamp()
    new: list[str] = []
    with db.transaction(conn):
        for key in keys:
            cursor = conn.execute("INSERT INTO pr_seen (url, item_key, at) VALUES (?, ?, ?) "
                                  "ON CONFLICT DO NOTHING", (url, key, at))
            if cursor.rowcount:
                new.append(key)
    return new


def seen_any(conn: sqlite3.Connection, url: str) -> bool:
    return conn.execute("SELECT 1 FROM pr_seen WHERE url = ? LIMIT 1", (url,)).fetchone() \
        is not None


def add_inbox(conn: sqlite3.Connection, url: str, kind: str, line: str) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO pr_inbox (url, kind, line, at) VALUES (?, ?, ?, ?)",
                     (url, kind, line, clock.stamp()))


def inbox(conn: sqlite3.Connection, *, url: str | None = None,
          include_acked: bool = False) -> list[InboxLine]:
    where = ["1 = 1"]
    params: list[str] = []
    if url:
        where.append("url = ?")
        params.append(url)
    if not include_acked:
        where.append("acked_at IS NULL")
    rows = conn.execute(f"SELECT * FROM pr_inbox WHERE {' AND '.join(where)} ORDER BY id",
                        params)
    return [InboxLine(r["id"], r["url"], r["kind"], r["line"], r["at"], r["acked_at"])
            for r in rows]


def ack_inbox(conn: sqlite3.Connection, ids: list[int] | None = None) -> int:
    with db.transaction(conn):
        if ids is None:
            cursor = conn.execute("UPDATE pr_inbox SET acked_at = ? WHERE acked_at IS NULL",
                                  (clock.stamp(),))
        else:
            marks = ", ".join("?" for _ in ids)
            cursor = conn.execute(f"UPDATE pr_inbox SET acked_at = ? WHERE id IN ({marks})",
                                  (clock.stamp(), *ids))
    return cursor.rowcount


def add_note(conn: sqlite3.Connection, url: str, seat: str, need: str, *, head: str,
             text: str) -> int | None:
    with db.transaction(conn):
        cursor = conn.execute(
            "INSERT INTO pr_notes (url, seat, need, head_sha, text, status, at) "
            "VALUES (?, ?, ?, ?, ?, 'new', ?) ON CONFLICT DO NOTHING",
            (url, seat, need, head, text, clock.stamp()))
    return cursor.lastrowid if cursor.rowcount else None


def set_note(conn: sqlite3.Connection, note_id: int, status: str) -> None:
    with db.transaction(conn):
        conn.execute("UPDATE pr_notes SET status = ? WHERE id = ?", (status, note_id))


def notes(conn: sqlite3.Connection, url: str) -> list[tuple[str, str, str]]:
    rows = conn.execute("SELECT need, head_sha, status FROM pr_notes WHERE url = ? ORDER BY id",
                        (url,))
    return [(r["need"], r["head_sha"], r["status"]) for r in rows]


def rebuilt(conn: sqlite3.Connection, url: str, head: str) -> bool:
    return conn.execute("SELECT 1 FROM rebuilds WHERE url = ? AND head_sha = ?",
                        (url, head)).fetchone() is not None


def record_rebuild(conn: sqlite3.Connection, url: str, head: str, result: str) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO rebuilds (url, head_sha, at, result) VALUES (?, ?, ?, ?) "
                     "ON CONFLICT DO NOTHING", (url, head, clock.stamp(), result))
