from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from anvil.core import db
from anvil.fleet import neighbours, seats


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    connection = db.open_db(tmp_path / "anvil.db")
    db.migrate(connection)
    return connection


def seat(conn: sqlite3.Connection, tmp_path: Path, label: str, repo: str,
         branch: str | None = None) -> str:
    tree = tmp_path / label
    tree.mkdir()
    seats.create(conn, uuid=f"u-{label}", label=label, workdir=str(tree), model="m", effort="",
                 brief_path="/b", brief_sha="s")
    seats.update(conn, f"u-{label}", {"repo": repo, "branch": branch, "worktree": str(tree),
                                      "base": "main", "live_status": "busy"}, actor="anvil")
    return f"u-{label}"


CHANGES = {"w1": ["README.md"], "w2": ["calc.py", "tests/test_calc.py"], "w3": ["x.py"]}


def changed(path: Path, _base: str) -> list[str]:
    return CHANGES.get(path.name, [])


def test_same_repo_workers_with_overlap_first(conn: sqlite3.Connection, tmp_path: Path) -> None:
    seat(conn, tmp_path, "w1", "sandbox", "SBX-3-readme")
    seat(conn, tmp_path, "w2", "sandbox", "SBX-2-calc")
    seat(conn, tmp_path, "w3", "other", "x")
    me = seat(conn, tmp_path, "me", "sandbox")
    found = neighbours.find(conn, "sandbox", exclude=me, focus=["calc.py"], changed=changed)
    assert [n.label for n in found] == ["w2", "w1"]
    assert neighbours.lines(found) == [
        "- w2 on `SBX-2-calc`: changes `calc.py`, `tests/test_calc.py`; overlaps yours on "
        "`calc.py`",
        "- w1 on `SBX-3-readme`: changes `README.md`",
    ]


def test_gone_seats_are_not_neighbours(conn: sqlite3.Connection, tmp_path: Path) -> None:
    uuid = seat(conn, tmp_path, "w1", "sandbox")
    seats.update(conn, uuid, {"live_status": "gone"}, actor="anvil")
    assert neighbours.find(conn, "sandbox", changed=changed) == []


def test_the_block_is_capped(conn: sqlite3.Connection, tmp_path: Path) -> None:
    for n in range(20):
        seat(conn, tmp_path, f"n{n:02d}", "sandbox")
    shown = neighbours.lines(neighbours.find(conn, "sandbox", changed=changed))
    assert len(shown) == neighbours.MAX_LINES
    assert shown[-1] == "- … and 6 more (run `anvil neighbours`)"
    assert shown[0] == "- n00 with no branch yet: no changes yet"
