from __future__ import annotations

import argparse
from typing import Any

from anvil.cli.common import help_handler
from anvil.cli.fleetctx import Fleet, fail
from anvil.core import clock, switches
from anvil.events import digest
from anvil.handoff import journal

RUNS_SHOWN = 10


def register(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "digest", help="the digest gate: low-priority events summarised before they wake anyone")
    sub = parser.add_subparsers(title="digest commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    status = sub.add_parser("status", help="on or off, the model, the budget and recent runs")
    status.set_defaults(handler=run_status)
    dry = sub.add_parser("dry-run", help="print the prompt the next run would send")
    dry.set_defaults(handler=run_dry)
    for name, value in (("on", switches.ON), ("off", switches.OFF)):
        flip = sub.add_parser(name, help=f"switch the gate {name} (off: digest rows wake raw)")
        flip.set_defaults(handler=run_switch, value=value)
    model = sub.add_parser("model", help="show or set the gate's model")
    model.add_argument("name", nargs="?")
    model.add_argument("--reset", action="store_true", help="back to config [digest] model")
    model.set_defaults(handler=run_model)


def deps(fleet: Fleet) -> digest.Deps:
    return digest.Deps(fleet.conn, fleet.config,
                       journal=digest.journal_reader(journal.journal_path()))


def run_status(_args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        conn, config = fleet.conn, fleet.config
        used = digest.calls_in_window(conn, config, clock.utc_now())
        print(f"gate      {switches.get(conn, switches.DIGEST)}")
        print(f"model     {digest.model_for(conn, config)}")
        print(f"budget    {used} of {config.digest.budget_calls} calls in the last "
              f"{config.digest.budget_window_minutes} min")
        print(f"pending   {len(digest.pending(conn, 1000))} digest rows")
        rows = conn.execute("SELECT * FROM digest_runs ORDER BY id DESC LIMIT ?",
                            (RUNS_SHOWN,)).fetchall()
    finally:
        fleet.close()
    for row in rows:
        detail = row["error"] or (f"{row['needs']} needs, {row['dropped']} dropped"
                                  if row["outcome"] == "needs" else "")
        print(f"  {row['at']}  {row['outcome']:<6}{row['rows']:>4} rows  "
              f"{row['prompt_tokens']:>6} tok  ${row['cost']:.4f}  {detail}")
    return 0


def run_dry(_args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        ran = digest.tick(deps(fleet), dry=True)
    finally:
        fleet.close()
    if ran is None:
        print("no digest rows pending")
        return 0
    print(ran.text)
    print(f"({ran.rows} rows, about {ran.prompt_tokens} tokens)")
    return 0


def run_switch(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        switches.put(fleet.conn, switches.DIGEST, args.value)
    finally:
        fleet.close()
    print(f"digest gate {args.value}")
    return 0


def run_model(args: argparse.Namespace) -> int:
    if args.name and args.reset:
        return fail("give a model or --reset, not both")
    fleet = Fleet()
    try:
        if args.reset:
            switches.put(fleet.conn, digest.MODEL_SWITCH, "")
        elif args.name:
            switches.put(fleet.conn, digest.MODEL_SWITCH, args.name)
        print(digest.model_for(fleet.conn, fleet.config))
    finally:
        fleet.close()
    return 0
