from __future__ import annotations

import argparse
import time
from collections import deque
from typing import Any

from anvil.cli.common import help_handler
from anvil.cli.fleetctx import Fleet, fail
from anvil.core import clock, paths
from anvil.daemon import main as daemon_main
from anvil.daemon import service
from anvil.daemon.supervisor import heartbeats

STALE_AFTER_S = 180.0
FOLLOW_POLL = 1.0


def register(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "daemon", help="install, start, stop and inspect the supervisor (anvild)")
    sub = parser.add_subparsers(title="daemon commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    install = sub.add_parser("install", help="write the launchd agent or systemd user unit")
    install.add_argument("--start", action="store_true", help="start it too")
    install.set_defaults(handler=run_install)
    sub.add_parser("uninstall", help="stop it and remove the service file").set_defaults(
        handler=run_uninstall)
    sub.add_parser("start", help="start the installed service").set_defaults(handler=run_start)
    sub.add_parser("stop", help="stop the service").set_defaults(handler=run_stop)
    sub.add_parser("status", help="is it running, and when did each loop last run").set_defaults(
        handler=run_status)
    logs = sub.add_parser("logs", help="the supervisor's log")
    logs.add_argument("-n", "--lines", type=int, default=40)
    logs.add_argument("--follow", action="store_true")
    logs.set_defaults(handler=run_logs)
    run = sub.add_parser("run", help="run the loops in this terminal (no service)")
    run.add_argument("--once", action="store_true", help="every loop once, then exit")
    run.set_defaults(handler=run_foreground)


def _manager() -> service.Manager:
    return service.Manager(service.describe())


def run_install(args: argparse.Namespace) -> int:
    try:
        manager = _manager()
        path = manager.install()
        print(f"wrote {path} ({manager.service.name})")
        if args.start:
            manager.start()
            print("started")
    except service.ServiceError as problem:
        return fail(str(problem))
    return 0


def run_uninstall(_args: argparse.Namespace) -> int:
    try:
        manager = _manager()
        manager.uninstall()
    except service.ServiceError as problem:
        return fail(str(problem))
    print(f"removed {manager.service.path}")
    return 0


def run_start(_args: argparse.Namespace) -> int:
    try:
        _manager().start()
    except service.ServiceError as problem:
        return fail(str(problem))
    print("started")
    return 0


def run_stop(_args: argparse.Namespace) -> int:
    try:
        _manager().stop()
    except service.ServiceError as problem:
        return fail(str(problem))
    print("stopped")
    return 0


def _age(stamp: str | None) -> float | None:
    if not stamp:
        return None
    return (clock.utc_now() - clock.parse(stamp)).total_seconds()


def run_status(_args: argparse.Namespace) -> int:
    pid = daemon_main.running_pid()
    try:
        manager = _manager()
        installed = manager.service.path.exists()
        where = f"{manager.service.name} ({'installed' if installed else 'not installed'})"
    except service.ServiceError as problem:
        where = str(problem)
    print(f"anvild: {'running, pid ' + str(pid) if pid else 'not running'}; service {where}")
    fleet = Fleet()
    try:
        beats = heartbeats(fleet.conn)
    finally:
        fleet.close()
    for beat in beats:
        age = _age(beat.at)
        stale = " STALE" if age is not None and age > STALE_AFTER_S else ""
        health = "ok" if beat.ok else f"FAILING x{beat.failures}: {beat.error}"
        print(f"  {beat.loop:<10} {health:<12} last run {age or 0:.0f}s ago, "
              f"{beat.ticks} runs{stale}")
    if not beats:
        print("  no loop has run yet")
    return 0 if pid else 1


def run_logs(args: argparse.Namespace) -> int:
    path = paths.logs_dir() / "anvild.log"
    if not path.exists():
        return fail(f"no log yet at {path}")
    with path.open() as handle:
        for line in deque(handle, maxlen=args.lines):
            print(line, end="")
        if not args.follow:
            return 0
        try:
            while True:
                line = handle.readline()
                if line:
                    print(line, end="", flush=True)
                else:
                    time.sleep(FOLLOW_POLL)
        except KeyboardInterrupt:
            return 0


def run_foreground(args: argparse.Namespace) -> int:
    return daemon_main.run(once=args.once)
