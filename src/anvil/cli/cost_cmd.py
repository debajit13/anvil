from __future__ import annotations

import argparse
from typing import Any

from anvil.cli.fleetctx import Fleet, fail
from anvil.core import clock, durations
from anvil.fleet import cost
from anvil.runtime.transcript import TranscriptReader, Usage


def register(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "cost", help="what the fleet spent: live workers' cost and context, jobs, the day")
    parser.add_argument("--since", default="24h", help="how far back for jobs (default 24h)")
    parser.add_argument("--tokens", action="store_true",
                        help="read each live worker's transcript for its token breakdown")
    parser.set_defaults(handler=run_cost)


def _money(value: float | None) -> str:
    return "—" if value is None else f"${value:.2f}"


def _thousands(value: int | None) -> str:
    return "—" if value is None else f"{value / 1000:.0f}K"


def _breakdown(usage: Usage) -> str:
    return (f"in {_thousands(usage.input)} · cache write {_thousands(usage.cache_write)} · "
            f"cache read {_thousands(usage.cache_read)} · out {_thousands(usage.output)}")


def run_cost(args: argparse.Namespace) -> int:
    try:
        since = clock.utc_now() - durations.parse(args.since)
    except ValueError as bad:
        return fail(str(bad))
    fleet = Fleet()
    try:
        live = cost.live_seats(fleet.conn)
        jobs = cost.jobs_since(fleet.conn, since)
        spend = cost.spend_since(fleet.conn, since)
        coordinator = cost.coordinator_context(fleet.conn)
        paths = {c.uuid: fleet.runtime.transcript_path(c.uuid) for c in live} if args.tokens \
            else {}
        limit = fleet.config.coordinator.restart_tokens
    finally:
        fleet.close()
    print("LIVE WORKERS")
    for seat in live:
        print(f"  {seat.label:<16}{seat.state:<11}{_money(seat.cost):>8}  context "
              f"{_thousands(seat.context):>5}  {seat.model}")
        if seat.uuid in paths:
            print(f"    {_breakdown(TranscriptReader(paths[seat.uuid]).summary().total)}")
    if not live:
        print("  none")
    print(f"\nJOBS SINCE {clock.stamp(since)}")
    for job in jobs:
        mark = "merged" if job.merged else ""
        print(f"  {job.label:<16}{job.ticket or '':<10}{job.attempts:>3} attempts"
              f"{_money(job.cost):>9}  {mark}")
    print(f"\nSPENT  {_money(spend.total)}  workers {_money(spend.workers)} · coordinator "
          f"{_money(spend.coordinator)} · reviews {_money(spend.reviews)} · digest "
          f"{_money(spend.digest)}")
    print(f"       {spend.merged_prs} merged PRs, {_money(spend.per_merged_pr)} of worker cost "
          "each (API-equivalent, from Claude Code's own statusline)")
    if coordinator:
        print(f"\ncoordinator context {_thousands(coordinator[1])} of a "
              f"{_thousands(limit)} restart line")
    return 0
