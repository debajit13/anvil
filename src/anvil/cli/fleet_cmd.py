from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from anvil.cli.common import USAGE_ERROR, help_handler
from anvil.core import config as configuration
from anvil.core import db
from anvil.core.clock import SystemClock
from anvil.fleet import board, seats, spawn
from anvil.runtime import claude_tmux
from anvil.runtime.claude_tmux import TmuxClaudeRuntime
from anvil.runtime.deliver import Delivery, Mode

SEAT_ENV = "ANVIL_SEAT"
TIMED_OUT = 1
GONE_EXIT = 3
LIST_COLUMNS = ("label", "state", "live_status", "live_source", "assistant_count", "model",
                "note")


class Fleet:
    def __init__(self) -> None:
        self.config = configuration.load().config
        self.conn: sqlite3.Connection = db.open_db()
        db.migrate(self.conn)
        self.clock = SystemClock()
        self.runtime: TmuxClaudeRuntime = claude_tmux.build(self.config.runtime, self.conn,
                                                            self.clock)

    def seat(self, name: str) -> seats.Seat:
        return seats.require(self.conn, name)

    def caller_label(self) -> str | None:
        uuid = os.environ.get(SEAT_ENV)
        found = seats.find(self.conn, uuid) if uuid else None
        return found.label if found else None

    def close(self) -> None:
        self.conn.close()


def register(commands: Any) -> None:
    _spawn_parser(commands)
    _list_parser(commands)
    _send_parser(commands)
    _wait_parser(commands)
    _set_parser(commands)
    _attach_parser(commands)
    _kill_parser(commands)
    _messages_parser(commands)


def _spawn_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "spawn", help="start a worker on a task")
    parser.add_argument("label", help="the worker's name on the board")
    task = parser.add_mutually_exclusive_group(required=True)
    task.add_argument("--task", help="the task text")
    task.add_argument("--task-file", type=Path, help="a file holding the task")
    parser.add_argument("--cwd", type=Path, default=Path.cwd(),
                        help="the directory the worker works in (default: here)")
    parser.add_argument("--model", help="the model (default: the mid model in config)")
    parser.set_defaults(handler=run_spawn)


def _list_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser("list", help="show the board")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.add_argument("--all", action="store_true", help="include seats that are gone")
    parser.set_defaults(handler=run_list)


def _send_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "send", help="type a message into a worker",
        description="Types the message when the worker is free; otherwise holds it and "
                    "delivers it at the worker's next idle prompt.")
    parser.add_argument("label")
    parser.add_argument("text", nargs="?", help="the message")
    parser.add_argument("--file", type=Path, help="read the message from a file")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--when-idle", action="store_true",
                      help="wait for the worker to be free before typing")
    mode.add_argument("--force", action="store_true",
                      help="type now even if the worker is busy (never over a draft)")
    mode.add_argument("--hold", action="store_true", help="only queue it")
    parser.add_argument("--timeout", type=float, default=300.0,
                        help="seconds --when-idle waits before holding (default 300)")
    parser.set_defaults(handler=run_send)


def _wait_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "wait", help="wait for a worker's turn to end, or with --done for it to finish")
    parser.add_argument("label")
    parser.add_argument("--done", action="store_true",
                        help="wait until it has declared the task complete")
    parser.add_argument("--timeout", type=float, default=600.0,
                        help="seconds to wait (default 600)")
    parser.set_defaults(handler=run_wait)


def _set_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "set", help="update a board row; workers run `anvil set self key=value`")
    parser.add_argument("target", help="`self`, or a label")
    parser.add_argument("assignments", nargs="+", metavar="key=value")
    parser.set_defaults(handler=run_set)


def _attach_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "attach", help="open a worker's terminal")
    parser.add_argument("label")
    parser.add_argument("--watch", action="store_true", help="read-only")
    parser.set_defaults(handler=run_attach)


def _kill_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser("kill", help="stop a worker")
    parser.add_argument("label")
    parser.add_argument("--forget", action="store_true", help="also remove its board row")
    parser.set_defaults(handler=run_kill)


def _messages_parser(commands: Any) -> None:
    group: argparse.ArgumentParser = commands.add_parser("messages",
                                                         help="typed and held messages")
    sub = group.add_subparsers(title="messages commands", metavar="<action>")
    listing = sub.add_parser("list", help="recent messages and their status")
    listing.add_argument("--json", action="store_true")
    listing.set_defaults(handler=run_messages_list)
    flush = sub.add_parser("flush", help="deliver held messages to idle workers now")
    flush.set_defaults(handler=run_messages_flush)
    group.set_defaults(handler=help_handler(group))


def _fail(message: str, code: int = 1) -> int:
    print(f"anvil: {message}", file=sys.stderr)
    return code


def run_spawn(args: argparse.Namespace) -> int:
    task = args.task if args.task is not None else args.task_file.read_text()
    fleet = Fleet()
    try:
        made = spawn.spawn(fleet.conn, fleet.runtime, fleet.config,
                           spawn.Request(args.label, task, args.cwd, args.model))
    except (spawn.SpawnError, seats.SeatError) as problem:
        return _fail(str(problem))
    finally:
        fleet.close()
    print(f"spawned {made.seat.label} ({made.seat.uuid}) model {made.seat.model}")
    print(f"  brief  {made.brief_path}")
    return 0


def run_list(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        ticked = board.tick(fleet.conn, fleet.runtime)
    finally:
        fleet.close()
    shown = [s for s in ticked.seats if args.all or not s.is_gone]
    if args.json:
        print(json.dumps([asdict(s) for s in shown], indent=2))
        return 0
    print(render_table(shown))
    for delivery in ticked.delivered:
        print(f"delivered held message {delivery.message_id}: {delivery.outcome}")
    return 0


def render_table(rows: list[seats.Seat]) -> str:
    if not rows:
        return "no seats"
    cells = [[_cell(getattr(seat, column)) for column in LIST_COLUMNS] for seat in rows]
    header = ["LABEL", "STATE", "LIVE", "SOURCE", "MSGS", "MODEL", "NOTE"]
    widths = [max(len(h), *(len(row[i]) for row in cells)) for i, h in enumerate(header)]
    lines = ["  ".join(h.ljust(w) for h, w in zip(header, widths, strict=True))]
    lines += ["  ".join(c.ljust(w) for c, w in zip(row, widths, strict=True)).rstrip()
              for row in cells]
    return "\n".join(lines)


def _cell(value: object) -> str:
    text = "-" if value is None else str(value)
    return text if len(text) <= 48 else text[:47] + "…"


def _send_mode(args: argparse.Namespace) -> tuple[Mode, float]:
    if args.force:
        return "force", 0.0
    if args.hold:
        return "hold", 0.0
    return "when_idle", args.timeout if args.when_idle else 0.0


def run_send(args: argparse.Namespace) -> int:
    if (args.text is None) == (args.file is None):
        return _fail("give the message as TEXT or --file, not both", USAGE_ERROR)
    text = args.text if args.text is not None else args.file.read_text()
    mode, timeout = _send_mode(args)
    fleet = Fleet()
    try:
        target = fleet.seat(args.label)
        sent = fleet.runtime.deliver(target.uuid, text, fleet.caller_label(), mode,
                                     timeout=timeout)
    except seats.SeatError as problem:
        return _fail(str(problem))
    finally:
        fleet.close()
    return report_delivery(target.label, sent)


def report_delivery(label: str, sent: Delivery) -> int:
    relay = f" via {sent.relay_path}" if sent.relay_path else ""
    print(f"{label}: {sent.outcome} (message {sent.message_id}){relay}: {sent.detail}")
    return 0 if sent.outcome in ("delivered", "held") else 1


def run_wait(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        target = fleet.seat(args.label)
        until = board.finished if args.done else board.turn_ended
        seat = board.wait_for(fleet.conn, fleet.runtime, fleet.clock, target.uuid, until=until,
                              timeout=args.timeout)
    except seats.SeatError as problem:
        return _fail(str(problem))
    finally:
        fleet.close()
    if seat is None:
        return _fail(f"{target.label}: still not there after {args.timeout:.0f}s", TIMED_OUT)
    print(f"{seat.label}: {seat.state}, {seat.live_status}"
          + (f", completed {seat.completed_at}" if seat.completed_at else ""))
    return GONE_EXIT if seat.is_gone and not seat.completed_at else 0


def resolve_self(fleet: Fleet) -> seats.Seat:
    uuid = os.environ.get(SEAT_ENV) or claude_tmux.own_session_name(fleet.config.runtime)
    if not uuid:
        raise seats.SeatError("`self` works only inside a worker (no ANVIL_SEAT and no "
                              "worker terminal)")
    return seats.get(fleet.conn, uuid)


def run_set(args: argparse.Namespace) -> int:
    try:
        changes = seats.parse_assignments(args.assignments)
    except ValueError as problem:
        return _fail(str(problem), USAGE_ERROR)
    fleet = Fleet()
    try:
        own = args.target == "self"
        target = resolve_self(fleet) if own else fleet.seat(args.target)
        updated = seats.set_fields(fleet.conn, target.uuid, changes,
                                   actor="worker" if own else "owner")
    except seats.SeatError as problem:
        return _fail(str(problem))
    finally:
        fleet.close()
    shown = ", ".join(f"{key}={getattr(updated, key)}" for key in changes)
    print(f"{updated.label}: {shown}")
    return 0


def run_attach(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        argv = fleet.runtime.attach_command(fleet.seat(args.label).uuid, args.watch)
    except seats.SeatError as problem:
        return _fail(str(problem))
    finally:
        fleet.close()
    os.execvp(argv[0], argv)


def run_kill(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        target = fleet.seat(args.label)
        fleet.runtime.stop(target.uuid)
        if args.forget:
            seats.forget(fleet.conn, target.uuid)
        else:
            seats.refresh(fleet.conn, fleet.runtime, target)
    except seats.SeatError as problem:
        return _fail(str(problem))
    finally:
        fleet.close()
    print(f"{target.label}: stopped" + (" and forgotten" if args.forget else ""))
    return 0


def run_messages_list(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        rows = fleet.conn.execute(
            "SELECT m.id, COALESCE(s.label, m.target) AS target, m.sender, m.status, "
            "m.attempts, m.last_error, m.created_at, m.relay_path, m.text FROM messages m "
            "LEFT JOIN seats s ON s.uuid = m.target ORDER BY m.id DESC LIMIT 50").fetchall()
    finally:
        fleet.close()
    if args.json:
        print(json.dumps([dict(row) for row in rows], indent=2))
        return 0
    for row in rows:
        print(f"{row['id']:>4} {row['status']:<9} {row['target']:<16} "
              f"{_cell(row['last_error'] or row['text'])}")
    return 0


def run_messages_flush(_args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        delivered = board.tick(fleet.conn, fleet.runtime).delivered
    finally:
        fleet.close()
    for sent in delivered:
        report_delivery(str(sent.message_id), sent)
    if not delivered:
        print("nothing delivered")
    return 0

