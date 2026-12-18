from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from typing import cast

from anvil.core import clock, db

TITLE_CHARS = 80
TICKET_KEY = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")
PR_NUMBER = re.compile(r"(?:#\d+|\bPR\s*\d+\b|/pull/\d+)", re.I)
PATH_LIKE = re.compile(r"(?:\S+/\S+|\b\S+\.(?:py|ts|tsx|js|md|toml|json|ya?ml|sql|sh)\b)")
STATUSES = ("open", "answered", "archived")


class AskError(Exception):
    pass


@dataclass(frozen=True)
class Draft:
    title: str
    why: str
    options: tuple[str, ...]
    recommended: int | None = None
    body: str = ""
    details: str = ""
    links: tuple[str, ...] = ()
    importance: int = 2
    urgency: int = 2
    seat: str | None = None
    ticket: str | None = None
    source: str = "cli"
    key: str | None = None


@dataclass(frozen=True)
class Ask:
    id: int
    seat: str | None
    ticket: str | None
    title: str
    body: str
    why: str
    details: str
    options: tuple[str, ...]
    recommended: int | None
    links: tuple[str, ...]
    importance: int
    urgency: int
    status: str
    answer: str | None
    delivery: str | None
    source: str
    key: str | None
    supersedes: int | None
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Act:
    id: int
    ask: int
    act: str
    actor: str
    detail: str | None
    at: str


@dataclass(frozen=True)
class Answer:
    option: int | None
    words: str = ""
    actor: str = "owner"
    extra: dict[str, str] = field(default_factory=dict[str, str])

    def text(self, ask: Ask) -> str:
        chosen = ask.options[self.option - 1] if self.option else ""
        if chosen and self.words:
            return f"{chosen}. {self.words}"
        return chosen or self.words


def problems(draft: Draft) -> list[str]:
    found: list[str] = []
    title = draft.title.strip()
    if draft.source != "cli":
        return found
    if not title:
        found.append("the question is empty")
    if len(title) > TITLE_CHARS:
        found.append(f"the question is {len(title)} characters; keep it to {TITLE_CHARS}")
    if not title.endswith("?"):
        found.append("the question must end with ?")
    key = TICKET_KEY.search(title)
    if key:
        found.append(f"take \"{key.group(0)}\" out of the question text; the ticket goes in "
                     "--ticket (a worker's own ticket is filled in for it)")
    pr = PR_NUMBER.search(title)
    if pr:
        found.append(f"take \"{pr.group(0)}\" out of the question text; put the link in --link")
    path = PATH_LIKE.search(title)
    if path:
        found.append(f"take \"{path.group(0)}\" out of the question text; put it in --details")
    if not draft.why.strip():
        found.append("--why is required: say why this needs the owner")
    if len([o for o in draft.options if o.strip()]) < 2:
        found.append("give at least two --option choices")
    if draft.recommended is not None and not 1 <= draft.recommended <= len(draft.options):
        found.append(f"--recommend must be between 1 and {len(draft.options)}")
    return found


def _ask(row: sqlite3.Row) -> Ask:
    return Ask(id=row["id"], seat=row["seat"], ticket=row["ticket"], title=row["title"],
               body=row["body"] or "", why=row["why"], details=row["details"] or "",
               options=tuple(json.loads(row["options"])), recommended=row["recommended"],
               links=tuple(json.loads(row["links"] or "[]")), importance=row["importance"],
               urgency=row["urgency"], status=row["status"], answer=row["answer"],
               delivery=row["delivery"], source=row["source"], key=row["key"],
               supersedes=row["supersedes"], created_at=row["created_at"],
               updated_at=row["updated_at"])


def act(conn: sqlite3.Connection, ask_id: int, name: str, actor: str,
        detail: str | None = None) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO ask_acts (ask, act, actor, detail, at) VALUES (?, ?, ?, ?, ?)",
                     (ask_id, name, actor, detail, clock.stamp()))


def file(conn: sqlite3.Connection, draft: Draft, *, actor: str = "cli") -> Ask:
    found = problems(draft)
    if found:
        raise AskError("; ".join(found))
    at = clock.stamp()
    with db.transaction(conn):
        superseded = None
        if draft.key:
            row = conn.execute("SELECT id FROM asks WHERE key = ? AND status = 'open'",
                               (draft.key,)).fetchone()
            if row is not None:
                superseded = int(row["id"])
                conn.execute("UPDATE asks SET status = 'archived', updated_at = ? WHERE id = ?",
                             (at, superseded))
                conn.execute("INSERT INTO ask_acts (ask, act, actor, detail, at) "
                             "VALUES (?, 'superseded', ?, NULL, ?)", (superseded, actor, at))
        cursor = conn.execute(
            "INSERT INTO asks (seat, ticket, title, body, why, details, options, recommended, "
            "links, importance, urgency, status, source, key, supersedes, created_at, "
            "updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?)",
            (draft.seat, draft.ticket, draft.title.strip(), draft.body, draft.why.strip(),
             draft.details, json.dumps(list(draft.options)), draft.recommended,
             json.dumps(list(draft.links)), draft.importance, draft.urgency, draft.source,
             draft.key, superseded, at, at))
        ask_id = int(cursor.lastrowid or 0)
        conn.execute("INSERT INTO ask_acts (ask, act, actor, detail, at) "
                     "VALUES (?, 'filed', ?, ?, ?)", (ask_id, actor, draft.source, at))
    return get(conn, ask_id)


def get(conn: sqlite3.Connection, ask_id: int) -> Ask:
    row = conn.execute("SELECT * FROM asks WHERE id = ?", (ask_id,)).fetchone()
    if row is None:
        raise AskError(f"no ask #{ask_id}")
    return _ask(row)


def listed(conn: sqlite3.Connection, *, status: str | None = "open") -> list[Ask]:
    if status is None:
        rows = conn.execute("SELECT * FROM asks ORDER BY id DESC LIMIT 200")
    else:
        rows = conn.execute("SELECT * FROM asks WHERE status = ? ORDER BY urgency DESC, "
                            "importance DESC, id", (status,))
    return [_ask(r) for r in rows]


def acts(conn: sqlite3.Connection, ask_id: int) -> list[Act]:
    rows = conn.execute("SELECT * FROM ask_acts WHERE ask = ? ORDER BY id", (ask_id,))
    return [Act(r["id"], r["ask"], r["act"], r["actor"], r["detail"], r["at"]) for r in rows]


def record_answer(conn: sqlite3.Connection, ask: Ask, answer: Answer) -> Ask:
    if ask.status != "open":
        raise AskError(f"ask #{ask.id} is {ask.status}, not open")
    if answer.option is not None and not 1 <= answer.option <= len(ask.options):
        raise AskError(f"option must be between 1 and {len(ask.options)}")
    text = answer.text(ask)
    if not text.strip():
        raise AskError("an answer needs an option or some words")
    at = clock.stamp()
    with db.transaction(conn):
        conn.execute("UPDATE asks SET status = 'answered', answer = ?, updated_at = ? "
                     "WHERE id = ?", (text, at, ask.id))
        conn.execute("INSERT INTO ask_acts (ask, act, actor, detail, at) "
                     "VALUES (?, 'answered', ?, ?, ?)", (ask.id, answer.actor, text, at))
    return get(conn, ask.id)


def set_delivery(conn: sqlite3.Connection, ask_id: int, delivery: str, actor: str) -> None:
    at = clock.stamp()
    with db.transaction(conn):
        conn.execute("UPDATE asks SET delivery = ?, updated_at = ? WHERE id = ?",
                     (delivery, at, ask_id))
        conn.execute("INSERT INTO ask_acts (ask, act, actor, detail, at) "
                     "VALUES (?, 'delivered', ?, ?, ?)", (ask_id, actor, delivery, at))


def archive(conn: sqlite3.Connection, ask_id: int, actor: str, why: str = "") -> Ask:
    at = clock.stamp()
    with db.transaction(conn):
        conn.execute("UPDATE asks SET status = 'archived', updated_at = ? WHERE id = ?",
                     (at, ask_id))
        conn.execute("INSERT INTO ask_acts (ask, act, actor, detail, at) "
                     "VALUES (?, 'archived', ?, ?, ?)", (ask_id, actor, why or None, at))
    return get(conn, ask_id)


def last_answered_at(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT MAX(at) AS at FROM ask_acts WHERE act = 'answered'").fetchone()
    return row["at"] if row is not None else None


def open_by_key(conn: sqlite3.Connection, key: str) -> Ask | None:
    row = conn.execute("SELECT * FROM asks WHERE key = ? AND status = 'open'", (key,)).fetchone()
    return _ask(row) if row is not None else None


def close_by_key(conn: sqlite3.Connection, key: str, *, actor: str = "anvild") -> Ask | None:
    found = open_by_key(conn, key)
    if found is None:
        return None
    return archive(conn, found.id, actor, "answered in the worker's session")


def file_question(conn: sqlite3.Connection, fields: dict[str, object]) -> Ask:
    raw = fields.get("options")
    options = tuple(str(o) for o in cast(tuple[object, ...], raw)) \
        if isinstance(raw, tuple) else ()
    draft = Draft(title=str(fields["title"]), why=str(fields["why"]), options=options,
                  body=str(fields.get("body", "")), details=str(fields.get("details", "")),
                  seat=str(fields["seat"]), key=str(fields["key"]), source="question",
                  urgency=3)
    return file(conn, draft, actor="anvild")
