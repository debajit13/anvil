from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from collections.abc import Callable

from anvil.core import clock, paths
from anvil.review import store as reviews

MAX_ATTEMPTS = 2

Launcher = Callable[[int], int]
Alive = Callable[[int], bool]


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def launch(review_id: int) -> int:
    log_dir = paths.logs_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / "reviews.log").open("a") as log:
        child = subprocess.Popen([sys.executable, "-m", "anvil", "review", "run", str(review_id)],
                                 stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 start_new_session=True)
    return child.pid


def tick(conn: sqlite3.Connection, *, start: Launcher = launch,
         is_alive: Alive = alive) -> int | None:
    busy = False
    for row in reviews.running(conn):
        if row.pid and is_alive(row.pid):
            busy = True
            continue
        retry = row.attempts < MAX_ATTEMPTS
        reviews.mark(conn, row.id, verdict="queued" if retry else "error", pid=None,
                     error="the review process went away",
                     ended_at=None if retry else clock.stamp())
    if busy:
        return None
    row = reviews.next_queued(conn)
    if row is None:
        return None
    pid = start(row.id)
    reviews.mark(conn, row.id, verdict="running", pid=pid)
    return row.id
