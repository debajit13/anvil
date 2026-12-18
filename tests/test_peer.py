from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from anvil.core import db
from anvil.fleet import peer, seats

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv("ANVIL_HOME", str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    for label in ("sbx-1", "sbx-2"):
        seats.create(opened, uuid=f"u-{label}", label=label, workdir="/w", model="m", effort="",
                     brief_path="/b", brief_sha="s")
    return opened


def ask(conn: sqlite3.Connection, sender: str, target: str, text: str = "which file?", *,
        reply: bool = False, at: datetime = NOW) -> peer.Message:
    message = peer.check(conn, seats.require(conn, sender), target, text, reply=reply, now=at)
    peer.record(conn, message, "held", now=at)
    return message


def test_a_question_and_its_reply(conn: sqlite3.Connection) -> None:
    question = ask(conn, "sbx-1", "sbx-2", "Do you touch calc.py?")
    assert peer.wording(question).startswith("Question from worker sbx-1: Do you touch calc.py?")
    assert 'anvil peer sbx-1 --reply' in peer.wording(question)
    answer = ask(conn, "sbx-2", "sbx-1", "No, only README.md", reply=True)
    assert peer.wording(answer) == "Reply from worker sbx-2 to your question: No, only README.md"


def test_a_reply_needs_a_recent_question(conn: sqlite3.Connection) -> None:
    with pytest.raises(peer.PeerError, match="has not asked you anything"):
        ask(conn, "sbx-2", "sbx-1", "hello", reply=True)
    ask(conn, "sbx-1", "sbx-2", at=NOW - timedelta(minutes=40))
    with pytest.raises(peer.PeerError, match="has not asked you anything"):
        ask(conn, "sbx-2", "sbx-1", "late", reply=True)


def test_three_questions_in_ten_minutes_then_no_more(conn: sqlite3.Connection) -> None:
    for minute in range(3):
        ask(conn, "sbx-1", "sbx-2", at=NOW + timedelta(minutes=minute))
    with pytest.raises(peer.PeerError, match="3 peer questions"):
        ask(conn, "sbx-1", "sbx-2", at=NOW + timedelta(minutes=4))
    assert ask(conn, "sbx-1", "sbx-2", at=NOW + timedelta(minutes=11)).text


def test_only_workers_ask_and_never_themselves(conn: sqlite3.Connection) -> None:
    with pytest.raises(peer.PeerError, match="for workers"):
        peer.check(conn, None, "sbx-2", "hi", reply=False)
    with pytest.raises(peer.PeerError, match="that is you"):
        ask(conn, "sbx-1", "sbx-1")
    with pytest.raises(peer.PeerError, match="under 1200"):
        ask(conn, "sbx-1", "sbx-2", "x" * 1300)
