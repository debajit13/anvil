from __future__ import annotations

import sqlite3
from datetime import datetime

from anvil.events import progress, store

SOURCE = "board"
HISTORY = "board.history"
LEDGER = "board.ledger"
BATCH = 500


def _labels(conn: sqlite3.Connection) -> dict[str, str]:
    return {str(row["uuid"]): str(row["label"])
            for row in conn.execute("SELECT uuid, label FROM seats")}


def flips(conn: sqlite3.Connection, *, now: datetime | None = None) -> int:
    after = progress.cursor(conn, HISTORY)
    rows = conn.execute("SELECT rowid, seat, field, old, new, actor FROM seat_history "
                        "WHERE rowid > ? ORDER BY rowid LIMIT ?", (after, BATCH)).fetchall()
    if not rows:
        return 0
    labels = _labels(conn)
    made = 0
    for row in rows:
        if row["field"] != "state":
            continue
        label = labels.get(str(row["seat"]), str(row["seat"]))
        was = row["old"] or "new"
        store.add(conn, SOURCE, "seat.state", f"{row['seat']}:{row['rowid']}",
                  f"{label}: {was} → {row['new']} (by {row['actor']})", now=now)
        made += 1
    progress.advance(conn, HISTORY, int(rows[-1]["rowid"]))
    return made


def ledger(conn: sqlite3.Connection, *, now: datetime | None = None) -> int:
    after = progress.cursor(conn, LEDGER)
    rows = conn.execute("SELECT id, kind, seat, ticket, detail FROM ledger WHERE id > ? "
                        "ORDER BY id LIMIT ?", (after, BATCH)).fetchall()
    if not rows:
        return 0
    labels = _labels(conn)
    for row in rows:
        kind = str(row["kind"])
        who = labels.get(str(row["seat"]), row["seat"]) if row["seat"] else None
        about = " ".join(str(part) for part in (who, row["ticket"]) if part)
        text = f"{about}: {row['detail']}" if about else str(row["detail"])
        event_kind = kind if kind == "seat.reaped" else f"ledger.{kind}"
        store.add(conn, SOURCE, event_kind, f"ledger:{row['id']}", text, now=now)
    progress.advance(conn, LEDGER, int(rows[-1]["id"]))
    return len(rows)
