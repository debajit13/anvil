from __future__ import annotations

import argparse
import os
import secrets
import signal
import tempfile
import time
from pathlib import Path
from typing import Any

from anvil.cli import doctor
from anvil.cli.common import USAGE_ERROR
from anvil.cli.fleetctx import SEAT_ENV, Fleet, fail
from anvil.cli.web_cmd import board_is_ours, board_up
from anvil.core import config as configuration
from anvil.core import paths, proc, switches
from anvil.daemon import service, update
from anvil.fleet import board, reap, seats, spawn
from anvil.runtime.tmux import Tmux
from anvil.web import commands

SELFTEST_TIMEOUT = 180.0
SELFTEST_BRIEF = """# Anvil self-test

Prove this worker can talk to Anvil. Change nothing on disk.

## Acceptance

- Run `anvil set self state=done note="selftest {token}"`.
- Reply with one line saying you did it, then end your turn.
"""


def register(commands_: Any) -> None:
    doctor_parser = commands_.add_parser(
        "doctor", help="check everything Anvil needs, one line each, with the fix; changes "
                       "nothing")
    doctor_parser.add_argument("--quiet", action="store_true", help="print only problems")
    doctor_parser.set_defaults(handler=run_doctor)
    stop = commands_.add_parser(
        "stop-all", help="stop every worker session (worktrees and jobs stay) and turn merging "
                         "off")
    stop.add_argument("--keep-merging", action="store_true", help="leave automatic merging on")
    stop.set_defaults(handler=run_stop_all)
    selftest = commands_.add_parser(
        "selftest", help="offline checks, then a live worker: spawn, set self, board, reap")
    selftest.add_argument("--offline", action="store_true", help="skip the live worker")
    selftest.add_argument("--timeout", type=float, default=SELFTEST_TIMEOUT)
    selftest.set_defaults(handler=run_selftest)
    updated = commands_.add_parser(
        "update", help="build the latest release beside this one, switch to it, restart anvild, "
                       "watch it for 30 s and switch back if it is unwell")
    updated.add_argument("--source", type=Path,
                         help="the git checkout to update from (default: the current release's "
                              "origin)")
    updated.add_argument("--ref", default="main", help="the branch to follow (default main)")
    updated.add_argument("--sha", help="a commit to install instead of the branch's head")
    updated.add_argument("--skip-tests", action="store_true")
    updated.add_argument("--skip-ui", action="store_true")
    updated.add_argument("--tmux", metavar="SESSION",
                         help="anvild runs in this tmux session, not as a service")
    updated.add_argument("--canary", type=float, default=update.CANARY_S,
                         help="seconds to watch the new release (default 30)")
    updated.set_defaults(handler=run_update)


def run_doctor(args: argparse.Namespace) -> int:
    config = configuration.load().config
    ctx = doctor.Context(config, board_up=board_up, board_ours=board_is_ours)
    checks = doctor.run_all(ctx)
    shown = [c for c in checks if c.level != "ok"] if args.quiet else checks
    print(f"Anvil home {paths.anvil_home()}")
    if shown:
        print(doctor.show(shown))
    level = doctor.worst(checks)
    print({"ok": "\nall green", "warn": "\nworking, with warnings",
           "fail": "\nnot ready: fix the ✗ lines"}[level])
    return 1 if level == "fail" else 0


def run_stop_all(args: argparse.Namespace) -> int:
    if SEAT_ENV in os.environ:
        return fail("stop-all is the owner's; workers do not run it")
    fleet = Fleet()
    try:
        deps = commands.Deps(fleet.conn, fleet.runtime, fleet.config, fleet.gh)
        stopped = commands.stop_fleet(deps)
        if not args.keep_merging:
            switches.put(fleet.conn, switches.MERGE, switches.OFF)
    finally:
        fleet.close()
    print(f"stopped {len(stopped)} workers" + (f": {', '.join(stopped)}" if stopped else ""))
    print("worktrees, branches and jobs are kept; `anvil spawn --resume <job>` picks one up")
    if not args.keep_merging:
        print("merging is off; `anvil merge on` turns it back on")
    return 0


def _offline(say: Any) -> bool:
    checkout = paths.assets_root()
    if not (checkout / "tests").is_dir():
        say("  offline: no tests in this install, skipped")
        return True
    result = proc.run(["uv", "run", "--frozen", "pytest", "-q", "-x", "-p", "no:cacheprovider"],
                      timeout=900, cwd=checkout)
    last = (result.stdout.strip().splitlines() or ["(no output)"])[-1]
    say(f"  offline: {last}")
    return result.ok


def _live(timeout: float, say: Any) -> bool:
    token = secrets.token_hex(3)
    label = f"selftest-{token}"
    workdir = Path(tempfile.mkdtemp(prefix="anvil-selftest-"))
    brief = workdir / "brief.md"
    brief.write_text(SELFTEST_BRIEF.format(token=token))
    fleet = Fleet()
    started = time.monotonic()
    try:
        model = fleet.config.models.small
        made = spawn.spawn(fleet.spawn_deps(), spawn.Request(
            label=label, task_file=brief, cwd=workdir, model=model))
        say(f"  spawned {label} on {made.seat.model} ({made.account_why or 'default'})")
        seat = board.wait_for(fleet.conn, fleet.runtime, fleet.clock, made.seat.uuid,
                              until=lambda s: s.state == "done", timeout=timeout)
        ok = seat is not None and seat.note == f"selftest {token}"
        listed = [s.label for s in seats.all_seats(fleet.conn)]
        say(f"  set self: {'done, note matches' if ok else 'not seen within the timeout'}")
        say(f"  board: {'lists it' if label in listed else 'does not list it'}")
        reap.reap(fleet.reap_deps(), label, force=True)
        gone = seats.find(fleet.conn, made.seat.uuid) is None
        say(f"  reap: {'removed' if gone else 'still there'} "
            f"({time.monotonic() - started:.0f}s in all)")
        return ok and gone and label in listed
    except (spawn.SpawnError, seats.SeatError, reap.ReapError) as problem:
        say(f"  live: {problem}")
        return False
    finally:
        fleet.close()


def run_selftest(args: argparse.Namespace) -> int:
    def say(line: str) -> None:
        print(line, flush=True)

    say("selftest")
    offline = _offline(say)
    if not offline:
        return fail("the offline tests failed; not starting a live worker")
    if args.offline:
        return 0
    return 0 if _live(args.timeout, say) else 1


def _source(args: argparse.Namespace) -> str | None:
    if args.source:
        return str(args.source.expanduser())
    current = paths.current_release()
    if not current.exists():
        return None
    found = proc.run(["git", "-C", str(current), "remote", "get-url", "origin"], timeout=10)
    return found.stdout.strip() if found.ok else None


def run_update(args: argparse.Namespace) -> int:
    source = _source(args)
    if source is None:
        return fail("no installed release to update from; give --source <checkout> or run "
                    "install.sh", USAGE_ERROR)
    config = configuration.load().config
    if args.tmux:
        sessions = Tmux(config.runtime.tmux_socket)
        restarter: update.Restarter = update.TmuxRestarter(args.tmux, sessions)
    else:
        manager = service.Manager(service.describe())
        restarter = update.ServiceRestarter(manager.stop, manager.start)
    probe = update.db_probe(lambda: board_is_ours(config.web.port))
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    signal.signal(signal.SIGHUP, signal.default_int_handler)
    try:
        report = update.update(source=source, ref=args.ref, sha=args.sha, restarter=restarter,
                               probe=probe, steps=update.Steps(),
                               tests=not args.skip_tests, ui=not args.skip_ui,
                               canary_s=args.canary)
    except update.UpdateError as problem:
        return fail(f"{problem}; nothing was switched")
    old = report.old[:12] if report.old else "none"
    print(f"{report.outcome}: {old} → {report.new[:12]}")
    for line in report.detail:
        print(f"  {line}")
    return 0 if report.outcome in ("updated", "current") else 1

