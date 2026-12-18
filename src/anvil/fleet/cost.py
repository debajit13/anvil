from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime

from anvil.core import clock


@dataclass(frozen=True)
class SeatCost:
    uuid: str
    label: str
    state: str
    model: str
    cost: float
    context: int | None
    at: str | None


@dataclass(frozen=True)
class JobCost:
    label: str
    ticket: str | None
    attempts: int
    cost: float
    merged: bool


@dataclass(frozen=True)
class Spend:
    workers: float
    coordinator: float
    reviews: float
    digest: float
    merged_prs: int

    @property
    def total(self) -> float:
        return self.workers + self.coordinator + self.reviews + self.digest

    @property
    def per_merged_pr(self) -> float | None:
        return self.workers / self.merged_prs if self.merged_prs else None


def live_seats(conn: sqlite3.Connection) -> list[SeatCost]:
    rows = conn.execute(
        "SELECT s.uuid, s.label, s.state, s.model, r.cost_usd, r.context_tokens, r.at "
        "FROM seats s LEFT JOIN seat_readings r ON r.session_id = s.uuid "
        "WHERE COALESCE(s.live_status, '') != 'gone' ORDER BY s.started_at")
    return [SeatCost(r["uuid"], r["label"], r["state"], r["model"], r["cost_usd"] or 0.0,
                     r["context_tokens"], r["at"]) for r in rows]


def jobs_since(conn: sqlite3.Connection, since: datetime) -> list[JobCost]:
    rows = conn.execute(
        "SELECT j.label, j.ticket, COUNT(a.seq) AS attempts, "
        "COALESCE(SUM(r.cost_usd), 0) AS cost, "
        "EXISTS (SELECT 1 FROM legs l JOIN merges m ON m.url = l.pr_url "
        "        WHERE l.job = j.id AND m.decision = 'merged') AS merged "
        "FROM jobs j JOIN attempts a ON a.job = j.id "
        "LEFT JOIN seat_readings r ON r.session_id = a.seat_uuid "
        "WHERE a.started >= ? GROUP BY j.id ORDER BY MIN(a.started)", (clock.stamp(since),))
    return [JobCost(r["label"], r["ticket"], int(r["attempts"]), float(r["cost"]),
                    bool(r["merged"])) for r in rows]


def _sum(conn: sqlite3.Connection, sql: str, since: datetime) -> float:
    row = conn.execute(sql, (clock.stamp(since),)).fetchone()
    return float(row[0] or 0.0)


def spend_since(conn: sqlite3.Connection, since: datetime) -> Spend:
    found = jobs_since(conn, since)
    coordinator = _sum(conn, "SELECT SUM(r.cost_usd) FROM coordinators c JOIN seat_readings r "
                             "ON r.session_id = c.uuid WHERE c.started_at >= ?", since)
    reviews = _sum(conn, "SELECT SUM(cost) FROM reviews WHERE created_at >= ?", since)
    digest = _sum(conn, "SELECT SUM(cost) FROM digest_runs WHERE at >= ?", since)
    return Spend(sum(j.cost for j in found), coordinator, reviews, digest,
                 sum(1 for j in found if j.merged))


def coordinator_context(conn: sqlite3.Connection) -> tuple[str, int, str] | None:
    row = conn.execute(
        "SELECT c.uuid, r.context_tokens, r.at FROM coordinators c JOIN seat_readings r "
        "ON r.session_id = c.uuid WHERE c.retired_at IS NULL AND r.context_tokens IS NOT NULL "
        "ORDER BY c.started_at DESC LIMIT 1").fetchone()
    if row is None:
        return None
    return str(row["uuid"]), int(row["context_tokens"]), str(row["at"])
