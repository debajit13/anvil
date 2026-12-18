from __future__ import annotations

import argparse
import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

from anvil.cli.common import USAGE_ERROR, help_handler
from anvil.cli.fleetctx import SEAT_ENV, Fleet, fail
from anvil.core import paths
from anvil.fleet import board, peer, reap, seats, spawn
from anvil.runtime import claude_tmux
from anvil.runtime.deliver import Delivery, Mode

TIMED_OUT = 1
GONE_EXIT = 3
LIST_COLUMNS = {"label": "LABEL", "state": "STATE", "live_status": "LIVE",
                "live_source": "SOURCE", "assistant_count": "MSGS", "model": "MODEL",
                "ticket": "TICKET", "note": "NOTE"}
SAFETY_NOTE = ("Workers run with every permission: the boundary is the worktree, the dispatch "
               "rules and Anvil's gates, not a sandbox.")
SAFETY_MARK = ".safety-note-shown"


def register(commands: Any) -> None:
    _spawn_parser(commands)
    _list_parser(commands)
    _send_parser(commands)
    _peer_parser(commands)
    _wait_parser(commands)
    _set_parser(commands)
    _attach_parser(commands)
    _kill_parser(commands)
    _messages_parser(commands)


def _spawn_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "spawn", help="start a worker on a task or a ticket",
        description="Plans, checks holds and capacity, lints the brief, provisions a worktree "
                    "and launches a worker. A refused spawn creates nothing.")
    parser.add_argument("label", nargs="?", help="the worker's name (default: from the ticket)")
    task = parser.add_mutually_exclusive_group()
    task.add_argument("--task", help="the brief as text")
    task.add_argument("--task-file", type=Path, help="a file holding the brief")
    parser.add_argument("--profile", help="generate the brief from --ticket with this profile")
    parser.add_argument("--ticket", help="the issue: PREFIX-N or owner/repo#N")
    parser.add_argument("--repo", help="a repository from config [repos]")
    place = parser.add_mutually_exclusive_group()
    place.add_argument("--new-worktree", action="store_true",
                       help="make a worktree on a new branch from origin/<base>")
    place.add_argument("--no-worktree", action="store_true",
                       help="reading work: an artifacts directory instead of a checkout")
    place.add_argument("--cwd", type=Path, help="work in this directory (default: here)")
    parser.add_argument("--model", help="the model (default: by role from config [models])")
    parser.add_argument("--account", metavar="PROFILE",
                        help="the account profile (default: picked from usage; naming one "
                             "also passes a lean or stopped usage pool)")
    parser.add_argument("--pr-authorized", action="store_true",
                        help="let the worker open one pull request")
    parser.add_argument("--allow-unlinted", metavar="WHY",
                        help="dispatch despite lint errors; the reason is recorded")
    parser.add_argument("--force", metavar="WHY",
                        help="skip the ticket hold checks; the reason is recorded")
    parser.add_argument("--resume", metavar="JOB", help="start a new attempt on an active job")
    parser.add_argument("--fork", metavar="SEAT",
                        help="a new worker carrying another worker's conversation")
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


def spawn_request(args: argparse.Namespace) -> spawn.Request:
    return spawn.Request(
        label=args.label, task=args.task, task_file=args.task_file, profile=args.profile,
        ticket=args.ticket, repo=args.repo, cwd=args.cwd, model=args.model,
        new_worktree=args.new_worktree, no_worktree=args.no_worktree,
        allow_unlinted=args.allow_unlinted, force=args.force, resume_job=args.resume,
        fork=args.fork, pr_authorized=args.pr_authorized, account=args.account)


def run_spawn(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        made = spawn.spawn(fleet.spawn_deps(), spawn_request(args))
    except (spawn.SpawnError, seats.SeatError) as problem:
        return fail(str(problem))
    finally:
        fleet.close()
    seat = made.seat
    print(f"spawned {seat.label} ({seat.uuid})")
    print(f"  model    {seat.model} {seat.effort or ''}".rstrip() + f"  ({made.model_why})")
    if made.account_why:
        print(f"  account  {made.account_why}")
    print(f"  workdir  {seat.workdir}")
    if seat.branch:
        print(f"  branch   {seat.branch}")
    print(f"  brief    {made.brief_path}")
    if made.verdict:
        print(f"  verdict  {made.verdict.summary}")
    for finding in made.findings:
        print(f"  {finding.severity:<8} {finding.rule}: {finding.message}")
    show_safety_note()
    return 0


def show_safety_note() -> None:
    mark = paths.anvil_home() / SAFETY_MARK
    if mark.exists():
        return
    print(f"note: {SAFETY_NOTE}")
    mark.parent.mkdir(parents=True, exist_ok=True)
    mark.write_text("shown\n")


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
    header = list(LIST_COLUMNS.values())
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


def _peer_parser(commands: Any) -> None:
    parser = commands.add_parser(
        "peer", help="(workers) ask another worker a short question; it arrives when that "
                     "worker is idle",
        description="At most 3 questions in 10 minutes. Answer one with --reply.")
    parser.add_argument("label", help="the other worker")
    parser.add_argument("text", help="the question, or with --reply the answer")
    parser.add_argument("--reply", action="store_true",
                        help="answer a question that worker asked you in the last 30 minutes")
    parser.set_defaults(handler=run_peer)


def run_peer(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        uuid = os.environ.get(SEAT_ENV)
        sender = seats.find(fleet.conn, uuid) if uuid else None
        message = peer.check(fleet.conn, sender, args.label, args.text, reply=args.reply)
        sent = fleet.runtime.deliver(message.target.uuid, peer.wording(message), message.sender,
                                     "when_idle", timeout=0)
        peer.record(fleet.conn, message, sent.outcome)
    except (peer.PeerError, seats.SeatError) as problem:
        return fail(str(problem))
    finally:
        fleet.close()
    return report_delivery(message.target.label, sent)


def run_send(args: argparse.Namespace) -> int:
    if (args.text is None) == (args.file is None):
        return fail("give the message as TEXT or --file, not both", USAGE_ERROR)
    text = args.text if args.text is not None else args.file.read_text()
    mode, timeout = _send_mode(args)
    fleet = Fleet()
    try:
        target = fleet.seat(args.label)
        sent = fleet.runtime.deliver(target.uuid, text, fleet.caller_label(), mode,
                                     timeout=timeout)
    except seats.SeatError as problem:
        return fail(str(problem))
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
        return fail(str(problem))
    finally:
        fleet.close()
    if seat is None:
        return fail(f"{target.label}: still not there after {args.timeout:.0f}s", TIMED_OUT)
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
        return fail(str(problem), USAGE_ERROR)
    fleet = Fleet()
    try:
        own = args.target == "self"
        target = resolve_self(fleet) if own else fleet.seat(args.target)
        updated = seats.set_fields(fleet.conn, target.uuid, changes,
                                   actor="worker" if own else "owner")
    except seats.SeatError as problem:
        return fail(str(problem))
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
        return fail(str(problem))
    finally:
        fleet.close()
    os.execvp(argv[0], argv)


def run_kill(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        target = reap.kill(fleet.reap_deps(), args.label, forget=args.forget)
    except seats.SeatError as problem:
        return fail(str(problem))
    finally:
        fleet.close()
    kept = "and forgotten" if args.forget else "(checkouts and job kept)"
    print(f"{target.label}: stopped {kept}")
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

