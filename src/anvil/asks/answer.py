from __future__ import annotations

import sqlite3
from typing import Protocol

from anvil.asks import store
from anvil.asks.store import Answer, Ask
from anvil.events import store as events
from anvil.fleet import seats
from anvil.runtime.deliver import Delivery, Mode

SOURCE = "asks"


class Teller(Protocol):
    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery: ...


def message_for(ask: Ask, text: str) -> str:
    return (f"The owner answered your question \"{ask.title}\": {text}\n"
            "Carry on with that, and say in one line what you did with it.")


def deliver(conn: sqlite3.Connection, teller: Teller, ask: Ask, text: str, *,
            actor: str) -> str:
    seat = seats.find(conn, ask.seat) if ask.seat else None
    if seat is None or seat.is_gone:
        events.add(conn, SOURCE, "ask.answered", str(ask.id),
                   f"The owner answered ask #{ask.id} \"{ask.title}\": {text}. "
                   + (f"Its worker {seat.label} is gone; " if seat else "")
                   + "act on it or pass it on.")
        store.set_delivery(conn, ask.id, "coordinator", actor)
        return "coordinator"
    mode: Mode = "force" if ask.source == "question" else "when_idle"
    words = text if ask.source == "question" else message_for(ask, text)
    delivery = teller.deliver(seat.uuid, words, "owner", mode, 0.0)
    detail = f"{seat.label}: {delivery.outcome}"
    store.set_delivery(conn, ask.id, detail, actor)
    events.add(conn, SOURCE, "ask.delivered", str(ask.id),
               f"ask #{ask.id} answer {delivery.outcome} to {seat.label}: {text}")
    return detail


def answer(conn: sqlite3.Connection, teller: Teller, ask_id: int, given: Answer) -> Ask:
    ask = store.record_answer(conn, store.get(conn, ask_id), given)
    deliver(conn, teller, ask, ask.answer or "", actor=given.actor)
    return store.get(conn, ask.id)
