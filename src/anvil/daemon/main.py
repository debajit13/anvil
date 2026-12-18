from __future__ import annotations

import argparse
import os
import signal
import sqlite3
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from types import FrameType

from anvil.asks import store as asks
from anvil.core import config as configuration
from anvil.core import db, io, log, paths
from anvil.core.clock import SystemClock
from anvil.core.config import Config
from anvil.daemon import accounts, context, reviews, sessions, steward, waits
from anvil.daemon.supervisor import Loop, Supervisor
from anvil.events import digest
from anvil.events.producers import board, comments, questions, seatcheck
from anvil.fleet import reap
from anvil.github.gh import Gh, GhRunner
from anvil.handoff import journal
from anvil.prs import watch
from anvil.runtime import claude_tmux
from anvil.runtime.claude_tmux import TmuxClaudeRuntime
from anvil.web import server as web

ALREADY_RUNNING = 3
LOCK_NAME = "anvild.lock"
PID_NAME = "anvild.pid"

SESSIONS_EVERY = 5.0
QUESTIONS_EVERY = 5.0
BOARD_EVERY = 30.0
CONTEXT_EVERY = 60.0
SEATCHECK_EVERY = 60.0
WAITS_EVERY = 60.0
COMMENTS_EVERY = 120.0
REVIEWS_EVERY = 15.0
STEWARD_EVERY = 300.0


@dataclass(frozen=True)
class Parts:
    conn: sqlite3.Connection
    config: Config
    runtime: TmuxClaudeRuntime
    gh: GhRunner


def build_loops(parts: Parts) -> list[Loop]:
    conn, runtime = parts.conn, parts.runtime
    prefixes = parts.config.issues.prefixes
    loops = [
        Loop("sessions", SESSIONS_EVERY, lambda: sessions.tick(conn, runtime)),
        Loop("questions", QUESTIONS_EVERY, lambda: questions.collect(
            conn, file_ask=lambda fields: asks.file_question(conn, fields),
            close_ask=lambda key: asks.close_by_key(conn, key))),
        Loop("board", BOARD_EVERY, lambda: (board.flips(conn), board.ledger(conn))),
        Loop("seatcheck", SEATCHECK_EVERY,
             lambda: (seatcheck.broken(conn, runtime), seatcheck.unsent(conn, runtime))),
        Loop("waits", WAITS_EVERY, lambda: waits.check(conn, runtime, parts.gh)),
    ]
    if prefixes:
        loops.append(Loop("comments", COMMENTS_EVERY,
                          lambda: comments.collect(conn, parts.gh, prefixes)))
    prs_deps = watch.Deps(conn, parts.gh, parts.config, teller=runtime)
    reap_deps = reap.Deps(conn=conn, runtime=runtime, config=parts.config, gh=parts.gh)
    loops += [
        Loop("prs", float(parts.config.prs.probe_every), lambda: watch.tick(prs_deps)),
        Loop("reviews", REVIEWS_EVERY, lambda: reviews.tick(conn)),
        Loop("steward", STEWARD_EVERY, lambda: steward.tick(reap_deps)),
        Loop("context", CONTEXT_EVERY, lambda: context.check(conn, parts.config)),
        Loop("digest", float(parts.config.digest.interval),
             lambda: digest.tick(digest.Deps(conn, parts.config,
                                             journal=digest.journal_reader(journal.journal_path())))),
        Loop("accounts", float(parts.config.accounts.read_every),
             lambda: accounts.tick(accounts.Deps(conn, parts.config, runtime))),
    ]
    return loops


def _parts() -> Parts:
    config = configuration.load().config
    conn = db.open_db()
    db.migrate(conn)
    runtime = claude_tmux.build(config.runtime, conn, SystemClock())
    return Parts(conn, config, runtime, Gh())


def run(*, once: bool = False) -> int:
    try:
        with io.file_lock(paths.locks_dir() / LOCK_NAME, blocking=False):
            pid_file = paths.locks_dir() / PID_NAME
            io.atomic_write(pid_file, f"{os.getpid()}\n")
            try:
                return _supervise(once=once)
            finally:
                pid_file.unlink(missing_ok=True)
    except io.LockBusyError:
        print(f"anvild: already running (pid {running_pid() or '?'})", file=sys.stderr)
        return ALREADY_RUNNING


def start_board(config: Config) -> web.BoardServer | None:
    if not config.web.enabled:
        return None

    def controls(conn: sqlite3.Connection) -> TmuxClaudeRuntime:
        return claude_tmux.build(config.runtime, conn, SystemClock())

    site = web.Site(config=config, port=config.web.port, dist=paths.ui_dist(),
                    connect=web.connect_default, controls=controls, gh=Gh(),
                    stopping=threading.Event())
    try:
        return web.BoardServer(site).start()
    except OSError as problem:
        log.get_logger("anvild").warning("board not started on port %s: %s",
                                         config.web.port, problem)
        return None


def _supervise(*, once: bool) -> int:
    parts = _parts()
    supervisor = Supervisor(conn=parts.conn, loops=build_loops(parts), clock=SystemClock(),
                            log=log.get_logger("anvild"))
    board_server = None if once else start_board(parts.config)

    def stop(_signum: int, _frame: FrameType | None) -> None:
        supervisor.stopping.set()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        if once:
            supervisor.step()
        else:
            supervisor.run_forever()
    finally:
        if board_server is not None:
            board_server.stop()
        accounts.abandon_probes(accounts.Deps(parts.conn, parts.config, parts.runtime))
        parts.conn.close()
    return 0


def running_pid() -> int | None:
    try:
        text = (paths.locks_dir() / PID_NAME).read_text().strip()
    except OSError:
        return None
    if not text.isdigit():
        return None
    pid = int(text)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        return pid
    return pid


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="anvild",
                                     description="Anvil's supervisor: runs the loops that watch "
                                                 "workers and turn what they do into events.")
    commands = parser.add_subparsers(dest="command", metavar="<command>")
    commands.add_parser("run", help="run the loops until stopped (what the service runs)")
    commands.add_parser("once", help="run every loop once and exit")
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    return run(once=args.command == "once")


if __name__ == "__main__":
    raise SystemExit(main())
