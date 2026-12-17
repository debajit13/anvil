from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from typing import Protocol

from anvil.core import clock
from anvil.events import store
from anvil.events import watch as watching
from anvil.fleet import seats
from anvil.runtime.status import Verdict

SOURCE = "anvild"
BROKEN_AFTER = timedelta(minutes=20)
UNSENT_AFTER = timedelta(minutes=2)
WORKING_STATES = frozenset({"dispatched", "working"})


class Observed(Protocol):
    def status(self, uuid: str) -> Verdict: ...

    def transcript_moved_at(self, uuid: str) -> float | None: ...


def _live(conn: sqlite3.Connection) -> list[seats.Seat]:
    return [seat for seat in seats.all_seats(conn, include_gone=False) if not seat.paused]


def broken(conn: sqlite3.Connection, runtime: Observed, *, now: datetime | None = None) -> int:
    moment = now or clock.utc_now()
    made = 0
    for seat in _live(conn):
        watch = watching.load(conn, seat.uuid)
        moved = runtime.transcript_moved_at(seat.uuid)
        last = datetime.fromtimestamp(moved, UTC) if moved else clock.parse(seat.started_at)
        stale = moment - last >= BROKEN_AFTER
        if not stale or seat.state not in WORKING_STATES or seat.live_status == "waiting":
            watch.broken_told = 0
        elif not watch.broken_told:
            watch.broken_told = 1
            minutes = int((moment - last).total_seconds() // 60)
            store.add(conn, SOURCE, "seat.broken", f"{seat.uuid}:{clock.stamp(last)}",
                      f"{seat.label} [{seat.state}]: no transcript movement for {minutes} min "
                      f"while {seat.live_status}. `anvil attach {seat.label}` to look.",
                      now=moment)
            made += 1
        watching.save(conn, watch)
    return made


def unsent(conn: sqlite3.Connection, runtime: Observed, *, now: datetime | None = None) -> int:
    moment = now or clock.utc_now()
    made = 0
    for seat in _live(conn):
        watch = watching.load(conn, seat.uuid)
        verdict = runtime.status(seat.uuid)
        if not (verdict.has_draft and verdict.status == "idle"):
            watch.draft_since, watch.draft_told = None, 0
        elif watch.draft_since is None:
            watch.draft_since = clock.stamp(moment)
        elif not watch.draft_told and moment - clock.parse(watch.draft_since) >= UNSENT_AFTER:
            watch.draft_told = 1
            store.add(conn, SOURCE, "seat.unsent", f"{seat.uuid}:{watch.draft_since}",
                      f"{seat.label}: text has sat unsent in its input box for 2+ min.",
                      now=moment)
            made += 1
        watching.save(conn, watch)
    return made
