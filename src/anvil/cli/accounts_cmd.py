from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from datetime import timedelta
from typing import Any

from anvil.cli.common import help_handler
from anvil.cli.fleetctx import Fleet, fail
from anvil.core import clock
from anvil.daemon import accounts as reader
from anvil.fleet import accounts

NO_ACCOUNT = 3


def register(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "accounts", help="account profiles, their usage readings and the usage pool")
    sub = parser.add_subparsers(title="accounts commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    listed = sub.add_parser("list", help="each profile's last reading, live seats and the pool")
    listed.add_argument("--json", action="store_true")
    listed.set_defaults(handler=run_list)
    picked = sub.add_parser("pick", help="the profile the next worker (or coordinator) would get")
    picked.add_argument("--role", choices=["worker", "coordinator"], default="worker")
    picked.set_defaults(handler=run_pick)
    readings = sub.add_parser("readings", help="recent readings, newest first")
    readings.add_argument("--profile")
    readings.add_argument("--hours", type=float, default=2.0)
    readings.set_defaults(handler=run_readings)
    read = sub.add_parser("read", help="read usage now: seats' statuslines, then an idle probe "
                                       "session for each profile with no fresh reading")
    read.set_defaults(handler=run_read)


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:.0f}%"


def _until(stamp: str | None) -> str:
    if not stamp:
        return ""
    hours = (clock.parse(stamp) - clock.utc_now()).total_seconds() / 3600
    return f"{hours:.0f}h" if hours >= 1 else f"{max(0.0, hours) * 60:.0f}m"


def _flags(profile: accounts.Profile) -> str:
    marks = [m for m, on in (("coordinators only", profile.coordinators_only),
                             ("reserve", profile.reserve)) if on]
    return f"  ({', '.join(marks)})" if marks else ""


def run_list(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        found = accounts.standings(fleet.conn, fleet.config.accounts)
        pool = accounts.last_pool(fleet.conn)
    finally:
        fleet.close()
    if args.json:
        print(json.dumps({"accounts": [{"profile": asdict(s.profile), "state": s.state,
                                        "reading": asdict(s.reading) if s.reading else None,
                                        "live": s.live, "recent_starts": s.recent_starts}
                                       for s in found],
                          "pool": asdict(pool) if pool else None}, indent=2))
        return 0
    print(f"{'PROFILE':<14}{'STATE':<12}{'WEEK':>6}{'RESETS':>8}{'5H':>6}{'RESETS':>8}"
          f"{'LIVE':>6}  READ")
    for standing in found:
        reading = standing.reading
        print(f"{standing.profile.name:<14}{standing.state:<12}"
              f"{_percent(reading.seven_day_pct if reading else None):>6}"
              f"{_until(reading.seven_day_resets if reading else None):>8}"
              f"{_percent(reading.five_hour_pct if reading else None):>6}"
              f"{_until(reading.five_hour_resets if reading else None):>8}"
              f"{standing.live:>6}  {reading.at if reading else 'never'}"
              f"{_flags(standing.profile)}")
    print(f"\npool: {pool.verdict}: {pool.detail}" if pool else "\npool: not judged yet")
    return 0


def run_pick(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        config = fleet.config.accounts
        picked = accounts.pick(accounts.standings(fleet.conn, config), args.role, config)
    finally:
        fleet.close()
    if picked.profile is None:
        return fail(picked.why, NO_ACCOUNT)
    print(picked.why)
    for reason in picked.excluded:
        print(f"  passed over  {reason}")
    return 0


def run_readings(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        since = clock.utc_now() - timedelta(hours=args.hours)
        found = accounts.readings_since(fleet.conn, since)
    finally:
        fleet.close()
    for reading in reversed(found):
        if args.profile and reading.profile != args.profile:
            continue
        week, five = _percent(reading.seven_day_pct), _percent(reading.five_hour_pct)
        print(f"{reading.at}  {reading.profile:<14}{reading.state:<12}{reading.source:<7}"
              f"week {week:>5}  5h {five:>5}")
    return 0


def run_read(_args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        report = reader.tick(reader.Deps(fleet.conn, fleet.config, fleet.runtime))
    finally:
        fleet.close()
    print(f"read from seats: {', '.join(report.read) or 'none'}")
    if report.probed:
        print(f"probing: {', '.join(report.probed)} (anvild records the result within "
              f"{fleet.config.accounts.probe_timeout}s)")
    print(f"pool: {report.pool}")
    return 0
