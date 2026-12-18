from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta

from anvil.core import clock, db
from anvil.fleet import seats

WINDOW = timedelta(minutes=10)
LIMIT = 3
REPLY_WINDOW = timedelta(minutes=30)
MAX_TEXT = 1200


class PeerError(Exception):
    pass


@dataclass(frozen=True)
class Message:
    sender: str
    target: seats.Seat
    text: str
    reply: bool


def _sent_lately(conn: sqlite3.Connection, sender: str, now: datetime) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM peer_messages WHERE sender = ? AND reply = 0 "
                       "AND at >= ?", (sender, clock.stamp(now - WINDOW))).fetchone()
    return int(row["n"])


def _was_asked(conn: sqlite3.Connection, sender: str, target: str, now: datetime) -> bool:
    row = conn.execute("SELECT 1 FROM peer_messages WHERE sender = ? AND target = ? AND "
                       "reply = 0 AND at >= ? LIMIT 1",
                       (target, sender, clock.stamp(now - REPLY_WINDOW))).fetchone()
    return row is not None


def check(conn: sqlite3.Connection, sender: seats.Seat | None, target_name: str, text: str, *,
          reply: bool, now: datetime | None = None) -> Message:
    moment = now or clock.utc_now()
    if sender is None:
        raise PeerError("anvil peer is for workers talking to each other; the coordinator and "
                        "the owner use `anvil send`")
    target = seats.require(conn, target_name)
    if target.uuid == sender.uuid:
        raise PeerError("that is you")
    if target.is_gone:
        raise PeerError(f"{target.label} is not running")
    body = text.strip()
    if not body:
        raise PeerError("say something")
    if len(body) > MAX_TEXT:
        raise PeerError(f"keep it under {MAX_TEXT} characters; put detail in a file and name it")
    if reply and not _was_asked(conn, sender.label, target.label, moment):
        raise PeerError(f"{target.label} has not asked you anything in the last 30 minutes; "
                        "send a question without --reply")
    if not reply and _sent_lately(conn, sender.label, moment) >= LIMIT:
        raise PeerError(f"you sent {LIMIT} peer questions in the last 10 minutes; wait, or ask "
                        "the coordinator")
    return Message(sender.label, target, body, reply)


def wording(message: Message) -> str:
    if message.reply:
        return f"Reply from worker {message.sender} to your question: {message.text}"
    return (f"Question from worker {message.sender}: {message.text}\n"
            f"Answer briefly with `anvil peer {message.sender} --reply \"<answer>\"` when your "
            "current step is done, then carry on with your own task.")


def record(conn: sqlite3.Connection, message: Message, outcome: str,
           now: datetime | None = None) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO peer_messages (at, sender, target, reply, text, outcome) "
                     "VALUES (?, ?, ?, ?, ?, ?)",
                     (clock.stamp(now), message.sender, message.target.label,
                      int(message.reply), message.text, outcome))
