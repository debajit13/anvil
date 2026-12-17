from __future__ import annotations

import sqlite3
from collections.abc import Callable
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


TITLE_CHARS = 80


def ask_draft(seat_uuid: str, label: str, use: str, tool_input: Obj) -> dict[str, object] | None:
    questions = [jsonish.as_obj(q) for q in jsonish.items(tool_input, "questions")]
    if not questions:
        return None
    first = questions[0]
    asked = jsonish.text(first, "question").strip() or "(no question text)"
    title = asked if len(asked) <= TITLE_CHARS else asked[:TITLE_CHARS - 1] + "…"
    options = [jsonish.text(jsonish.as_obj(o), "label")[:OPTION_CHARS]
               for o in jsonish.items(first, "options")]
    details = "\n".join(
        f"- {jsonish.text(jsonish.as_obj(o), 'label')}: "
        f"{jsonish.text(jsonish.as_obj(o), 'description')}"
        for o in jsonish.items(first, "options"))
    return {"title": title, "options": tuple(o for o in options if o),
            "why": f"{label} opened a question dialog and is waiting for the answer",
            "body": asked, "details": details, "seat": seat_uuid,
            "key": f"q:{seat_uuid}:{use}", "source": "question"}


def collect(conn: sqlite3.Connection, *, now: datetime | None = None,
            file_ask: Callable[[dict[str, object]], object] | None = None,
            close_ask: Callable[[str], object] | None = None) -> int:
    after = progress.cursor(conn, NAME)
    newest = conn.execute("SELECT COALESCE(MAX(id), 0) AS top FROM hook_events").fetchone()
    rows = conn.execute(
        "SELECT h.id, h.session_id, h.event, h.payload, s.label FROM hook_events h "
        "JOIN seats s ON s.uuid = h.session_id WHERE h.id > ? AND h.id <= ? "
        "AND h.event IN ('PreToolUse', 'PostToolUse') AND h.payload LIKE ? ORDER BY h.id",
        (after, int(newest["top"]), f'%"{QUESTION_TOOL}"%')).fetchall()
    made = 0
    for row in rows:
        payload = jsonish.loads_obj(str(row["payload"])) or {}
        if jsonish.text(payload, "tool_name") != QUESTION_TOOL:
            continue
        use = jsonish.text(payload, "tool_use_id") or str(row["id"])
        session = str(row["session_id"])
        if row["event"] == "PostToolUse":
            if close_ask is not None:
                close_ask(f"q:{session}:{use}")
            continue
        tool_input = jsonish.obj(payload, "tool_input")
        store.add(conn, SOURCE, "seat.question", f"{session}:{use}",
                  describe(str(row["label"]), tool_input), now=now)
        draft = ask_draft(session, str(row["label"]), use, tool_input)
        if file_ask is not None and draft is not None:
            file_ask(draft)
        made += 1
    progress.advance(conn, NAME, int(newest["top"]))
    return made
