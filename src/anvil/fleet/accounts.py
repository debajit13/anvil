from __future__ import annotations

import itertools
import math
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal

from anvil.core import clock, db
from anvil.core.config import AccountsConfig, Config
from anvil.runtime import hooks

DEFAULT = "default"
State = Literal["ok", "unreadable", "logged_out", "unread"]
Role = Literal["worker", "coordinator"]
PoolVerdict = Literal["ok", "lean", "stop", "unknown"]
LEAN_FACTOR = 1.1
STOP_FACTOR = 1.5
TOLERANCE = 1e-9
BURN_WINDOW = timedelta(hours=2)
MIN_BURN_SPAN_HOURS = 0.25
MIN_HOURS_TO_RESET = 0.5
RECENT_STARTS = timedelta(minutes=15)


class AccountError(Exception):
    pass


@dataclass(frozen=True)
class Profile:
    name: str
    config_dir: str | None
    coordinators_only: bool
    reserve: bool


@dataclass(frozen=True)
class Reading:
    profile: str
    at: str
    state: State
    source: str
    five_hour_pct: float | None = None
    five_hour_resets: str | None = None
    seven_day_pct: float | None = None
    seven_day_resets: str | None = None


@dataclass(frozen=True)
class Standing:
    profile: Profile
    reading: Reading | None
    live: int
    recent_starts: int

    @property
    def state(self) -> State:
        return self.reading.state if self.reading else "unread"


@dataclass(frozen=True)
class Pick:
    profile: Profile | None
    why: str
    excluded: tuple[str, ...] = ()


@dataclass(frozen=True)
class Pool:
    verdict: PoolVerdict
    pace: float | None
    burn: float | None
    cap: int | None
    live: int
    detail: str


def profiles(config: AccountsConfig) -> list[Profile]:
    found: list[Profile] = []
    for name in config.profiles:
        configured = config.dirs.get(name)
        if configured:
            directory: str | None = str(Path(configured).expanduser())
        elif name == DEFAULT:
            directory = None
        else:
            directory = str(Path.home() / f".claude-{name}")
        found.append(Profile(name, directory, name in config.coordinators_only,
                             name in config.reserve))
    return found


def write_worker_settings(config: Config) -> Path:
    if config.workers.owner_instructions:
        return hooks.write_settings()
    homes = [Path(p.config_dir) if p.config_dir else Path.home() / ".claude"
             for p in profiles(config.accounts)]
    return hooks.write_settings(skip_instructions=[str(h / "CLAUDE.md") for h in homes])


def profile_named(config: AccountsConfig, name: str) -> Profile:
    for profile in profiles(config):
        if profile.name == name:
            return profile
    raise AccountError(f"no account profile named {name} "
                       f"(profiles: {', '.join(config.profiles)})")


def _role_bar(profile: Profile, role: Role) -> str | None:
    if role != "worker":
        return None
    if profile.coordinators_only:
        return "kept for coordinators"
    return "held in reserve" if profile.reserve else None


STATE_BARS: dict[str, str] = {"logged_out": "logged out",
                              "unreadable": "its usage cannot be read"}


def _usage_bar(reading: Reading | None, config: AccountsConfig) -> str | None:
    if reading is None:
        return None
    weekly, five = reading.seven_day_pct, reading.five_hour_pct
    if weekly is not None and weekly >= config.weekly_line:
        return f"{weekly:.0f}% of the week used (line {config.weekly_line:.0f}%)"
    if five is not None and five >= config.five_hour_line:
        return f"{five:.0f}% of the 5 hours used (line {config.five_hour_line:.0f}%)"
    return None


def _excluded(standing: Standing, role: Role, config: AccountsConfig) -> str | None:
    return (_role_bar(standing.profile, role) or STATE_BARS.get(standing.state)
            or _usage_bar(standing.reading, config))


def _rank(standing: Standing, config: AccountsConfig,
          caller: str | None) -> tuple[bool, bool, int, int, str, bool]:
    reading = standing.reading
    weekly = reading.seven_day_pct if reading else None
    over_prefer = weekly is not None and weekly > config.weekly_prefer
    resets = reading.seven_day_resets if reading and reading.seven_day_resets else "9999"
    return (over_prefer, reading is None, standing.live, standing.recent_starts, resets,
            standing.profile.name != caller)


def pick(standings: Sequence[Standing], role: Role, config: AccountsConfig, *,
         caller: str | None = None) -> Pick:
    excluded: list[str] = []
    usable: list[Standing] = []
    for standing in standings:
        reason = _excluded(standing, role, config)
        if reason:
            excluded.append(f"{standing.profile.name}: {reason}")
        else:
            usable.append(standing)
    if not usable:
        return Pick(None, "no account profile can take this: " + "; ".join(excluded),
                    tuple(excluded))
    best = min(usable, key=lambda s: _rank(s, config, caller))
    return Pick(best.profile, _why(best, config), tuple(excluded))


def _why(standing: Standing, config: AccountsConfig) -> str:
    reading = standing.reading
    if reading is None:
        return f"{standing.profile.name}: not read yet"
    weekly = f"{reading.seven_day_pct:.0f}%" if reading.seven_day_pct is not None else "?"
    five = f"{reading.five_hour_pct:.0f}%" if reading.five_hour_pct is not None else "?"
    over = " (over the preferred line)" if (reading.seven_day_pct or 0) > config.weekly_prefer \
        else ""
    return (f"{standing.profile.name}: week {weekly}{over}, 5h {five}, "
            f"{standing.live} live")


def _hours_until(stamp: str | None, now: datetime) -> float | None:
    if not stamp:
        return None
    return max(MIN_HOURS_TO_RESET, (clock.parse(stamp) - now).total_seconds() / 3600)


def burn_of(history: Sequence[Reading]) -> tuple[float, float]:
    ordered = sorted((r for r in history if r.state == "ok" and r.seven_day_pct is not None),
                     key=lambda r: r.at)
    rise = 0.0
    for before, after in itertools.pairwise(ordered):
        step = (after.seven_day_pct or 0.0) - (before.seven_day_pct or 0.0)
        if step > 0:
            rise += step
    if len(ordered) < 2:
        return rise, 0.0
    span = (clock.parse(ordered[-1].at) - clock.parse(ordered[0].at)).total_seconds() / 3600
    return rise, span


def pace_of(standings: Sequence[Standing], history: Sequence[Reading], live: int,
            config: AccountsConfig, now: datetime) -> Pool:
    pace = 0.0
    counted = 0
    for standing in standings:
        reading = standing.reading
        if standing.profile.coordinators_only or reading is None or reading.state != "ok":
            continue
        hours = _hours_until(reading.seven_day_resets, now)
        if reading.seven_day_pct is None or hours is None:
            continue
        counted += 1
        pace += max(0.0, config.weekly_line - reading.seven_day_pct) / hours
    if counted == 0:
        return Pool("unknown", None, None, None, live, "no account has a weekly reading yet")
    if pace <= 0:
        return Pool("stop", 0.0, None, 0, live, "every account is at its weekly line")
    rise, span = 0.0, 0.0
    for standing in standings:
        mine = [r for r in history if r.profile == standing.profile.name]
        part_rise, part_span = burn_of(mine)
        rise += part_rise
        span = max(span, part_span)
    if span < MIN_BURN_SPAN_HOURS:
        return Pool("ok", pace, None, None, live,
                    f"pace {pace:.2f}%/h; burn not measured yet")
    burn = rise / span
    return _verdict(pace, burn, live)


def _verdict(pace: float, burn: float, live: int) -> Pool:
    words = f"burn {burn:.2f}%/h against a pace of {pace:.2f}%/h"
    if burn <= LEAN_FACTOR * pace + TOLERANCE:
        return Pool("ok", pace, burn, None, live, words)
    if burn > STOP_FACTOR * pace + TOLERANCE:
        return Pool("stop", pace, burn, 0, live, f"{words}: no new workers until it eases")
    cap = max(1, math.floor(live * pace / burn)) if live else 1
    return Pool("lean", pace, burn, cap, live, f"{words}: at most {cap} live workers")


def _reading(row: sqlite3.Row) -> Reading:
    return Reading(profile=row["profile"], at=row["at"], state=row["state"],
                   source=row["source"], five_hour_pct=row["five_hour_pct"],
                   five_hour_resets=row["five_hour_resets"],
                   seven_day_pct=row["seven_day_pct"], seven_day_resets=row["seven_day_resets"])


def record(conn: sqlite3.Connection, reading: Reading) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO account_readings (profile, at, state, source, five_hour_pct, "
                     "five_hour_resets, seven_day_pct, seven_day_resets) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (reading.profile, reading.at, reading.state, reading.source,
                      reading.five_hour_pct, reading.five_hour_resets, reading.seven_day_pct,
                      reading.seven_day_resets))


def latest(conn: sqlite3.Connection, profile: str) -> Reading | None:
    row = conn.execute("SELECT * FROM account_readings WHERE profile = ? ORDER BY at DESC, "
                       "id DESC LIMIT 1", (profile,)).fetchone()
    return _reading(row) if row is not None else None


def readings_since(conn: sqlite3.Connection, since: datetime) -> list[Reading]:
    rows = conn.execute("SELECT * FROM account_readings WHERE at >= ? ORDER BY at",
                        (clock.stamp(since),))
    return [_reading(r) for r in rows]


def fresh(reading: Reading | None, config: AccountsConfig, now: datetime) -> bool:
    if reading is None:
        return False
    return now - clock.parse(reading.at) <= timedelta(minutes=config.cache_minutes)


def standings(conn: sqlite3.Connection, config: AccountsConfig,
              now: datetime | None = None) -> list[Standing]:
    moment = now or clock.utc_now()
    since = clock.stamp(moment - RECENT_STARTS)
    found: list[Standing] = []
    for profile in profiles(config):
        live = conn.execute("SELECT COUNT(*) AS n FROM seats WHERE COALESCE(account, ?) = ? "
                            "AND COALESCE(live_status, '') != 'gone' AND state NOT IN "
                            "('merged', 'done')", (DEFAULT, profile.name)).fetchone()
        starts = conn.execute("SELECT COUNT(*) AS n FROM seats WHERE COALESCE(account, ?) = ? "
                              "AND started_at >= ?", (DEFAULT, profile.name, since)).fetchone()
        found.append(Standing(profile, latest(conn, profile.name), int(live["n"]),
                              int(starts["n"])))
    return found


def live_workers(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) AS n FROM seats WHERE COALESCE(live_status, '') != "
                       "'gone' AND state NOT IN ('merged', 'done')").fetchone()
    return int(row["n"])


def pool_now(conn: sqlite3.Connection, config: AccountsConfig,
             now: datetime | None = None) -> Pool:
    moment = now or clock.utc_now()
    return pace_of(standings(conn, config, moment), readings_since(conn, moment - BURN_WINDOW),
                   live_workers(conn), config, moment)


def save_pool(conn: sqlite3.Connection, pool: Pool, now: datetime | None = None) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO pool (at, verdict, pace, burn, cap, live, detail) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (clock.stamp(now), pool.verdict, pool.pace, pool.burn, pool.cap, pool.live,
                      pool.detail))


def last_pool(conn: sqlite3.Connection) -> Pool | None:
    row = conn.execute("SELECT * FROM pool ORDER BY id DESC LIMIT 1").fetchone()
    if row is None:
        return None
    return Pool(row["verdict"], row["pace"], row["burn"], row["cap"], row["live"], row["detail"])


def gate(conn: sqlite3.Connection, *, named: bool, resuming: bool) -> str | None:
    if named or resuming:
        return None
    pool = last_pool(conn)
    if pool is None:
        return None
    if pool.verdict == "stop":
        return f"the usage pool says stop: {pool.detail}"
    live = live_workers(conn)
    if pool.verdict == "lean" and pool.cap is not None and live >= pool.cap:
        return f"the usage pool is lean: {live} live workers, the cap is {pool.cap}"
    return None
