from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from anvil.core import clock, db
from anvil.review import stats

PR = "https://github.com/o/r/pull/1"
DIVIDE = {"severity": "should", "path": "calc.py",
          "claim": "divide by zero raises the wrong error for the owner's decision"}
NIT = {"severity": "nit", "path": "calc.py", "claim": "power(0, -1) raises ZeroDivisionError"}


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv("ANVIL_HOME", str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


def review(conn: sqlite3.Connection, round_: int, verdict: str, findings: list[dict[str, str]],
           url: str = PR) -> None:
    conn.execute("INSERT INTO reviews (url, head_sha, round, verdict, findings, tokens, cost, "
                 "created_at) VALUES (?, ?, ?, ?, ?, 1000, 0.01, ?)",
                 (url, f"h{round_}", round_, verdict, json.dumps(findings), clock.stamp()))


def merged(conn: sqlite3.Connection, url: str = PR) -> None:
    conn.execute("INSERT INTO merges (url, head_sha, decision, unmet, at, by) "
                 "VALUES (?, 'h', 'merged', '[]', ?, 'anvild')", (url, clock.stamp()))


def test_a_finding_gone_from_the_next_round_was_acted_on(conn: sqlite3.Connection) -> None:
    review(conn, 1, "changes", [DIVIDE, NIT])
    review(conn, 2, "pass", [{**NIT, "claim": "still: power(0, -1) raises ZeroDivisionError"}])
    merged(conn)
    found = stats.gather(conn)
    assert found.fates["should"] == {"acted": 1}
    assert found.fates["nit"] == {"carried": 1, "open_at_merge": 1}
    assert (found.reviews, found.prs, found.passed_first_time) == (2, 1, 0)
    assert found.share("should", "acted") == 1.0
    assert found.tokens == 2000


def test_the_last_round_of_an_open_pr_is_pending(conn: sqlite3.Connection) -> None:
    review(conn, 1, "changes", [DIVIDE])
    found = stats.gather(conn)
    assert found.fates["should"] == {"pending": 1}
    assert found.share("should", "acted") is None


def test_claims_match_on_shared_words_in_the_same_file() -> None:
    one = stats.Finding(PR, 1, "nit", "calc.py", "power(0, -1) raises ZeroDivisionError")
    assert stats.same(one, stats.Finding(PR, 2, "nit", "calc.py",
                                         "power(0, -1) still raises ZeroDivisionError here"))
    assert not stats.same(one, stats.Finding(PR, 2, "nit", "other.py", one.claim))
    assert not stats.same(one, stats.Finding(PR, 2, "nit", "calc.py", "missing a docstring"))
