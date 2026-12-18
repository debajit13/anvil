from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Protocol

from anvil.asks import answer as answering
from anvil.asks import store as asks
from anvil.core import clock, db, switches
from anvil.core.config import Config
from anvil.fleet import reap, seats
from anvil.github.gh import GhRunner
from anvil.prs import store as pulls

ACTOR = "owner (board)"
RESUME_WORDS = "The owner resumed you from the board. Carry on where you left off."
PAUSE_NOTE = "paused by the owner from the board"
STOPPABLE = frozenset({"dispatched", "working", "pushed", "pr-open", "in-review", "blocked"})


KEPT_FOR = timedelta(hours=24)


class Controls(reap.Controls, Protocol):
    def interrupt(self, uuid: str) -> bool: ...

    def pane_text(self, uuid: str) -> str: ...

    def attach_command(self, uuid: str, read_only: bool) -> list[str]: ...


class CommandError(Exception):
    def __init__(self, status: int, title: str, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.title = title
        self.detail = detail


@dataclass(frozen=True)
class Deps:
    conn: sqlite3.Connection
    runtime: Controls
    config: Config
    gh: GhRunner


@dataclass(frozen=True)
class Outcome:
    message: str
    data: Mapping[str, Any]


Handler = Callable[[Deps, Mapping[str, Any]], Outcome]


def _text(args: Mapping[str, Any], name: str, *, required: bool = True) -> str:
    value = args.get(name)
    if isinstance(value, str) and value.strip():
        return value.strip()
    if required:
        raise CommandError(422, "missing argument", f"`{name}` is required")
    return ""


def _number(args: Mapping[str, Any], name: str) -> int | None:
    value = args.get(name)
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, int | str):
        raise CommandError(422, "bad argument", f"`{name}` must be a number")
    try:
        return int(value)
    except ValueError as problem:
        raise CommandError(422, "bad argument", f"`{name}` must be a number") from problem


def _seat(deps: Deps, args: Mapping[str, Any]) -> seats.Seat:
    try:
        return seats.require(deps.conn, _text(args, "seat"))
    except seats.SeatError as problem:
        raise CommandError(404, "no such worker", str(problem)) from problem


def ask_answer(deps: Deps, args: Mapping[str, Any]) -> Outcome:
    ask_id = _number(args, "id")
    if ask_id is None:
        raise CommandError(422, "missing argument", "`id` is required")
    given = asks.Answer(option=_number(args, "option"), words=_text(args, "words", required=False),
                        actor=ACTOR)
    try:
        done = answering.answer(deps.conn, deps.runtime, ask_id, given)
    except asks.AskError as problem:
        raise CommandError(409, "cannot answer", str(problem)) from problem
    where = done.delivery or "recorded"
    target = where.split(":")[0]
    return Outcome(f"Answer sent to {target}", {"id": done.id, "delivery": where})


def seat_send(deps: Deps, args: Mapping[str, Any]) -> Outcome:
    seat = _seat(deps, args)
    sent = deps.runtime.deliver(seat.uuid, _text(args, "text"), "owner", "when_idle", 0.0)
    return Outcome(f"Message {sent.outcome} to {seat.label}",
                   {"outcome": sent.outcome, "message": sent.message_id})


def seat_pause(deps: Deps, args: Mapping[str, Any]) -> Outcome:
    seat = _seat(deps, args)
    if seat.paused:
        return Outcome(f"{seat.label} is already paused", {})
    deps.runtime.interrupt(seat.uuid)
    seats.update(deps.conn, seat.uuid, {"paused": 1, "note": PAUSE_NOTE}, actor=ACTOR)
    return Outcome(f"Paused {seat.label}", {})


def seat_resume(deps: Deps, args: Mapping[str, Any]) -> Outcome:
    seat = _seat(deps, args)
    if not seat.paused:
        return Outcome(f"{seat.label} is not paused", {})
    seats.update(deps.conn, seat.uuid, {"paused": 0, "note": None}, actor=ACTOR)
    sent = deps.runtime.deliver(seat.uuid, RESUME_WORDS, "owner", "when_idle", 0.0)
    return Outcome(f"Resumed {seat.label}", {"outcome": sent.outcome})


def seat_kill(deps: Deps, args: Mapping[str, Any]) -> Outcome:
    seat = _seat(deps, args)
    reap_deps = reap.Deps(conn=deps.conn, runtime=deps.runtime, config=deps.config, gh=deps.gh)
    try:
        reap.kill(reap_deps, seat.uuid, forget=False)
    except seats.SeatError as problem:
        raise CommandError(409, "cannot stop", str(problem)) from problem
    return Outcome(f"Stopped {seat.label}", {})


def pr_hold(deps: Deps, args: Mapping[str, Any]) -> Outcome:
    url = _text(args, "url")
    pulls.hold(deps.conn, url, ACTOR, _text(args, "reason", required=False) or "held from board")
    return Outcome("Held the pull request", {"url": url})


def pr_unhold(deps: Deps, args: Mapping[str, Any]) -> Outcome:
    url = _text(args, "url")
    pulls.unhold(deps.conn, url)
    return Outcome("Released the hold", {"url": url})


def merge_switch(value: str) -> Handler:
    def flip(deps: Deps, _args: Mapping[str, Any]) -> Outcome:
        switches.put(deps.conn, switches.MERGE, value)
        return Outcome(f"Merging {'on' if value == switches.ON else 'off'}", {"merge": value})
    return flip


def stop_all(deps: Deps, args: Mapping[str, Any]) -> Outcome:
    stopped = stop_fleet(deps)
    if args.get("merge_off", True):
        switches.put(deps.conn, switches.MERGE, switches.OFF)
    return Outcome(f"Stopped {len(stopped)} workers", {"stopped": stopped})


def stop_fleet(deps: Deps) -> list[str]:
    stopped: list[str] = []
    reap_deps = reap.Deps(conn=deps.conn, runtime=deps.runtime, config=deps.config, gh=deps.gh)
    for seat in seats.all_seats(deps.conn):
        if seat.state not in STOPPABLE or seat.is_gone:
            continue
        try:
            reap.kill(reap_deps, seat.uuid, forget=False)
        except seats.SeatError:
            continue
        stopped.append(seat.label)
    return stopped


HANDLERS: dict[str, Handler] = {
    "ask.answer": ask_answer, "seat.send": seat_send, "seat.pause": seat_pause,
    "seat.resume": seat_resume, "seat.kill": seat_kill, "pr.hold": pr_hold,
    "pr.unhold": pr_unhold, "merge.on": merge_switch(switches.ON),
    "merge.off": merge_switch(switches.OFF), "stop.all": stop_all,
}


@dataclass(frozen=True)
class Reply:
    status: int
    body: Mapping[str, Any]


def problem(status: int, title: str, detail: str) -> Reply:
    return Reply(status, {"type": "about:blank", "title": title, "status": status,
                          "detail": detail})


def _remembered(conn: sqlite3.Connection, key: str) -> Reply | None:
    row = conn.execute("SELECT status, result FROM commands WHERE idempotency_key = ? "
                       "AND at > ?", (key, clock.stamp(clock.utc_now() - KEPT_FOR))).fetchone()
    if row is None:
        return None
    return Reply(int(row["status"]), json.loads(row["result"]))


def _remember(conn: sqlite3.Connection, key: str, name: str, args: Mapping[str, Any],
              reply: Reply) -> None:
    with db.transaction(conn):
        conn.execute("INSERT OR REPLACE INTO commands (idempotency_key, name, body, result, "
                     "status, at) VALUES (?, ?, ?, ?, ?, ?)",
                     (key, name, json.dumps(dict(args)), json.dumps(dict(reply.body)),
                      reply.status, clock.stamp()))


def run(deps: Deps, name: str, args: Mapping[str, Any], key: str | None) -> Reply:
    if not key:
        return problem(428, "idempotency key required", "send an Idempotency-Key header")
    earlier = _remembered(deps.conn, key)
    if earlier is not None:
        return earlier
    handler = HANDLERS.get(name)
    if handler is None:
        reply = problem(404, "unknown command", f"no command named `{name}`")
    else:
        try:
            done = handler(deps, args)
            reply = Reply(200, {"ok": True, "message": done.message, **done.data})
        except CommandError as failed:
            reply = problem(failed.status, failed.title, failed.detail)
    _remember(deps.conn, key, name, args, reply)
    return reply
