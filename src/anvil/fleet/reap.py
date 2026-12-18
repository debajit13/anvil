from __future__ import annotations

import re
import shutil
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from anvil.briefs import issues
from anvil.core import paths
from anvil.core.config import Config
from anvil.fleet import accounts, git, jobs, ledger, seats
from anvil.fleet.spawn import worker_env
from anvil.github import pulls
from anvil.github.gh import GhRunner
from anvil.runtime.base import Session
from anvil.runtime.deliver import Delivery, Mode
from anvil.runtime.launch import LaunchSpec
from anvil.runtime.status import Verdict

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
RESUMED_NOTE = ("Anvil restarted your session after it stopped unexpectedly. Carry on from where "
                "you left off; read your dispatch again if you need it.")

Class = Literal["alive", "resumable", "gone"]


class Controls(Protocol):
    def start(self, spec: LaunchSpec) -> Session: ...

    def stop(self, uuid: str) -> None: ...

    def status(self, uuid: str) -> Verdict: ...

    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery: ...

    def transcript_path(self, uuid: str) -> Path: ...

    def sessions(self) -> list[str]: ...


class ReapError(Exception):
    pass


@dataclass(frozen=True)
class Deps:
    conn: sqlite3.Connection
    runtime: Controls
    config: Config
    gh: GhRunner


@dataclass(frozen=True)
class Reaped:
    label: str
    removed: tuple[str, ...]


@dataclass(frozen=True)
class Classified:
    seat: seats.Seat
    kind: Class
    why: str


@dataclass(frozen=True)
class Reconciled:
    classified: tuple[Classified, ...]
    orphans: tuple[str, ...]
    applied: tuple[str, ...]


def _leg_states(deps: Deps, legs: list[jobs.Leg]) -> dict[int, str]:
    states: dict[int, str] = {}
    for leg in legs:
        if not leg.pr_url:
            continue
        try:
            states[leg.seq] = pulls.pr_state(deps.gh, leg.pr_url)
        except pulls.PullError as failure:
            raise ReapError(str(failure)) from failure
    return states


def _check_tree(leg: jobs.Leg, state: str | None = None) -> str | None:
    if not leg.created_worktree or not leg.worktree or not Path(leg.worktree).is_dir():
        return None
    tree = Path(leg.worktree)
    dirty = git.dirty_lines(tree)
    if dirty:
        return f"{tree} has uncommitted changes ({len(dirty)} path(s), e.g. {dirty[0].strip()})"
    if state == "MERGED":
        return None
    if leg.branch and leg.base:
        if leg.repo_path:
            git.fetch(Path(leg.repo_path), leg.base)
        ahead = git.unpushed_commits(tree, leg.branch, leg.base)
        if ahead:
            return f"{tree} has {ahead} commit(s) on {leg.branch} that are not pushed"
    return None


def reap(deps: Deps, name: str, *, force: bool = False) -> Reaped:
    seat = seats.require(deps.conn, name)
    job = jobs.get_job(deps.conn, seat.job_id) if seat.job_id else None
    legs = jobs.legs_of(deps.conn, job.id) if job else []
    states = _leg_states(deps, legs)
    still_open = [leg.pr_url for leg in legs if states.get(leg.seq) == "OPEN"]
    if still_open and not force:
        raise ReapError(f"{seat.label}: {still_open[0]} is still open (use --force to reap "
                        "anyway; the PR stays open)")
    problems = [p for leg in legs if (p := _check_tree(leg, states.get(leg.seq)))]
    if problems:
        raise ReapError(f"{seat.label}: {problems[0]}; nothing was touched")
    removed = _remove(deps, seat, job, legs, states)
    ledger.record(deps.conn, ledger.SEAT_REAPED, ", ".join(removed) or "nothing on disk",
                  seat=seat.uuid, ticket=seat.ticket)
    return Reaped(seat.label, tuple(removed))


def _remove(deps: Deps, seat: seats.Seat, job: jobs.Job | None, legs: list[jobs.Leg],
            states: dict[int, str]) -> list[str]:
    deps.runtime.stop(seat.uuid)
    removed: list[str] = []
    for leg in legs:
        if leg.created_worktree and leg.repo_path and leg.worktree and Path(leg.worktree).exists():
            git.worktree_remove(Path(leg.repo_path), Path(leg.worktree))
            removed.append(leg.worktree)
        if leg.created_worktree and leg.repo_path and leg.branch and git.branch_exists(
                Path(leg.repo_path), leg.branch):
            git.branch_delete(Path(leg.repo_path), leg.branch)
            removed.append(f"branch {leg.branch}")
        state = states.get(leg.seq)
        if job and state in ("MERGED", "CLOSED"):
            jobs.set_leg(deps.conn, job.id, leg.seq, status=state.lower())
    removed += _remove_files(seat)
    if job:
        attempt = jobs.attempt_for_seat(deps.conn, seat.uuid)
        if attempt and attempt.outcome == "running":
            jobs.end_attempt(deps.conn, job.id, attempt.seq, "reaped")
        jobs.retire(deps.conn, job.id)
        _unmark(deps, seat)
    seats.forget(deps.conn, seat.uuid)
    return removed


def _remove_files(seat: seats.Seat) -> list[str]:
    removed: list[str] = []
    relays = sorted(paths.relays_dir().glob(f"{seat.uuid}-*.md")) if paths.relays_dir().exists() \
        else []
    for relay in relays:
        relay.unlink(missing_ok=True)
    if relays:
        removed.append(f"{len(relays)} relay file(s)")
    archive = paths.briefs_dir() / "archive"
    for brief in (paths.briefs_dir() / f"{seat.uuid}.md",
                  paths.briefs_dir() / f"{seat.uuid}.brief.md"):
        if brief.exists():
            archive.mkdir(parents=True, exist_ok=True)
            shutil.copy2(brief, archive / brief.name)
            brief.unlink()
            removed.append(f"brief {brief.name} (archived)")
    return removed


def _unmark(deps: Deps, seat: seats.Seat) -> None:
    if not seat.ticket:
        return
    try:
        ref = issues.parse_key(seat.ticket, deps.config.issues.prefixes)
        issues.unmark_working(deps.gh, ref)
    except issues.IssueError as failure:
        ledger.record(deps.conn, "issue.write_failed", str(failure), seat=seat.uuid,
                      ticket=seat.ticket)


def reap_merged(deps: Deps) -> list[Reaped]:
    done: list[Reaped] = []
    for seat in seats.all_seats(deps.conn):
        if not seat.job_id:
            continue
        legs = jobs.legs_of(deps.conn, seat.job_id)
        with_prs = [leg for leg in legs if leg.pr_url]
        if not with_prs:
            continue
        states = _leg_states(deps, with_prs)
        if all(states.get(leg.seq) == "MERGED" for leg in with_prs):
            done.append(reap(deps, seat.uuid))
    return done


def kill(deps: Deps, name: str, *, forget: bool = False) -> seats.Seat:
    seat = seats.require(deps.conn, name)
    deps.runtime.stop(seat.uuid)
    if forget:
        seats.forget(deps.conn, seat.uuid)
        return seat
    return seats.update(deps.conn, seat.uuid, {"paused": 1, "live_status": seats.GONE,
                                               "live_source": "pane"}, actor="owner")


def _counts(conn: sqlite3.Connection, seat: seats.Seat) -> bool:
    if seat.job_id is None:
        return True
    attempt = jobs.attempt_for_seat(conn, seat.uuid)
    return attempt is not None and attempt.outcome == "running"


def classify(deps: Deps, seat: seats.Seat) -> Classified:
    alive = deps.runtime.status(seat.uuid).status != seats.GONE
    if alive:
        return Classified(seat, "alive", "its terminal is up")
    if not deps.runtime.transcript_path(seat.uuid).exists():
        return Classified(seat, "gone", "no terminal and no transcript")
    if seat.paused:
        return Classified(seat, "resumable", "stopped with `anvil kill`; --apply leaves it be")
    return Classified(seat, "resumable", "its terminal is gone and its transcript is there")


def reconcile(deps: Deps, *, apply: bool = False) -> Reconciled:
    known = {seat.uuid for seat in seats.all_seats(deps.conn)}
    classified = tuple(classify(deps, seat) for seat in seats.all_seats(deps.conn)
                       if _counts(deps.conn, seat))
    orphans = tuple(name for name in deps.runtime.sessions()
                    if UUID.match(name) and name not in known)
    applied: list[str] = []
    if apply:
        for item in classified:
            if item.kind == "resumable" and not item.seat.paused:
                resume(deps, item.seat)
                applied.append(f"resumed {item.seat.label}")
            elif item.kind == "gone":
                _drop(deps, item.seat)
                applied.append(f"dropped {item.seat.label}")
    return Reconciled(classified, orphans, tuple(applied))


def resume(deps: Deps, seat: seats.Seat) -> None:
    runtime = deps.config.runtime
    spec = LaunchSpec(uuid=seat.uuid, model=seat.model or deps.config.models.mid,
                      effort=seat.effort or "", launch_dir=paths.launch_dir(),
                      settings_path=accounts.write_worker_settings(deps.config),
                      claude_bin=runtime.claude_bin,
                      compact_window=runtime.compact_window, config_dir=seat.config_dir,
                      resume=True, env=worker_env(paths.anvil_home()))
    seats.update(deps.conn, seat.uuid, {"live_status": "booting", "live_source": None},
                 actor="anvil")
    deps.runtime.start(spec)
    deps.runtime.deliver(seat.uuid, RESUMED_NOTE, None, "force")


def _drop(deps: Deps, seat: seats.Seat) -> None:
    if seat.job_id:
        attempt = jobs.attempt_for_seat(deps.conn, seat.uuid)
        if attempt and attempt.outcome == "running":
            jobs.end_attempt(deps.conn, seat.job_id, attempt.seq, "lost")
    seats.forget(deps.conn, seat.uuid)
