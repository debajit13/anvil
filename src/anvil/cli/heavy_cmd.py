from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from anvil.cli.common import USAGE_ERROR, help_handler
from anvil.cli.fleetctx import SEAT_ENV, fail
from anvil.core import config as configuration
from anvil.core import db
from anvil.fleet import heavy


def register(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "heavy", help="run a heavy command (a build, a full test suite) in a shared slot")
    sub = parser.add_subparsers(title="heavy commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    ran = sub.add_parser("run", help="wait for a free slot, run the command, give its exit code",
                         description="Slots are cores ÷ 6 (config [heavy] slots); a slot is "
                                     "also held back while the load average is high. Exit 75 "
                                     "when no slot came within --wait, 124 on --timeout.")
    ran.add_argument("--wait", type=float, help="give up after this many seconds without a slot")
    ran.add_argument("--timeout", type=float,
                     help="stop the command (and everything it started) after this long")
    ran.add_argument("command", nargs=argparse.REMAINDER, help="-- then the command")
    ran.set_defaults(handler=run_heavy)
    status = sub.add_parser("status", help="slots, load and recent heavy runs")
    status.set_defaults(handler=run_status)


def run_heavy(args: argparse.Namespace) -> int:
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        return fail("give the command after --, like: anvil heavy run -- make test", USAGE_ERROR)
    config = configuration.load().config.heavy
    conn = db.open_db()
    db.migrate(conn)
    try:
        result = heavy.run(conn, config, heavy.Request(command, args.wait, args.timeout,
                                                       os.environ.get(SEAT_ENV)))
    finally:
        conn.close()
    if result.detail:
        print(f"anvil heavy: {result.detail}", file=sys.stderr)
    return result.exit_code


def run_status(_args: argparse.Namespace) -> int:
    config = configuration.load().config.heavy
    conn = db.open_db()
    db.migrate(conn)
    try:
        found = heavy.performance(conn, config)
    finally:
        conn.close()
    print(f"{found.cores} cores, {found.slots} slots, {len(found.busy)} busy, load "
          f"{found.load:.2f} (held back above {found.cores * config.load_factor:.1f})")
    for row in found.recent:
        took = f"waited {row['waited_s'] or 0:.0f}s, ran {row['ran_s'] or 0:.0f}s"
        print(f"  {row['queued_at']}  {row['outcome']:<10}{took:<24}{row['command'][:60]}")
    return 0
