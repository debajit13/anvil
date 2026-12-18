from __future__ import annotations

import json
import sqlite3
from datetime import datetime

from anvil.briefs import issues
from anvil.core import jsonish
from anvil.events import progress, store
from anvil.github.gh import GhRunner

SOURCE = "github"
NAME = "comments.issues"
OWN_PREFIX = "Anvil "
BODY_CHARS = 400


def _seen(conn: sqlite3.Connection) -> dict[str, str]:
    raw = progress.value(conn, NAME)
    data = jsonish.loads_obj(raw) if raw else None
    return {key: str(value) for key, value in (data or {}).items()}


def _active_tickets(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    rows = conn.execute("SELECT j.ticket, COALESCE(s.label, j.label) AS label FROM jobs j "
                        "LEFT JOIN seats s ON s.job_id = j.id WHERE j.status = 'active' "
                        "AND j.ticket IS NOT NULL")
    return [(str(row["ticket"]), str(row["label"])) for row in rows]


def collect(conn: sqlite3.Connection, gh: GhRunner, prefixes: dict[str, str], *,
            now: datetime | None = None) -> int:
    seen = _seen(conn)
    kept: dict[str, str] = {}
    made = 0
    for ticket, label in _active_tickets(conn):
        ref = issues.parse_key(ticket, prefixes)
        found = issues.view(gh, ref)
        newest = max((c.at for c in found.comments), default="")
        if ticket in seen:
            for comment in found.comments:
                if comment.at <= seen[ticket] or comment.body.startswith(OWN_PREFIX):
                    continue
                body = comment.body.strip()[:BODY_CHARS]
                store.add(conn, SOURCE, "issue.comment", f"{ticket}:{comment.at}",
                          f"{ticket} ({label}): @{comment.author} commented: {body}", now=now)
                made += 1
        kept[ticket] = max(newest, seen.get(ticket, ""))
    progress.advance(conn, NAME, json.dumps(kept))
    return made
