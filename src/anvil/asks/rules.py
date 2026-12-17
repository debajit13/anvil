from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from anvil.core import clock, db

WORD = re.compile(r"[a-z0-9]+")
STOP = frozenset({
    "a", "an", "and", "are", "be", "can", "do", "does", "for", "from", "how", "i", "if", "in",
    "is", "it", "of", "on", "or", "our", "should", "so", "that", "the", "this", "to", "we",
    "what", "when", "which", "who", "why", "will", "with", "you", "your",
})
MATCH_SHARE = 0.6


@dataclass(frozen=True)
class Match:
    kind: str
    id: int
    text: str
    quote: str
    share: float


def words(text: str) -> set[str]:
    return {w for w in WORD.findall(text.lower()) if w not in STOP and len(w) > 2}


def share(question: str, rule: str) -> float:
    wanted = words(question)
    if not wanted:
        return 0.0
    return len(wanted & words(rule)) / len(wanted)


def add_preauth(conn: sqlite3.Connection, scope: str, rule: str, quote: str) -> int:
    with db.transaction(conn):
        cursor = conn.execute("INSERT INTO preauth (scope, rule, quote, granted_at) "
                              "VALUES (?, ?, ?, ?)", (scope, rule, quote, clock.stamp()))
    return int(cursor.lastrowid or 0)


def add_decision(conn: sqlite3.Connection, topic: str, decision: str, how_to_apply: str,
                 quote: str) -> int:
    with db.transaction(conn):
        cursor = conn.execute("INSERT INTO decisions (topic, decision, how_to_apply, quote, at) "
                              "VALUES (?, ?, ?, ?, ?)",
                              (topic, decision, how_to_apply, quote, clock.stamp()))
    return int(cursor.lastrowid or 0)


def matches(conn: sqlite3.Connection, question: str, *,
            threshold: float = MATCH_SHARE) -> list[Match]:
    found: list[Match] = []
    for row in conn.execute("SELECT id, scope, rule, quote FROM preauth"):
        text = f"{row['scope']}: {row['rule']}"
        score = share(question, text)
        if score >= threshold:
            found.append(Match("preauth", row["id"], text, row["quote"], score))
    for row in conn.execute("SELECT id, topic, decision, how_to_apply, quote FROM decisions"):
        text = f"{row['topic']}: {row['decision']}"
        score = share(question, f"{text} {row['how_to_apply'] or ''}")
        if score >= threshold:
            found.append(Match("decided", row["id"], text, row["quote"] or "", score))
    return sorted(found, key=lambda m: -m.share)


def listed(conn: sqlite3.Connection, kind: str) -> list[tuple[int, str, str]]:
    if kind == "preauth":
        rows = conn.execute("SELECT id, scope || ': ' || rule AS text, quote FROM preauth")
    else:
        rows = conn.execute("SELECT id, topic || ': ' || decision AS text, quote FROM decisions")
    return [(r["id"], r["text"], r["quote"] or "") for r in rows]
