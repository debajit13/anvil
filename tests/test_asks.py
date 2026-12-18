from __future__ import annotations

import dataclasses
import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from anvil.asks import answer as answering
from anvil.asks import rules
from anvil.asks import store as asks
from anvil.core import db, paths
from anvil.events import store as events
from anvil.events.producers import questions
from anvil.fleet import seats
from anvil.runtime.deliver import Delivery, Mode

GOOD = asks.Draft(title="Should divide by zero raise ValueError?",
                  why="The ticket leaves the zero case to the owner",
                  options=("Raise ValueError", "Raise ZeroDivisionError", "Return None"),
                  recommended=1)


@dataclass
class Teller:
    sent: list[tuple[str, str, str]] = field(default_factory=list[tuple[str, str, str]])

    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery:
        self.sent.append((uuid, text, mode))
        return Delivery("delivered", len(self.sent), "")


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[sqlite3.Connection]:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    connection = db.open_db()
    db.migrate(connection)
    yield connection
    connection.close()


def make_seat(conn: sqlite3.Connection, uuid: str = "s-1", label: str = "w1") -> seats.Seat:
    return seats.create(conn, uuid=uuid, label=label, workdir="/", model="m", effort="",
                        brief_path="/b", brief_sha="s", placement={})


@pytest.mark.parametrize(("change", "problem"), [
    ({"title": "Should we raise?" + " very" * 20}, "keep it to 80"),
    ({"title": "Raise ValueError"}, "must end with ?"),
    ({"title": "Should SBX-3 raise?"}, 'take "SBX-3" out of the question text'),
    ({"title": "Should SBX-3 raise?", "ticket": "SBX-3"}, "the ticket goes in --ticket"),
    ({"title": "Should #4 merge?"}, 'take "#4" out'),
    ({"title": "Should calc.py raise?"}, 'take "calc.py" out'),
    ({"why": " "}, "--why is required"),
    ({"options": ("Only one",)}, "at least two"),
    ({"recommended": 4}, "--recommend must be between 1 and 3"),
])
def test_a_bad_ask_is_refused_with_the_reason(change: dict[str, object], problem: str) -> None:
    draft = dataclasses.replace(GOOD, **change)
    assert any(problem in found for found in asks.problems(draft))


def test_a_good_ask_is_filed_with_a_filed_act(conn: sqlite3.Connection) -> None:
    filed = asks.file(conn, GOOD)
    assert filed.status == "open"
    assert filed.options[0] == "Raise ValueError"
    assert [a.act for a in asks.acts(conn, filed.id)] == ["filed"]


def test_the_act_log_cannot_be_rewritten(conn: sqlite3.Connection) -> None:
    filed = asks.file(conn, GOOD)
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("UPDATE ask_acts SET actor = 'x' WHERE ask = ?", (filed.id,))
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        conn.execute("DELETE FROM ask_acts WHERE ask = ?", (filed.id,))


def test_a_new_ask_with_the_same_key_supersedes_the_old(conn: sqlite3.Connection) -> None:
    first = asks.file(conn, dataclasses.replace(GOOD, key="zero"))
    second = asks.file(conn, dataclasses.replace(GOOD, key="zero"))
    assert asks.get(conn, first.id).status == "archived"
    assert second.supersedes == first.id
    assert [a.id for a in asks.listed(conn)] == [second.id]


def test_answering_types_the_answer_into_the_seat_that_asked(conn: sqlite3.Connection) -> None:
    seat = make_seat(conn)
    filed = asks.file(conn, dataclasses.replace(GOOD, seat=seat.uuid))
    teller = Teller()
    done = answering.answer(conn, teller, filed.id, asks.Answer(option=1, words="with a message"))
    assert done.status == "answered"
    assert done.answer == "Raise ValueError. with a message"
    uuid, text, mode = teller.sent[0]
    assert (uuid, mode) == (seat.uuid, "when_idle")
    assert "Raise ValueError" in text
    assert [a.act for a in asks.acts(conn, filed.id)] == ["filed", "answered", "delivered"]


def test_an_answer_for_a_gone_seat_wakes_the_coordinator(conn: sqlite3.Connection) -> None:
    seat = make_seat(conn)
    conn.execute("UPDATE seats SET live_status = 'gone' WHERE uuid = ?", (seat.uuid,))
    conn.commit()
    filed = asks.file(conn, dataclasses.replace(GOOD, seat=seat.uuid))
    teller = Teller()
    done = answering.answer(conn, teller, filed.id, asks.Answer(option=2))
    assert teller.sent == []
    assert done.delivery == "coordinator"
    woke = [e for e in events.listed(conn) if e.kind == "ask.answered"]
    assert woke
    assert woke[0].verdict == "wake"


def test_an_answered_ask_cannot_be_answered_again(conn: sqlite3.Connection) -> None:
    filed = asks.file(conn, GOOD)
    answering.answer(conn, Teller(), filed.id, asks.Answer(option=1))
    with pytest.raises(asks.AskError, match="answered, not open"):
        answering.answer(conn, Teller(), filed.id, asks.Answer(option=2))


def test_a_standing_permission_matches_the_question(conn: sqlite3.Connection) -> None:
    rules.add_preauth(conn, "sandbox", "divide by zero raises ValueError",
                      "always raise ValueError")
    found = rules.matches(conn, "Should divide by zero raise ValueError?")
    assert [m.kind for m in found] == ["preauth"]
    assert rules.matches(conn, "Which colour is the button?") == []


def test_a_recorded_decision_matches_the_question(conn: sqlite3.Connection) -> None:
    rules.add_decision(conn, "merging", "docs-only PRs merge without a picture",
                       "apply to README changes", "no picture for docs")
    assert rules.matches(conn, "Do docs-only PRs need a picture?")[0].kind == "decided"


def question_row(conn: sqlite3.Connection, seat: str, event: str, use: str = "tu1") -> None:
    payload = {"session_id": seat, "tool_name": "AskUserQuestion", "tool_use_id": use,
               "tool_input": {"questions": [{
                   "question": "Which base branch should I use?", "header": "Base",
                   "options": [{"label": "main", "description": "the default"},
                               {"label": "dev", "description": "the next release"}]}]}}
    conn.execute("INSERT INTO hook_events (session_id, event, payload, at) VALUES (?, ?, ?, ?)",
                 (seat, event, json.dumps(payload), "2026-12-17T10:00:00.000Z"))
    conn.commit()


def collect(conn: sqlite3.Connection) -> int:
    return questions.collect(conn, file_ask=lambda f: asks.file_question(conn, f),
                             close_ask=lambda k: asks.close_by_key(conn, k))


def test_a_question_dialog_is_filed_as_an_ask_and_closed_when_answered_in_place(
        conn: sqlite3.Connection) -> None:
    seat = make_seat(conn)
    question_row(conn, seat.uuid, "PreToolUse")
    assert collect(conn) == 1
    filed = asks.listed(conn)
    assert [(a.title, a.options, a.source) for a in filed] == [
        ("Which base branch should I use?", ("main", "dev"), "question")]
    assert "the next release" in filed[0].details
    question_row(conn, seat.uuid, "PostToolUse")
    collect(conn)
    assert asks.listed(conn) == []
    assert asks.get(conn, filed[0].id).status == "archived"


def test_a_question_ask_is_answered_by_forcing_the_dialog(conn: sqlite3.Connection) -> None:
    seat = make_seat(conn)
    question_row(conn, seat.uuid, "PreToolUse")
    collect(conn)
    ask = asks.listed(conn)[0]
    teller = Teller()
    answering.answer(conn, teller, ask.id, asks.Answer(option=2))
    assert teller.sent == [(seat.uuid, "dev", "force")]
