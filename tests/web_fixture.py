from __future__ import annotations

import argparse
import contextlib
import os
import signal
import sqlite3
import tempfile
import threading
from datetime import timedelta
from pathlib import Path
from types import FrameType

from anvil.asks import store as asks
from anvil.core import clock, db, io, paths
from anvil.core import config as configuration
from anvil.events import store as events
from anvil.fleet import accounts, seats
from anvil.prs import store as pulls
from anvil.review import store as reviews
from anvil.web import auth, server
from tests import pullfacts
from tests.fakes.gh import FakeGh
from tests.fakes.runtime import FakeRuntime

TOKEN = "fixture-token-for-page-tests"
STATES = ("working", "working", "blocked", "pushed", "pr-open", "in-review", "working", "done",
          "error", "working")
LIVE = ("busy", "busy", "waiting", "idle", "idle", "busy", "busy", "idle", "gone", "busy")
TICKETS = ("SBX-11", "SBX-12", "SBX-13", "SBX-14", "SBX-15", "SBX-16", "SBX-17", "SBX-18",
           "SBX-19", "SBX-20")
PANE = "\n".join(f"$ step {n}: reading calc.py and running the tests" for n in range(60))
ASKS = (
    ("Should divide by zero raise ValueError?", ("Raise ValueError", "Return None"), 1, 3),
    ("Which base branch should the fix target?", ("main", "release"), 1, 2),
    ("May the worker add a new dependency?", ("Yes", "No, use the standard library"), 2, 2),
    ("Is a breaking rename of the CLI flag fine?",
     ("Rename it", "Keep an alias", "Leave it"), 2, 1),
    ("Should the retry limit be three or five?", ("Three", "Five"), None, 1),
)


FIXTURE_CONFIG = configuration.Config(accounts=configuration.AccountsConfig(
    profiles=["default", "work", "spare"], reserve=["spare"]))


def populate(conn: sqlite3.Connection, runtime: FakeRuntime) -> None:
    made: list[seats.Seat] = []
    for index in range(10):
        label = f"sbx-{11 + index}"
        seat = seats.create(conn, uuid=f"uuid-{label}", label=label, workdir="/tmp",
                            model="opus" if index % 3 else "sonnet", effort="high",
                            brief_path="/b", brief_sha="s", account=("default", "work")[index % 2],
                            placement={"ticket": TICKETS[index], "repo": "debajit13/anvil-sandbox",
                                       "branch": f"{TICKETS[index]}-work"})
        conn.execute("UPDATE seats SET state = ?, live_status = ?, note = ?, pr_url = ? "
                     "WHERE uuid = ?",
                     (STATES[index], LIVE[index], f"working on {TICKETS[index]}",
                      f"https://github.com/debajit13/anvil-sandbox/pull/{20 + index}"
                      if index in (3, 4, 5) else None, seat.uuid))
        runtime.worker(seat.uuid).pane = PANE
        made.append(seat)
    for index, (title, options, recommended, urgency) in enumerate(ASKS):
        asks.file(conn, asks.Draft(title=title, why="the ticket leaves this to the owner",
                                   options=options, recommended=recommended, urgency=urgency,
                                   details="- the tests cover both branches\n- CI is green",
                                   seat=made[index].uuid))
    for index in range(10):
        number = 20 + index
        state = "FAILURE" if index == 2 else "PENDING" if index == 4 else "SUCCESS"
        checks = (pullfacts.ci(state), pullfacts.review_status())
        facts = pullfacts.pull(url=f"https://github.com/debajit13/anvil-sandbox/pull/{number}",
                               number=number, repo="debajit13/anvil-sandbox",
                               title=f"[{TICKETS[index]}] Change number {number}",
                               head_sha=f"{index:x}" * 40, checks=checks)
        pulls.save_facts(conn, facts, by_pass=True)
        reviews.queue(conn, facts.url, facts.head_sha)
        if index == 1:
            pulls.hold(conn, facts.url, "owner", "waiting for the release")
    at = clock.stamp(clock.utc_now() - timedelta(hours=2))
    conn.execute("INSERT INTO merges (url, head_sha, decision, unmet, at, by) VALUES "
                 "(?, ?, 'merged', '[]', ?, 'anvild')",
                 ("https://github.com/debajit13/anvil-sandbox/pull/4", "e" * 40, at))
    for loop in ("sessions", "questions", "board", "prs", "reviews", "steward"):
        conn.execute("INSERT INTO heartbeats (loop, at, ok, failures, ticks) "
                     "VALUES (?, ?, 1, 0, 40)", (loop, clock.stamp()))
    for index, label in enumerate(("sbx-11", "sbx-12", "sbx-13", "sbx-14")):
        conn.execute("INSERT INTO seat_readings (session_id, at, context_tokens, cost_usd) "
                     "VALUES (?, ?, ?, ?)", (f"uuid-{label}", clock.stamp(),
                                             40_000 + index * 21_000, 0.31 + index * 0.17))
    conn.execute("INSERT INTO coordinators (uuid, tmux_session, started_at, account) "
                 "VALUES ('coord-1', 'anvil-coord', ?, 'default')", (clock.stamp(),))
    conn.execute("INSERT INTO seat_readings (session_id, at, context_tokens, cost_usd) "
                 "VALUES ('coord-1', ?, 126000, 3.74)", (clock.stamp(),))
    for command, outcome, waited, ran in (("make test", "done", 0.0, 212.0),
                                          ("npm run build", "done", 95.0, 48.0),
                                          ("pytest -q", "timed_out", 3.0, 600.0)):
        conn.execute("INSERT INTO heavy_runs (command, queued_at, started_at, ended_at, "
                     "waited_s, ran_s, outcome) VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (command, clock.stamp(), clock.stamp(), clock.stamp(), waited, ran,
                      outcome))
    week = clock.stamp(clock.utc_now() + timedelta(hours=52))
    for name, five, weekly in (("default", 34.0, 48.0), ("work", 12.0, 91.0)):
        accounts.record(conn, accounts.Reading(name, clock.stamp(), "ok", "seat", five, None,
                                               weekly, week))
    accounts.record(conn, accounts.Reading("spare", clock.stamp(), "logged_out", "probe"))
    accounts.save_pool(conn, accounts.Pool("lean", 1.2, 1.5, 6, 8, "burn 1.50%/h against a "
                                           "pace of 1.20%/h: at most 6 live workers"))
    for kind in ("daemon.started", "pr.merged", "seat.question", "review.posted"):
        events.add(conn, "fixture", kind, kind, f"{kind}: a fixture event for the page tests")


def main() -> None:
    parser = argparse.ArgumentParser(description="serve a fixture board for page tests")
    parser.add_argument("--port", type=int, default=7399)
    parser.add_argument("--dist", type=Path, default=paths.ui_dist())
    args = parser.parse_args()
    home = Path(tempfile.mkdtemp(prefix="anvil-board-fixture-"))
    os.environ[paths.HOME_ENV] = str(home)
    io.atomic_write(paths.web_dir() / auth.TOKEN_FILE, TOKEN + "\n", mode=0o600)
    conn = db.open_db()
    db.migrate(conn)
    runtime = FakeRuntime()
    populate(conn, runtime)
    conn.close()
    stopping = threading.Event()
    site = server.Site(config=FIXTURE_CONFIG, port=args.port, dist=args.dist,
                       connect=db.open_db, controls=lambda _conn: runtime, gh=FakeGh(),
                       stopping=stopping)
    board = server.BoardServer(site).start()
    print(f"fixture board on http://127.0.0.1:{board.port} (home {home})", flush=True)
    def stop(_signum: int, _frame: FrameType | None) -> None:
        stopping.set()

    signal.signal(signal.SIGTERM, stop)
    with contextlib.suppress(KeyboardInterrupt):
        stopping.wait()
    board.stop()


if __name__ == "__main__":
    main()


