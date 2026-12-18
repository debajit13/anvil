from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path

import pytest

from anvil.core import db
from anvil.core.config import HeavyConfig
from anvil.fleet import heavy
from anvil.fleet.heavy import Machine, Request

ONE = HeavyConfig(slots=1, poll=0.01, kill_grace=1.0)


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv("ANVIL_HOME", str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


def outcomes(conn: sqlite3.Connection) -> list[str]:
    return [r["outcome"] for r in conn.execute("SELECT outcome FROM heavy_runs ORDER BY id")]


def test_slots_follow_cores_unless_configured() -> None:
    assert heavy.slot_count(HeavyConfig(), Machine(cores=lambda: 10)) == 1
    assert heavy.slot_count(HeavyConfig(), Machine(cores=lambda: 24)) == 4
    assert heavy.slot_count(HeavyConfig(), Machine(cores=lambda: 2)) == 1
    assert heavy.slot_count(HeavyConfig(slots=3), Machine(cores=lambda: 2)) == 3


def test_a_command_runs_and_its_exit_code_comes_back(conn: sqlite3.Connection) -> None:
    assert heavy.run(conn, ONE, Request(["true"])).exit_code == 0
    failed = heavy.run(conn, ONE, Request(["sh", "-c", "exit 3"]))
    assert (failed.exit_code, failed.outcome) == (3, "failed")
    assert outcomes(conn) == ["done", "failed"]


def test_a_held_slot_means_no_slot_within_the_wait(conn: sqlite3.Connection) -> None:
    held = heavy.try_slot(0)
    assert held is not None
    try:
        result = heavy.run(conn, ONE, Request(["true"], wait=0.05))
    finally:
        held.release()
    assert (result.exit_code, result.outcome) == (heavy.NO_SLOT, "no_slot")
    assert heavy.busy_slots(1) == []


def test_a_high_load_holds_the_slot_back(conn: sqlite3.Connection) -> None:
    busy = Machine(cores=lambda: 6, load=lambda: 12.0)
    result = heavy.run(conn, ONE, Request(["true"], wait=0.05), busy)
    assert result.outcome == "no_slot"
    calm = Machine(cores=lambda: 6, load=lambda: 3.0)
    assert heavy.run(conn, ONE, Request(["true"], wait=0.05), calm).outcome == "done"


def test_a_timeout_stops_the_whole_process_group(conn: sqlite3.Connection,
                                                 tmp_path: Path) -> None:
    pid_file = tmp_path / "child.pid"
    script = f"sleep 30 & echo $! > {pid_file}; wait"
    result = heavy.run(conn, ONE, Request(["sh", "-c", script], timeout=0.5))
    assert (result.exit_code, result.outcome) == (heavy.TIMED_OUT, "timed_out")
    child = int(pid_file.read_text())
    time.sleep(0.1)
    with pytest.raises(ProcessLookupError):
        os.kill(child, 0)
