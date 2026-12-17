from __future__ import annotations

import os
import sqlite3
import sys

from anvil.core import config as configuration
from anvil.core import db
from anvil.core.clock import SystemClock
from anvil.fleet import reap, seats, spawn
from anvil.github.gh import Gh
from anvil.runtime import claude_tmux
from anvil.runtime.claude_tmux import TmuxClaudeRuntime

SEAT_ENV = "ANVIL_SEAT"


class Fleet:
    def __init__(self) -> None:
        self.config = configuration.load().config
        self.conn: sqlite3.Connection = db.open_db()
        db.migrate(self.conn)
        self.clock = SystemClock()
        self.gh = Gh()
        self.runtime: TmuxClaudeRuntime = claude_tmux.build(self.config.runtime, self.conn,
                                                            self.clock)

    def seat(self, name: str) -> seats.Seat:
        return seats.require(self.conn, name)

    def caller_label(self) -> str | None:
        uuid = os.environ.get(SEAT_ENV)
        found = seats.find(self.conn, uuid) if uuid else None
        return found.label if found else None

    def spawn_deps(self) -> spawn.Deps:
        return spawn.Deps(conn=self.conn, runtime=self.runtime, config=self.config, gh=self.gh)

    def reap_deps(self) -> reap.Deps:
        return reap.Deps(conn=self.conn, runtime=self.runtime, config=self.config, gh=self.gh)

    def close(self) -> None:
        self.conn.close()


def fail(message: str, code: int = 1) -> int:
    print(f"anvil: {message}", file=sys.stderr)
    return code
