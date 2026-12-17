from __future__ import annotations

import argparse
import json
from typing import Any

from anvil.cli.fleetctx import Fleet, fail
from anvil.fleet import git, neighbours, reap, seats
from anvil.runtime.base import BootError


def register(commands: Any) -> None:
    _reap_parser(commands)
    _reconcile_parser(commands)
    _neighbours_parser(commands)


def _reap_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "reap", help="remove a finished worker and what it created",
        description="Stops the worker, removes the worktree and branch only if Anvil created "
                    "them, archives the brief and retires the job. Refuses an open PR, "
                    "uncommitted changes or unpushed commits before touching anything.")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("label", nargs="?", help="the worker")
    target.add_argument("--merged", action="store_true",
                        help="reap every worker whose pull requests have all merged")
    parser.add_argument("--force", action="store_true",
                        help="reap even though a pull request is still open")
    parser.set_defaults(handler=run_reap)


def _reconcile_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "reconcile", help="compare the board with what is running",
        description="Classifies every worker as alive, resumable, stopped, finished or gone, "
                    "and lists Claude sessions on the fleet's tmux server that no worker owns.")
    parser.add_argument("--apply", action="store_true",
                        help="resume the resumable and drop the gone")
    parser.add_argument("--json", action="store_true", help="print JSON")
    parser.set_defaults(handler=run_reconcile)


def _neighbours_parser(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "neighbours", help="show other live workers on a repository and what they change")
    parser.add_argument("repo", help="a repository from config [repos]")
    parser.add_argument("--exclude", help="leave out this worker")
    parser.set_defaults(handler=run_neighbours)


def run_reap(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        if args.merged:
            done = reap.reap_merged(fleet.reap_deps())
        else:
            done = [reap.reap(fleet.reap_deps(), args.label, force=args.force)]
    except (reap.ReapError, seats.SeatError, git.GitError) as problem:
        return fail(str(problem))
    finally:
        fleet.close()
    for reaped in done:
        print(f"reaped {reaped.label}")
        for item in reaped.removed:
            print(f"  removed {item}")
    if not done:
        print("nothing to reap")
    return 0


def run_reconcile(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        result = reap.reconcile(fleet.reap_deps(), apply=args.apply)
    except BootError as problem:
        return fail(f"could not resume: {problem}")
    finally:
        fleet.close()
    if args.json:
        print(json.dumps({
            "seats": [{"label": c.seat.label, "uuid": c.seat.uuid, "class": c.kind,
                       "why": c.why} for c in result.classified],
            "orphans": list(result.orphans), "applied": list(result.applied)}, indent=2))
        return 0
    for item in result.classified:
        print(f"{item.kind.upper():<10} {item.seat.label:<20} {item.why}")
    for orphan in result.orphans:
        print(f"{'UNOWNED':<10} {orphan:<20} a Claude session no worker owns; "
              f"`anvil attach` cannot reach it")
    for done in result.applied:
        print(done)
    if not result.classified and not result.orphans:
        print("no workers")
    return 0


def run_neighbours(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        found = neighbours.find(fleet.conn, args.repo, exclude=args.exclude)
    finally:
        fleet.close()
    if not found:
        print(f"no other live workers on {args.repo}")
        return 0
    for neighbour in found:
        print(neighbour.line())
    return 0
