from __future__ import annotations

import sqlite3
from datetime import datetime

from anvil.core import jsonish
from anvil.core.jsonish import Obj
from anvil.events import progress, store

SOURCE = "hooks"
NAME = "questions.hooks"
QUESTION_TOOL = "AskUserQuestion"
OPTION_CHARS = 120


def describe(label: str, tool_input: Obj) -> str:
    parts: list[str] = []
    for question in map(jsonish.as_obj, jsonish.items(tool_input, "questions")):
        header = jsonish.text(question, "header")
        asked = jsonish.text(question, "question")
        options = [jsonish.text(jsonish.as_obj(o), "label")[:OPTION_CHARS]
                   for o in jsonish.items(question, "options")]
        lead = f"({header}) " if header else ""
        choice = f" Options: {' / '.join(o for o in options if o)}." if options else ""
        parts.append(f"{lead}{asked}{choice}")
    body = " | ".join(parts) or "(no question text)"
    return (f"{label} asks: {body} The dialog is open: `anvil send {label} --force "
            f"\"<answer>\"` closes it and types the answer; or leave it to the owner.")


def collect(conn: sqlite3.Connection, *, now: datetime | None = None) -> int:
    after = progress.cursor(conn, NAME)
    newest = conn.execute("SELECT COALESCE(MAX(id), 0) AS top FROM hook_events").fetchone()
    rows = conn.execute(
        "SELECT h.id, h.session_id, h.payload, s.label FROM hook_events h "
        "JOIN seats s ON s.uuid = h.session_id WHERE h.id > ? AND h.id <= ? "
        "AND h.event = 'PreToolUse' AND h.payload LIKE ? ORDER BY h.id",
        (after, int(newest["top"]), f'%"{QUESTION_TOOL}"%')).fetchall()
    made = 0
    for row in rows:
        payload = jsonish.loads_obj(str(row["payload"])) or {}
        if jsonish.text(payload, "tool_name") != QUESTION_TOOL:
            continue
        use = jsonish.text(payload, "tool_use_id") or str(row["id"])
        store.add(conn, SOURCE, "seat.question", f"{row['session_id']}:{use}",
                  describe(str(row["label"]), jsonish.obj(payload, "tool_input")), now=now)
        made += 1
    progress.advance(conn, NAME, int(newest["top"]))
    return made
