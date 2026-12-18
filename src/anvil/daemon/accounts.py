from __future__ import annotations

import re
import sqlite3
import uuid as uuidlib
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from anvil.asks import store as asks
from anvil.core import clock, db, paths
from anvil.core.config import Config
from anvil.events import store as events
from anvil.fleet import accounts
from anvil.fleet.accounts import Profile, Reading
from anvil.fleet.spawn import worker_env
from anvil.runtime import hooks
from anvil.runtime.base import BootError, Session
from anvil.runtime.launch import LaunchSpec

SOURCE = "accounts"
POOL_ASK_KEY = "pool"
PROBE_ATTEMPTS = 2
LOGGED_OUT = re.compile(r"(?i)(select login method|please run /login|not logged in|"
                        r"run /theme|choose the text style|light mode \(ansi colors only\)|"
                        r"dark mode \(colorblind-friendly\))")


class Controls(Protocol):
    def start(self, spec: LaunchSpec) -> Session: ...

    def stop(self, uuid: str) -> None: ...

    def pane_text(self, uuid: str) -> str: ...


@dataclass(frozen=True)
class Deps:
    conn: sqlite3.Connection
    config: Config
    runtime: Controls


@dataclass
class Report:
    read: list[str]
    probed: list[str]
    pool: str


def _profile_of_session(conn: sqlite3.Connection, session: str, coordinator: str) -> str:
    row = conn.execute("SELECT account FROM seats WHERE uuid = ?", (session,)).fetchone()
    if row is None:
        row = conn.execute("SELECT account FROM coordinators WHERE uuid = ?",
                           (session,)).fetchone()
        if row is None:
            return coordinator
    return row["account"] or accounts.DEFAULT


def _probe_ids(conn: sqlite3.Connection) -> set[str]:
    return {r["uuid"] for r in conn.execute("SELECT uuid FROM account_probes")}


def collect_seats(deps: Deps, now: datetime) -> list[str]:
    conn, config = deps.conn, deps.config.accounts
    since = clock.stamp(now - timedelta(minutes=config.cache_minutes))
    coordinator = config.coordinator or accounts.DEFAULT
    probing = _probe_ids(conn)
    newest: dict[str, sqlite3.Row] = {}
    for row in conn.execute("SELECT * FROM seat_readings WHERE at >= ? AND seven_day_pct IS NOT "
                            "NULL ORDER BY at", (since,)):
        if row["session_id"] in probing:
            continue
        newest[_profile_of_session(conn, row["session_id"], coordinator)] = row
    recorded: list[str] = []
    for name, row in newest.items():
        if name not in config.profiles:
            continue
        before = accounts.latest(conn, name)
        if before is not None and before.at >= row["at"]:
            continue
        accounts.record(conn, Reading(
            profile=name, at=row["at"], state="ok", source="seat",
            five_hour_pct=row["five_hour_pct"], five_hour_resets=row["five_hour_resets"],
            seven_day_pct=row["seven_day_pct"], seven_day_resets=row["seven_day_resets"]))
        recorded.append(name)
    return recorded


def _drop_probe(deps: Deps, name: str, probe_uuid: str) -> None:
    deps.runtime.stop(probe_uuid)
    with db.transaction(deps.conn):
        deps.conn.execute("DELETE FROM account_probes WHERE profile = ?", (name,))
        deps.conn.execute("DELETE FROM seat_readings WHERE session_id = ?", (probe_uuid,))


def _read_since(deps: Deps, probe: sqlite3.Row) -> bool:
    latest = accounts.latest(deps.conn, probe["profile"])
    return latest is not None and latest.state == "ok" and latest.at >= probe["started_at"]


def _finish(deps: Deps, name: str, probe_uuid: str, reading: Reading) -> None:
    before = accounts.latest(deps.conn, name)
    accounts.record(deps.conn, reading)
    _drop_probe(deps, name, probe_uuid)
    if reading.state != "ok" and (before is None or before.state != reading.state):
        events.add(deps.conn, SOURCE, f"account.{reading.state}", name,
                   f"Account profile {name} is {reading.state.replace('_', ' ')}: Anvil will "
                   f"not start workers on it until it reads again.")


def _retry_probe(deps: Deps, probe: sqlite3.Row, now: datetime) -> None:
    deps.runtime.stop(probe["uuid"])
    _launch_probe(deps, accounts.profile_named(deps.config.accounts, probe["profile"]), now,
                  attempt=probe["attempt"] + 1)


def finish_probes(deps: Deps, now: datetime) -> list[str]:
    done: list[str] = []
    timeout = timedelta(seconds=deps.config.accounts.probe_timeout)
    for probe in deps.conn.execute("SELECT * FROM account_probes").fetchall():
        name, probe_uuid = probe["profile"], probe["uuid"]
        row = deps.conn.execute("SELECT * FROM seat_readings WHERE session_id = ? AND "
                                "seven_day_pct IS NOT NULL", (probe_uuid,)).fetchone()
        if row is not None:
            _finish(deps, name, probe_uuid, Reading(
                profile=name, at=row["at"], state="ok", source="probe",
                five_hour_pct=row["five_hour_pct"], five_hour_resets=row["five_hour_resets"],
                seven_day_pct=row["seven_day_pct"], seven_day_resets=row["seven_day_resets"]))
            done.append(name)
        elif now - clock.parse(probe["started_at"]) > timeout:
            pane = deps.runtime.pane_text(probe_uuid)
            state = "logged_out" if LOGGED_OUT.search(pane) else "unreadable"
            if state == "unreadable" and _read_since(deps, probe):
                _drop_probe(deps, name, probe_uuid)
                continue
            if state == "unreadable" and probe["attempt"] < PROBE_ATTEMPTS:
                _retry_probe(deps, probe, now)
                continue
            _finish(deps, name, probe_uuid, Reading(profile=name, at=clock.stamp(now),
                                                    state=state, source="probe"))
            done.append(name)
    return done


def _needs_probe(deps: Deps, standing: accounts.Standing, running: set[str],
                 now: datetime) -> bool:
    if standing.profile.name in running or standing.live > 0:
        return False
    return not accounts.fresh(standing.reading, deps.config.accounts, now)


def _launch_probe(deps: Deps, profile: Profile, now: datetime, *, attempt: int = 1) -> None:
    probe_uuid = str(uuidlib.uuid4())
    runtime = deps.config.runtime
    spec = LaunchSpec(uuid=probe_uuid, model=deps.config.models.small, effort="",
                      launch_dir=paths.launch_dir(),
                      settings_path=hooks.write_probe_settings(),
                      claude_bin=runtime.claude_bin, config_dir=profile.config_dir,
                      env=worker_env(paths.anvil_home()))
    with db.transaction(deps.conn):
        deps.conn.execute("INSERT OR REPLACE INTO account_probes (profile, uuid, started_at, "
                          "attempt) VALUES (?, ?, ?, ?)",
                          (profile.name, probe_uuid, clock.stamp(now), attempt))
    try:
        deps.runtime.start(spec)
    except BootError as failure:
        state = "logged_out" if LOGGED_OUT.search(failure.pane_tail or "") else "unreadable"
        _finish(deps, profile.name, probe_uuid, Reading(profile=profile.name,
                                                        at=clock.stamp(now), state=state,
                                                        source="probe"))


def start_probes(deps: Deps, now: datetime) -> list[str]:
    if not deps.config.accounts.probe:
        return []
    running = {r["profile"] for r in deps.conn.execute("SELECT profile FROM account_probes")}
    started: list[str] = []
    for standing in accounts.standings(deps.conn, deps.config.accounts, now):
        if _needs_probe(deps, standing, running, now):
            _launch_probe(deps, standing.profile, now)
            started.append(standing.profile.name)
    return started


def abandon_probes(deps: Deps) -> list[str]:
    left = sorted(_probe_ids(deps.conn))
    for probe_uuid in left:
        deps.runtime.stop(probe_uuid)
    with db.transaction(deps.conn):
        deps.conn.execute("DELETE FROM account_probes")
    return left


POOL_OPTIONS = ("Keep Anvil's cap and carry on", "Stop new workers until the week resets",
                "Ignore the pace this week")


def judge_pool(deps: Deps, now: datetime) -> accounts.Pool:
    conn = deps.conn
    before = accounts.last_pool(conn)
    pool = accounts.pool_now(conn, deps.config.accounts, now)
    accounts.save_pool(conn, pool, now)
    if before is not None and before.verdict == pool.verdict:
        return pool
    if pool.verdict in ("lean", "stop"):
        events.add(conn, SOURCE, "pool.changed", f"{pool.verdict}:{clock.stamp(now)}",
                   f"Usage pool is {pool.verdict}: {pool.detail}. "
                   + ("No new workers start." if pool.verdict == "stop"
                      else f"New workers start only while fewer than {pool.cap} are live."))
        asks.file(conn, asks.Draft(
            title=f"Usage is running {'too ' if pool.verdict == 'stop' else ''}hot: what now?",
            why=f"The pool verdict changed to {pool.verdict}: {pool.detail}",
            options=POOL_OPTIONS, recommended=1, source="system", key=POOL_ASK_KEY,
            importance=3, urgency=3 if pool.verdict == "stop" else 2), actor="anvild")
    elif before is not None and pool.verdict == "ok":
        events.add(conn, SOURCE, "pool.eased", clock.stamp(now),
                   f"Usage pool is back to ok: {pool.detail}")
        asks.close_by_key(conn, POOL_ASK_KEY)
    return pool


def tick(deps: Deps, now: datetime | None = None) -> Report:
    moment = now or clock.utc_now()
    read = collect_seats(deps, moment)
    read += finish_probes(deps, moment)
    probed = start_probes(deps, moment)
    pool = judge_pool(deps, moment)
    return Report(read, probed, pool.verdict)
