from __future__ import annotations

import argparse
import json
import os
import signal
import sys
from dataclasses import asdict
from types import FrameType
from typing import Any

from anvil.cli.common import USAGE_ERROR, help_handler
from anvil.cli.fleetctx import Fleet, fail
from anvil.core import clock, durations
from anvil.core.clock import SystemClock
from anvil.events import store, wait, wake
from anvil.handoff import coordinator
from anvil.handoff.coordinator import COORD_ENV

NOTHING_YET = 1
TAIL_POLL = 2.0


def register(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "events", help="the fleet's events: what woke the coordinator and why")
    sub = parser.add_subparsers(title="events commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))

    add = sub.add_parser("add", help="file an event by hand")
    add.add_argument("kind")
    add.add_argument("key")
    add.add_argument("text")
    add.add_argument("--source", default="cli")
    add.add_argument("--verdict", choices=wake.VERDICTS,
                     help="override the wake table (default: the table decides)")
    add.set_defaults(handler=run_add)

    listed = sub.add_parser("list", help="show events")
    listed.add_argument("--since", default="1h", help="how far back (default 1h)")
    listed.add_argument("--verdict", action="append", choices=wake.VERDICTS,
                        help="only these verdicts (repeatable)")
    listed.add_argument("--kind", help="a glob over kinds, like 'seat.*'")
    listed.add_argument("--json", action="store_true")
    listed.set_defaults(handler=run_list)

    ack = sub.add_parser("ack", help="mark a printed batch handled")
    ack.add_argument("batch")
    ack.set_defaults(handler=run_ack)

    tail = sub.add_parser("tail", help="follow events as they arrive (Ctrl-C to stop)")
    tail.add_argument("--since", default="10m")
    tail.set_defaults(handler=run_tail)

    waited = sub.add_parser(
        "wait", help="block until something needs the role, print it and exit",
        description="Prints BATCH_ID=<id> then one line per event and exits 0. A batch not yet "
                    "acked is printed again. Run it in the background.")
    waited.add_argument("--role", default=store.COORDINATOR)
    waited.add_argument("--replay", action="store_true",
                        help="first print lines acked in the last 2 minutes, if any")
    waited.add_argument("--timeout", type=float, help="give up after this many seconds")
    waited.set_defaults(handler=run_wait)


def run_add(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        added = store.add(fleet.conn, args.source, args.kind, args.key, args.text,
                          verdict=args.verdict)
    finally:
        fleet.close()
    how = "new" if added.new else "repeat of"
    print(f"{how} event {added.event.id} ({added.event.verdict})")
    return 0


def _since(text: str) -> Any:
    return clock.utc_now() - durations.parse(text)


def run_list(args: argparse.Namespace) -> int:
    try:
        since = _since(args.since)
    except ValueError as bad:
        return fail(str(bad), USAGE_ERROR)
    fleet = Fleet()
    try:
        found = store.listed(fleet.conn, since=since,
                             verdicts=tuple(args.verdict or wake.VERDICTS), kind=args.kind)
    finally:
        fleet.close()
    if args.json:
        print(json.dumps([asdict(event) for event in found], indent=2))
        return 0
    for event in found:
        acked = "acked" if event.acked_at else ("batched" if event.batch else "pending")
        print(f"{event.verdict:<6} {acked:<7} {event.line()}")
    if not found:
        print("no events")
    return 0


def run_ack(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        count = wait.ack(fleet.conn, args.batch)
    except wait.UnknownBatch as unknown:
        return fail(str(unknown))
    finally:
        fleet.close()
    print(f"acked {args.batch} ({count} events)")
    return 0


def run_tail(args: argparse.Namespace) -> int:
    try:
        since = _since(args.since)
    except ValueError as bad:
        return fail(str(bad), USAGE_ERROR)
    fleet = Fleet()
    last = 0
    try:
        while True:
            for event in store.listed(fleet.conn, since=since, after_id=last):
                print(f"{event.verdict:<6} {event.line()}", flush=True)
                last = event.id
            fleet.clock.sleep(TAIL_POLL)
    except KeyboardInterrupt:
        return 0
    finally:
        fleet.close()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def run_wait(args: argparse.Namespace) -> int:
    fleet = Fleet()
    pid = os.getpid()
    coord = os.environ.get(COORD_ENV)
    try:
        claimed = wait.claim(fleet.conn, args.role, pid, coord=coord,
                             alive=_alive)
    except wait.WaitRefused as refused:
        fleet.close()
        return fail(str(refused))

    def leave(_signum: int, _frame: FrameType | None) -> None:
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, leave)
    try:
        if claimed.retired:
            coordinator.retire(fleet.conn, fleet.runtime, claimed.retired)
        if args.replay:
            replayed = wait.replay(fleet.conn, args.role, coord=coord)
            if replayed:
                print("REPLAY: acked by the previous coordinator in the last 2 minutes; "
                      "check they were handled")
                print("\n".join(event.line() for event in replayed), flush=True)
                return 0
        batch = wait.wait(fleet.conn, args.role, SystemClock(), timeout=args.timeout,
                          coord=coord)
        if batch is None:
            print("no events before the timeout", file=sys.stderr)
            return NOTHING_YET
        print(batch.render(), flush=True)
        return 0
    except KeyboardInterrupt:
        return 130
    finally:
        wait.release(fleet.conn, args.role, pid)
        fleet.close()
