from __future__ import annotations

import shutil
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from anvil.core import config as configuration
from anvil.core import db, paths
from anvil.core.clock import SystemClock
from anvil.fleet import board, seats, spawn
from anvil.github.gh import Gh
from anvil.runtime import claude_tmux
from anvil.runtime.claude_tmux import TmuxClaudeRuntime

pytestmark = pytest.mark.live

SOCKET = "anvil-live-test"
MODEL = "claude-haiku-5-5"


@pytest.fixture
def fleet(monkeypatch: pytest.MonkeyPatch,
          tmp_path: Path) -> Iterator[tuple[sqlite3.Connection, TmuxClaudeRuntime]]:
    if shutil.which("claude") is None or shutil.which("tmux") is None:
        pytest.skip("needs claude and tmux")
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    monkeypatch.setenv(paths.CONFIG_ENV, str(tmp_path / "none.toml"))
    monkeypatch.setenv("ANVIL__RUNTIME__TMUX_SOCKET", SOCKET)
    conn = db.open_db()
    db.migrate(conn)
    runtime = claude_tmux.build(configuration.load().config.runtime, conn, SystemClock())
    yield conn, runtime
    for seat in seats.all_seats(conn):
        runtime.stop(seat.uuid)
    conn.close()


def test_a_worker_boots_finishes_and_takes_a_held_message(
        fleet: tuple[sqlite3.Connection, TmuxClaudeRuntime], tmp_path: Path) -> None:
    conn, runtime = fleet
    work = tmp_path / "work"
    work.mkdir()
    task = ("# Write hello\n\nWrite hello.txt here containing the single line \"hi\". Then "
            "run `anvil set self state=done` and end with TASK_COMPLETE.\n\n## Acceptance\n"
            "- [ ] hello.txt holds `hi`\n")
    deps = spawn.Deps(conn=conn, runtime=runtime, config=configuration.load().config,
                      gh=Gh())
    made = spawn.spawn(deps, spawn.Request(label="live", task=task, cwd=work, model=MODEL))
    done = board.wait_for(conn, runtime, SystemClock(), made.seat.uuid, until=board.finished,
                          timeout=180)
    assert done is not None
    assert done.state == "done"
    assert (work / "hello.txt").read_text().strip() == "hi"
    held = runtime.deliver(made.seat.uuid, "Reply with only the word PONG.", "test", "hold")
    assert held.outcome == "held"
    assert [d.outcome for d in runtime.flush_held()] == ["delivered"]
    answered = board.wait_for(conn, runtime, SystemClock(), made.seat.uuid,
                              until=lambda s: "PONG" in runtime.last_words(s.uuid),
                              timeout=120)
    assert answered is not None
