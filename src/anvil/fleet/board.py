from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from anvil.core.clock import Clock
from anvil.fleet import seats
from anvil.runtime.deliver import Delivery

WAIT_POLL = 2.0


class Supervised(seats.LiveSource, Protocol):
    def flush_held(self) -> list[Delivery]: ...


@dataclass(frozen=True)
class Tick:
    seats: list[seats.Seat]
    delivered: list[Delivery]


def tick(conn: sqlite3.Connection, runtime: Supervised) -> Tick:
    refreshed = [seats.refresh(conn, runtime, seat) for seat in seats.all_seats(conn)]
    delivered = runtime.flush_held()
    return Tick(refreshed, delivered)


def turn_ended(seat: seats.Seat) -> bool:
    return seat.live_status in ("idle", "waiting", seats.GONE)


def finished(seat: seats.Seat) -> bool:
    return seat.completed_at is not None or seat.is_gone


def wait_for(conn: sqlite3.Connection, runtime: Supervised, clock: Clock, uuid: str, *,
             until: Callable[[seats.Seat], bool], timeout: float,
             poll: float = WAIT_POLL) -> seats.Seat | None:
    deadline = clock.monotonic() + timeout
    while True:
        tick(conn, runtime)
        seat = seats.get(conn, uuid)
        if until(seat):
            return seat
        if clock.monotonic() >= deadline:
            return None
        clock.sleep(poll)
