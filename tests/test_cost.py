from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from pathlib import Path

import pytest

from anvil.core import clock, db
from anvil.core.config import Config, CoordinatorConfig
from anvil.daemon import context
from anvil.fleet import cost, jobs
from anvil.runtime.transcript import Usage, summarize


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv("ANVIL_HOME", str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


def reading(conn: sqlite3.Connection, session: str, spent: float, tokens: int = 50_000) -> None:
    conn.execute("INSERT OR REPLACE INTO seat_readings (session_id, at, context_tokens, "
                 "cost_usd) VALUES (?, ?, ?, ?)", (session, clock.stamp(), tokens, spent))


def job(conn: sqlite3.Connection, label: str, seats: list[tuple[str, float]],
        pr: str | None = None) -> None:
    made = jobs.create_job(conn, label=label, ticket=label.upper(), brief_sha="s", brief_path="b")
    jobs.add_leg(conn, made.id, repo="r", repo_path="/r", branch="b", base="main", worktree=None,
                 created_worktree=False)
    for uuid, spent in seats:
        attempt = jobs.start_attempt(conn, made.id, uuid)
        reading(conn, uuid, spent)
        jobs.end_attempt(conn, made.id, attempt.seq, "reaped")
    if pr:
        conn.execute("UPDATE legs SET pr_url = ? WHERE job = ?", (pr, made.id))
        conn.execute("INSERT INTO merges (url, head_sha, decision, unmet, at, by) "
                     "VALUES (?, 'abc', 'merged', '[]', ?, 'anvild')", (pr, clock.stamp()))


def test_spend_adds_every_attempt_and_divides_by_merged_prs(conn: sqlite3.Connection) -> None:
    job(conn, "sbx-1", [("a1", 0.40), ("a2", 0.20)], pr="https://x/pull/1")
    job(conn, "sbx-2", [("b1", 0.30)], pr="https://x/pull/2")
    job(conn, "sbx-3", [("c1", 0.90)])
    conn.execute("INSERT INTO coordinators (uuid, tmux_session, started_at) "
                 "VALUES ('k1', 'anvil-coord', ?)", (clock.stamp(),))
    reading(conn, "k1", 2.0, tokens=190_000)
    spend = cost.spend_since(conn, clock.utc_now() - timedelta(hours=1))
    assert spend.workers == pytest.approx(1.80)
    assert spend.coordinator == pytest.approx(2.0)
    assert spend.merged_prs == 2
    assert spend.per_merged_pr == pytest.approx(0.90)
    by_label = {j.label: j for j in cost.jobs_since(conn, clock.utc_now() - timedelta(hours=1))}
    assert (by_label["sbx-1"].attempts, by_label["sbx-1"].merged) == (2, True)
    assert not by_label["sbx-3"].merged


def test_the_coordinator_is_told_once_when_its_context_passes_the_line(
        conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO coordinators (uuid, tmux_session, started_at) "
                 "VALUES ('k1', 'anvil-coord', ?)", (clock.stamp(),))
    config = Config(coordinator=CoordinatorConfig(restart_tokens=180_000))
    reading(conn, "k1", 1.0, tokens=120_000)
    assert not context.check(conn, config)
    reading(conn, "k1", 1.5, tokens=185_000)
    assert context.check(conn, config)
    assert not context.check(conn, config)
    row = conn.execute("SELECT verdict, text FROM events WHERE kind = 'coord.context'").fetchone()
    assert row["verdict"] == "wake"
    assert "185,000 tokens" in row["text"]
    assert "anvil coord restart" in row["text"]


def test_a_retired_coordinator_is_not_watched(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO coordinators (uuid, tmux_session, started_at, retired_at) "
                 "VALUES ('k1', 'anvil-coord', ?, ?)", (clock.stamp(), clock.stamp()))
    reading(conn, "k1", 1.0, tokens=400_000)
    assert not context.check(conn, Config())


def assistant(message_id: str, model: str, **usage: int) -> str:
    return json.dumps({"type": "assistant", "message": {"id": message_id, "model": model,
                                                        "usage": usage, "content": []}})


def test_transcript_usage_is_tallied_per_model_and_the_last_context_kept() -> None:
    lines = [assistant("m1", "opus", input_tokens=10, cache_creation_input_tokens=5000,
                       cache_read_input_tokens=0, output_tokens=200),
             assistant("m1", "opus", input_tokens=10, output_tokens=200),
             assistant("m2", "haiku", input_tokens=3, cache_creation_input_tokens=10,
                       cache_read_input_tokens=5000, output_tokens=40)]
    summary = summarize(lines)
    assert dict(summary.by_model) == {"opus": Usage(10, 5000, 0, 200),
                                      "haiku": Usage(3, 10, 5000, 40)}
    assert summary.last_usage.context == 5013
    assert summary.total == Usage(13, 5010, 5000, 240)
