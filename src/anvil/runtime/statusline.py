from __future__ import annotations

import sqlite3
import sys
import time
from dataclasses import astuple, dataclass

from anvil.core import jsonish, paths
from anvil.core.jsonish import Obj
from anvil.runtime.hook import BUSY_TIMEOUT_S, report_failure, stamp_now


@dataclass(frozen=True)
class SeatReading:
    session_id: str
    at: str
    five_hour_pct: float | None
    five_hour_resets: str | None
    seven_day_pct: float | None
    seven_day_resets: str | None
    context_pct: float | None
    context_tokens: int | None
    cost_usd: float | None


def _reset(block: Obj) -> str | None:
    seconds = jsonish.number(block, "resets_at")
    if seconds is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(seconds))


def reading(payload: Obj) -> SeatReading:
    limits = jsonish.obj(payload, "rate_limits")
    five, seven = jsonish.obj(limits, "five_hour"), jsonish.obj(limits, "seven_day")
    context = jsonish.obj(payload, "context_window")
    return SeatReading(
        session_id=jsonish.text(payload, "session_id"), at=stamp_now(),
        five_hour_pct=jsonish.number(five, "used_percentage"), five_hour_resets=_reset(five),
        seven_day_pct=jsonish.number(seven, "used_percentage"), seven_day_resets=_reset(seven),
        context_pct=jsonish.number(context, "used_percentage"),
        context_tokens=jsonish.integer(context, "total_input_tokens"),
        cost_usd=jsonish.number(jsonish.obj(payload, "cost"), "total_cost_usd"))


def line(seat: SeatReading) -> str:
    parts = ["anvil"]
    for name, value in (("ctx", seat.context_pct), ("5h", seat.five_hour_pct),
                        ("7d", seat.seven_day_pct)):
        if value is not None:
            parts.append(f"{name} {value:.0f}%")
    return " · ".join(parts)


def store(seat: SeatReading) -> None:
    conn = sqlite3.connect(paths.db_path(), timeout=BUSY_TIMEOUT_S)
    try:
        conn.execute("INSERT OR REPLACE INTO seat_readings (session_id, at, five_hour_pct, "
                     "five_hour_resets, seven_day_pct, seven_day_resets, context_pct, "
                     "context_tokens, cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     astuple(seat))
        conn.commit()
    finally:
        conn.close()


def main() -> int:
    try:
        seat = reading(jsonish.loads_obj(sys.stdin.read() or "{}") or {})
        print(line(seat))
        store(seat)
    except Exception:
        report_failure("statusline")
        print("anvil")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
