from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Protocol

from anvil.core import clock
from anvil.events import store
from anvil.events import watch as watching
from anvil.events.wake import Verdict as WakeVerdict
from anvil.events.watch import Watch
from anvil.fleet import seats
from anvil.runtime.deliver import Delivery, Mode
from anvil.runtime.status import Verdict
from anvil.runtime.transcript import ApiStop

SOURCE = "anvild"
EPISODE_TICKS = 2
REMIND_EVERY = timedelta(minutes=15)
QUESTION_COVERS = timedelta(minutes=2)
LAST_WORDS = 300
CONTINUE = "continue"


class Watched(seats.LiveSource, Protocol):
    def last_words(self, uuid: str, chars: int = 400) -> str: ...

    def api_stop(self, uuid: str) -> ApiStop | None: ...

    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery: ...

    def flush_held(self) -> list[Delivery]: ...


@dataclass
class TickReport:
    events: list[str] = field(default_factory=list[str])
    delivered: int = 0


@dataclass
class _SeatTick:
    conn: sqlite3.Connection
    runtime: Watched
    seat: seats.Seat
    watch: Watch
    now: datetime
    report: TickReport

    def emit(self, kind: str, key: str, text: str,
             verdict: WakeVerdict | None = None) -> None:
        added = store.add(self.conn, SOURCE, kind, key, text, now=self.now, verdict=verdict)
        if added.new:
            self.report.events.append(f"{kind} {key}")


def tick(conn: sqlite3.Connection, runtime: Watched, *, now: datetime | None = None) -> TickReport:
    moment = now or clock.utc_now()
    report = TickReport()
    for seat in seats.all_seats(conn):
        current = _SeatTick(conn, runtime, seat, watching.load(conn, seat.uuid), moment, report)
        _observe(current)
        watching.save(conn, current.watch)
    report.delivered = len(runtime.flush_held())
    watching.forget_missing(conn)
    return report


def _observe(tick_: _SeatTick) -> None:
    before = tick_.seat
    if before.is_gone:
        return
    verdict = tick_.runtime.status(before.uuid)
    tick_.seat = seats.refresh(tick_.conn, tick_.runtime, before, verdict=verdict)
    if tick_.seat.is_gone:
        _gone(tick_)
        return
    _waiting(tick_, verdict)
    stop = tick_.runtime.api_stop(tick_.seat.uuid) if tick_.seat.live_status == "idle" else None
    _api_stop(tick_, stop)
    _turn_end(tick_, stopped=stop is not None)


def _label(seat: seats.Seat) -> str:
    state = f"{seat.state}: {seat.note}" if seat.state == "blocked" and seat.note else seat.state
    return f"{seat.label} [{state}]"


def _gone(tick_: _SeatTick) -> None:
    seat, watch = tick_.seat, tick_.watch
    if watch.gone_told or seat.paused:
        return
    watch.gone_told = 1
    if seat.state == "merged":
        tick_.emit("seat.gone", seat.uuid, f"{_label(seat)}: its terminal closed after the "
                                           "merge; the steward reaps it", verdict="log")
        return
    tick_.emit("seat.gone", seat.uuid,
               f"{_label(seat)}: its terminal went away. `anvil reconcile --apply` resumes it if "
               "its transcript is there; `anvil reap` clears it.")


def _waiting(tick_: _SeatTick, verdict: Verdict) -> None:
    seat, watch, now = tick_.seat, tick_.watch, tick_.now
    if verdict.status != "waiting":
        watch.waiting_ticks, watch.waiting_since, watch.waiting_told_at = 0, None, None
        return
    watch.waiting_ticks += 1
    if watch.waiting_ticks == EPISODE_TICKS:
        watch.waiting_since = watch.waiting_told_at = clock.stamp(now)
        asked = store.recent(tick_.conn, "seat.question", seat.uuid, within=QUESTION_COVERS,
                             now=now)
        if not asked:
            snippet = verdict.prompt_snippet or "a prompt or dialog"
            tick_.emit("seat.waiting", f"{seat.uuid}:{watch.waiting_since}",
                       f"{_label(seat)} is waiting on {snippet}. `anvil attach {seat.label}` "
                       "to see it.")
        return
    told = watch.waiting_told_at
    if told and now - clock.parse(told) >= REMIND_EVERY:
        watch.waiting_told_at = clock.stamp(now)
        minutes = int((now - clock.parse(watch.waiting_since or told)).total_seconds() // 60)
        tick_.emit("seat.waiting.reminder", f"{seat.uuid}:{watch.waiting_told_at}",
                   f"{seat.label} is still waiting on a prompt ({minutes} min).")


def _api_stop(tick_: _SeatTick, stop: ApiStop | None) -> None:
    seat, watch = tick_.seat, tick_.watch
    if stop is None:
        watch.error_record, watch.error_told = None, 0
        return
    if stop.record == watch.error_record:
        return
    watch.error_record = stop.record
    if stop.kind == "limit":
        tick_.emit("seat.limit", f"{seat.uuid}:{stop.record}",
                   f"{_label(seat)} stopped on a usage limit: {stop.text}")
        return
    if watch.error_told == 0:
        watch.error_told = 1
        tick_.runtime.deliver(seat.uuid, CONTINUE, None, "force")
        tick_.emit("seat.continued", f"{seat.uuid}:{stop.record}",
                   f"{seat.label} stopped on an API error ({stop.text}); typed `continue` once.")
        return
    watch.error_told = 2
    tick_.emit("seat.api_error", f"{seat.uuid}:{stop.record}",
               f"{_label(seat)} stopped on an API error again after one `continue`: {stop.text}")


def _turn_end(tick_: _SeatTick, *, stopped: bool) -> None:
    seat, watch = tick_.seat, tick_.watch
    if seat.live_status != "idle":
        watch.idle_ticks = 0
        return
    watch.idle_ticks += 1
    if watch.idle_ticks < EPISODE_TICKS or seat.assistant_count <= seat.notified_count:
        return
    tick_.seat = seats.update(tick_.conn, seat.uuid,
                              {"notified_count": seat.assistant_count}, actor="anvil")
    if stopped:
        return
    words = tick_.runtime.last_words(seat.uuid, LAST_WORDS).strip() or "(no text)"
    ending = "finished" if seat.completed_at else "ended its turn"
    tick_.emit("seat.turn", f"{seat.uuid}:{seat.assistant_count}",
               f"{_label(seat)} {ending}: {words}")
