from __future__ import annotations

from anvil.events import store as events
from anvil.fleet import jobs, reap, seats
from anvil.github import pulls

SOURCE = "anvild"


def merged_seats(deps: reap.Deps) -> list[seats.Seat]:
    found: list[seats.Seat] = []
    for seat in seats.all_seats(deps.conn):
        if not seat.job_id:
            continue
        legs = [leg for leg in jobs.legs_of(deps.conn, seat.job_id) if leg.pr_url]
        if not legs:
            continue
        states: list[str] = []
        for leg in legs:
            if leg.status == "merged":
                states.append("MERGED")
                continue
            try:
                states.append(pulls.pr_state(deps.gh, leg.pr_url or ""))
            except pulls.PullError:
                states.append("UNKNOWN")
        if all(state == "MERGED" for state in states):
            found.append(seat)
    return found


def tick(deps: reap.Deps) -> list[str]:
    done: list[str] = []
    for seat in merged_seats(deps):
        try:
            reaped = reap.reap(deps, seat.uuid)
        except reap.ReapError as refused:
            events.add(deps.conn, SOURCE, "seat.unreapable", seat.uuid,
                       f"{seat.label}: its PRs are merged but it cannot be reaped: {refused}")
            continue
        events.add(deps.conn, SOURCE, "seat.reaped", seat.uuid,
                   f"{reaped.label} reaped after its PRs merged")
        done.append(reaped.label)
    return done
