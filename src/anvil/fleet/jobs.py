from __future__ import annotations

import sqlite3
import uuid as uuidlib
from dataclasses import dataclass, fields

from anvil.core import clock

LEG_STATUSES = ("open", "merged", "closed")
OUTCOMES = ("running", "finished", "lost", "reaped", "superseded")


class JobError(Exception):
    pass


@dataclass(frozen=True)
class Job:
    id: str
    label: str
    ticket: str | None
    status: str
    brief_sha: str | None
    brief_path: str | None
    created_at: str
    retired_at: str | None


@dataclass(frozen=True)
class Leg:
    job: str
    seq: int
    repo: str | None
    repo_path: str | None
    branch: str | None
    base: str | None
    worktree: str | None
    created_worktree: bool
    pr_url: str | None
    status: str


@dataclass(frozen=True)
class Attempt:
    job: str
    seq: int
    seat_uuid: str
    started: str
    ended: str | None
    outcome: str
    handoff: str | None


def _columns(cls: type) -> str:
    return ", ".join(f.name for f in fields(cls))


def _job(row: sqlite3.Row) -> Job:
    return Job(**{f.name: row[f.name] for f in fields(Job)})


def _leg(row: sqlite3.Row) -> Leg:
    values = {f.name: row[f.name] for f in fields(Leg)}
    values["created_worktree"] = bool(values["created_worktree"])
    return Leg(**values)


def _attempt(row: sqlite3.Row) -> Attempt:
    return Attempt(**{f.name: row[f.name] for f in fields(Attempt)})


def create_job(conn: sqlite3.Connection, *, label: str, ticket: str | None, brief_sha: str,
               brief_path: str) -> Job:
    job_id = str(uuidlib.uuid4())
    now = clock.stamp()
    try:
        conn.execute("INSERT INTO jobs (id, label, ticket, status, brief_sha, brief_path, "
                     "created_at, updated_at) VALUES (?, ?, ?, 'active', ?, ?, ?, ?)",
                     (job_id, label, ticket, brief_sha, brief_path, now, now))
    except sqlite3.IntegrityError as clash:
        raise JobError(f"{ticket} already has an active job") from clash
    return get_job(conn, job_id)


def get_job(conn: sqlite3.Connection, job_id: str) -> Job:
    row = conn.execute(f"SELECT {_columns(Job)} FROM jobs WHERE id = ?", (job_id,)).fetchone()
    if row is None:
        raise JobError(f"no job {job_id}")
    return _job(row)


def find_job(conn: sqlite3.Connection, name: str) -> Job | None:
    row = conn.execute(f"SELECT {_columns(Job)} FROM jobs WHERE id = ? OR label = ? OR ticket = ? "
                       "ORDER BY status = 'active' DESC, created_at DESC LIMIT 1",
                       (name, name, name)).fetchone()
    return _job(row) if row else None


def active_job_for_ticket(conn: sqlite3.Connection, ticket: str) -> Job | None:
    row = conn.execute(f"SELECT {_columns(Job)} FROM jobs WHERE ticket = ? AND status = 'active'",
                       (ticket,)).fetchone()
    return _job(row) if row else None


def add_leg(conn: sqlite3.Connection, job_id: str, *, repo: str | None, repo_path: str | None,
            branch: str | None, base: str | None, worktree: str | None,
            created_worktree: bool) -> Leg:
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM legs WHERE job = ?",
                       (job_id,)).fetchone()
    seq = int(row[0])
    now = clock.stamp()
    conn.execute("INSERT INTO legs (job, seq, repo, repo_path, branch, base, worktree, "
                 "created_worktree, status, created_at, updated_at) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
                 (job_id, seq, repo, repo_path, branch, base, worktree, int(created_worktree),
                  now, now))
    return legs_of(conn, job_id)[-1]


def legs_of(conn: sqlite3.Connection, job_id: str) -> list[Leg]:
    rows = conn.execute(f"SELECT {_columns(Leg)} FROM legs WHERE job = ? ORDER BY seq",
                        (job_id,))
    return [_leg(row) for row in rows]


def set_leg(conn: sqlite3.Connection, job_id: str, seq: int, **changes: str | None) -> None:
    allowed = {"pr_url", "status", "branch", "worktree"}
    unknown = set(changes) - allowed
    if unknown:
        raise JobError(f"cannot set {', '.join(sorted(unknown))} on a leg")
    status = changes.get("status")
    if status is not None and status not in LEG_STATUSES:
        raise JobError(f"{status} is not a leg status")
    for key, value in changes.items():
        conn.execute(f"UPDATE legs SET {key} = ?, updated_at = ? WHERE job = ? AND seq = ?",
                     (value, clock.stamp(), job_id, seq))


def start_attempt(conn: sqlite3.Connection, job_id: str, seat_uuid: str) -> Attempt:
    row = conn.execute("SELECT COALESCE(MAX(seq), 0) + 1 FROM attempts WHERE job = ?",
                       (job_id,)).fetchone()
    seq = int(row[0])
    now = clock.stamp()
    try:
        conn.execute("INSERT INTO attempts (job, seq, seat_uuid, started, outcome, created_at, "
                     "updated_at) VALUES (?, ?, ?, ?, 'running', ?, ?)",
                     (job_id, seq, seat_uuid, now, now, now))
    except sqlite3.IntegrityError as clash:
        raise JobError(f"job {job_id} already has a running attempt") from clash
    return attempts_of(conn, job_id)[-1]


def attempts_of(conn: sqlite3.Connection, job_id: str) -> list[Attempt]:
    rows = conn.execute(f"SELECT {_columns(Attempt)} FROM attempts WHERE job = ? ORDER BY seq",
                        (job_id,))
    return [_attempt(row) for row in rows]


def running_attempt(conn: sqlite3.Connection, job_id: str) -> Attempt | None:
    found = [a for a in attempts_of(conn, job_id) if a.outcome == "running"]
    return found[0] if found else None


def attempt_for_seat(conn: sqlite3.Connection, seat_uuid: str) -> Attempt | None:
    row = conn.execute(f"SELECT {_columns(Attempt)} FROM attempts WHERE seat_uuid = ?",
                       (seat_uuid,)).fetchone()
    return _attempt(row) if row else None


def end_attempt(conn: sqlite3.Connection, job_id: str, seq: int, outcome: str,
                handoff: str | None = None) -> None:
    if outcome not in OUTCOMES or outcome == "running":
        raise JobError(f"{outcome} does not end an attempt")
    now = clock.stamp()
    conn.execute("UPDATE attempts SET outcome = ?, ended = ?, handoff = COALESCE(?, handoff), "
                 "updated_at = ? WHERE job = ? AND seq = ?",
                 (outcome, now, handoff, now, job_id, seq))


def retire(conn: sqlite3.Connection, job_id: str) -> None:
    now = clock.stamp()
    conn.execute("UPDATE jobs SET status = 'retired', retired_at = ?, updated_at = ? "
                 "WHERE id = ?", (now, now, job_id))


def delete_job(conn: sqlite3.Connection, job_id: str) -> None:
    for table, key in (("attempts", "job"), ("legs", "job"), ("jobs", "id")):
        conn.execute(f"DELETE FROM {table} WHERE {key} = ?", (job_id,))


def open_pr_count(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COUNT(*) FROM legs JOIN jobs ON jobs.id = legs.job "
                       "WHERE legs.status = 'open' AND legs.pr_url IS NOT NULL "
                       "AND jobs.status = 'active'").fetchone()
    return int(row[0])
