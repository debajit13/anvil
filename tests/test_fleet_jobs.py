from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from anvil.core import db
from anvil.fleet import jobs, ledger


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    connection = db.open_db(tmp_path / "anvil.db")
    db.migrate(connection)
    return connection


def make(conn: sqlite3.Connection, ticket: str | None = "SBX-1") -> jobs.Job:
    return jobs.create_job(conn, label="sbx-1", ticket=ticket, brief_sha="s", brief_path="/b")


def test_one_active_job_per_ticket(conn: sqlite3.Connection) -> None:
    first = make(conn)
    with pytest.raises(jobs.JobError, match="already has an active job"):
        make(conn)
    jobs.retire(conn, first.id)
    assert make(conn).status == "active"


def test_jobs_without_a_ticket_do_not_clash(conn: sqlite3.Connection) -> None:
    make(conn, None)
    make(conn, None)


def test_one_running_attempt_per_job(conn: sqlite3.Connection) -> None:
    job = make(conn)
    first = jobs.start_attempt(conn, job.id, "u1")
    with pytest.raises(jobs.JobError, match="running attempt"):
        jobs.start_attempt(conn, job.id, "u2")
    jobs.end_attempt(conn, job.id, first.seq, "lost")
    second = jobs.start_attempt(conn, job.id, "u2")
    assert (second.seq, second.outcome) == (2, "running")
    assert jobs.running_attempt(conn, job.id) == second
    assert jobs.attempt_for_seat(conn, "u1").outcome == "lost"  # type: ignore[union-attr]


def test_running_does_not_end_an_attempt(conn: sqlite3.Connection) -> None:
    job = make(conn)
    attempt = jobs.start_attempt(conn, job.id, "u1")
    with pytest.raises(jobs.JobError):
        jobs.end_attempt(conn, job.id, attempt.seq, "running")


def test_legs_are_numbered_and_open_prs_counted(conn: sqlite3.Connection) -> None:
    job = make(conn)
    leg = jobs.add_leg(conn, job.id, repo="sandbox", repo_path="/r", branch="SBX-1-x",
                       base="main", worktree="/w", created_worktree=True)
    assert (leg.seq, leg.status, leg.created_worktree) == (1, "open", True)
    assert jobs.open_pr_count(conn) == 0
    jobs.set_leg(conn, job.id, 1, pr_url="https://github.com/o/r/pull/1")
    assert jobs.open_pr_count(conn) == 1
    jobs.set_leg(conn, job.id, 1, status="merged")
    assert jobs.open_pr_count(conn) == 0
    with pytest.raises(jobs.JobError):
        jobs.set_leg(conn, job.id, 1, status="weird")
    with pytest.raises(jobs.JobError):
        jobs.set_leg(conn, job.id, 1, repo="other")


def test_find_job_by_label_ticket_or_id(conn: sqlite3.Connection) -> None:
    job = make(conn)
    for name in (job.id, "sbx-1", "SBX-1"):
        assert jobs.find_job(conn, name) == job


def test_delete_job_removes_its_rows(conn: sqlite3.Connection) -> None:
    job = make(conn)
    jobs.add_leg(conn, job.id, repo=None, repo_path=None, branch=None, base=None, worktree=None,
                 created_worktree=False)
    jobs.start_attempt(conn, job.id, "u1")
    jobs.delete_job(conn, job.id)
    assert jobs.find_job(conn, job.id) is None
    assert jobs.legs_of(conn, job.id) == []


def test_ledger_keeps_newest_first(conn: sqlite3.Connection) -> None:
    ledger.record(conn, ledger.SPAWN_REFUSED, "no seat", ticket="SBX-1")
    ledger.record(conn, ledger.BRIEF_REJECTED, "acceptance missing", ticket="SBX-1")
    assert [e.kind for e in ledger.recent(conn)] == [ledger.BRIEF_REJECTED,
                                                     ledger.SPAWN_REFUSED]
