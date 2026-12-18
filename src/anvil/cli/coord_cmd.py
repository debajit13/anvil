from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from anvil.cli.common import help_handler
from anvil.cli.fleetctx import Fleet, fail
from anvil.core import paths
from anvil.handoff import coordinator, journal, state
from anvil.handoff.coordinator import SESSION, Assets, CoordinatorError
from anvil.runtime.base import BootError

CHECK_FAILED = 1


def register(commands: Any) -> None:
    _coord(commands)
    _handoff(commands)
    _skill(commands)


def _coord(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "coord", help="start, attach to or restart the coordinator session")
    sub = parser.add_subparsers(title="coord commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    sub.add_parser("start", help="start the coordinator").set_defaults(handler=run_start)
    attach = sub.add_parser("attach", help="open the coordinator's terminal")
    attach.add_argument("--read-only", action="store_true")
    attach.set_defaults(handler=run_attach)
    restart = sub.add_parser("restart", help="write the handoff and start a fresh coordinator")
    restart.add_argument("--notes", type=Path, required=True,
                         help="the outgoing coordinator's notes (needs a `## Next` section)")
    restart.set_defaults(handler=run_restart)
    sub.add_parser("status", help="coordinator generations and who holds the wait").set_defaults(
        handler=run_status)


def _handoff(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "handoff", help="the state one coordinator leaves for the next")
    sub = parser.add_subparsers(title="handoff commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    write = sub.add_parser("write", help="write STATE.md from the live fleet and your notes")
    write.add_argument("--notes", type=Path, required=True)
    write.set_defaults(handler=run_handoff_write)
    check = sub.add_parser("check", help="check STATE.md is complete and current")
    check.add_argument("file", type=Path, nargs="?")
    check.set_defaults(handler=run_handoff_check)
    note = sub.add_parser("journal", help="add one line to the coordinator's journal")
    note.add_argument("text")
    note.set_defaults(handler=run_journal)


def _skill(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "skill", help="install the coordinator's Claude Code skill")
    sub = parser.add_subparsers(title="skill commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    install = sub.add_parser(
        "install", help="link the skill where the coordinator finds it",
        description="By default links it into the coordinator's own folder, where only the "
                    "coordinator sees it. --user links it into ~/.claude/skills/anvil instead, "
                    "where every session of yours sees it.")
    install.add_argument("--user", action="store_true")
    install.set_defaults(handler=run_skill_install)


def _assets() -> Assets:
    return Assets(paths.assets_root())


def run_start(_args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        made = coordinator.start(fleet.conn, fleet.runtime, fleet.config, _assets())
    except (CoordinatorError, BootError) as problem:
        return fail(str(problem))
    finally:
        fleet.close()
    print(f"coordinator {made.generation} started ({made.uuid}) in tmux session {SESSION}")
    print("  attach with `anvil coord attach`")
    return 0


def run_attach(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        argv = fleet.runtime.attach_command(SESSION, read_only=args.read_only)
        running = fleet.runtime.has_session(SESSION)
    finally:
        fleet.close()
    if not running:
        return fail("no coordinator is running: `anvil coord start`")
    os.execvp(argv[0], argv)


def run_restart(args: argparse.Namespace) -> int:
    try:
        notes = args.notes.read_text()
    except OSError as problem:
        return fail(f"cannot read {args.notes}: {problem.strerror}")
    fleet = Fleet()
    try:
        written, made = coordinator.restart(fleet.conn, fleet.runtime, fleet.config, _assets(),
                                            notes)
    except (CoordinatorError, BootError, state.HandoffError) as problem:
        return fail(str(problem))
    finally:
        fleet.close()
    print(f"wrote {written.path} ({written.size} bytes)")
    print(f"coordinator {made.generation} started ({made.uuid}); it stops the previous one "
          "once its event wait runs")
    return 0


def run_status(_args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        found = coordinator.generations(fleet.conn)
        holder = fleet.conn.execute("SELECT holder_pid, holder_coord, started_at FROM waits "
                                    "WHERE role = 'coordinator'").fetchone()
        alive = {g.uuid: fleet.runtime.has_session(g.session_name) for g in found}
    finally:
        fleet.close()
    for g in found[-5:]:
        status = f"retired {g.retired_at}" if g.retired_at else (
            "running" if alive[g.uuid] else "gone")
        print(f"{g.generation:>3} {g.uuid} {g.session_name:<16} {status}")
    if not found:
        print("no coordinator has started")
    if holder:
        print(f"wait held by pid {holder['holder_pid']} since {holder['started_at']}")
    else:
        print("nobody is waiting on coordinator events")
    return 0


def run_handoff_write(args: argparse.Namespace) -> int:
    try:
        notes = args.notes.read_text()
    except OSError as problem:
        return fail(f"cannot read {args.notes}: {problem.strerror}")
    fleet = Fleet()
    try:
        written = state.write(fleet.conn, notes)
    except state.HandoffError as problem:
        return fail(str(problem))
    finally:
        fleet.close()
    print(f"wrote {written.path} ({written.size} bytes)")
    return 0


def run_handoff_check(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        problems = state.check(fleet.conn, args.file)
    finally:
        fleet.close()
    for problem in problems:
        print(f"  {problem}")
    print("handoff ok" if not problems else f"{len(problems)} problem(s)")
    return CHECK_FAILED if problems else 0


def run_journal(args: argparse.Namespace) -> int:
    print(journal.add(args.text))
    return 0


def run_skill_install(args: argparse.Namespace) -> int:
    assets = _assets()
    user_skills = Path.home() / ".claude" / "skills" if args.user else None
    try:
        linked = coordinator.link_skill(assets, paths.coordinator_dir(), user_skills=user_skills)
    except CoordinatorError as problem:
        return fail(str(problem))
    print(f"linked {linked} -> {assets.skill}")
    return 0
