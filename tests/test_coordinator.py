from __future__ import annotations

import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from anvil.core import clock, db, paths
from anvil.core.config import AccountsConfig, Config, CoordinatorConfig
from anvil.events import wait
from anvil.fleet import accounts
from anvil.handoff import coordinator
from anvil.handoff.coordinator import SESSION, Assets, CoordinatorError
from anvil.runtime.base import BootError
from anvil.runtime.claude_tmux import TmuxClaudeRuntime
from tests.fakes.clock import FakeClock
from tests.fakes.tmux import FakePane, FakeTmux

ASSETS = Assets(paths.assets_root())
NOTES = "## In flight\n- nothing\n\n## Next\n- wait for the owner\n"
CONFIG = Config(coordinator=CoordinatorConfig(owner="Sam", model="claude-sonnet-5-5",
                                              remote_control=False))


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


@pytest.fixture
def tmux() -> FakeTmux:
    return FakeTmux()


@pytest.fixture
def runtime(conn: sqlite3.Connection, tmux: FakeTmux) -> TmuxClaudeRuntime:
    return TmuxClaudeRuntime(tmux=tmux, conn=conn, launch_dir=paths.launch_dir(),
                             clock=FakeClock(), boot_timeout=10)


def test_start_runs_the_script_with_the_prompt_and_links_the_skill(
        conn: sqlite3.Connection, runtime: TmuxClaudeRuntime, tmux: FakeTmux) -> None:
    made = coordinator.start(conn, runtime, CONFIG, ASSETS)
    command = tmux.commands[SESSION]
    assert command.startswith(f"cd {paths.coordinator_dir()} && exec ")
    assert "-u CLAUDE_CODE_CHILD_SESSION" in command
    assert f"ANVIL_COORD={made.uuid}" in command
    assert "ANVIL_COORD_MODEL=claude-sonnet-5-5" in command
    assert "ANVIL_COORD_REMOTE=0" in command
    assert "ANVIL_SEAT" not in command
    assert command.endswith(f"/bin/sh {ASSETS.script}")
    prompt = (paths.coordinator_dir() / "prompts" / f"{made.uuid}.md").read_text()
    assert prompt.startswith("You are Anvil's coordinator for Sam.")
    assert str(ASSETS.initial_state) in prompt
    link = paths.coordinator_dir() / ".claude" / "skills" / "anvil"
    assert link.is_symlink()
    assert link.resolve() == ASSETS.skill.resolve()
    assert '"remoteControlAtStartup": false' in paths.coordinator_settings().read_text()


def test_a_second_start_is_refused(conn: sqlite3.Connection,
                                   runtime: TmuxClaudeRuntime) -> None:
    coordinator.start(conn, runtime, CONFIG, ASSETS)
    with pytest.raises(CoordinatorError, match="already running"):
        coordinator.start(conn, runtime, CONFIG, ASSETS)


def test_the_prompt_points_at_the_handoff_once_one_exists(
        conn: sqlite3.Connection, runtime: TmuxClaudeRuntime) -> None:
    written, made = coordinator.restart(conn, runtime, CONFIG, ASSETS, NOTES)
    prompt = (paths.coordinator_dir() / "prompts" / f"{made.uuid}.md").read_text()
    assert str(written.path) in prompt


def test_restart_parks_the_old_session_and_the_new_wait_retires_it(
        conn: sqlite3.Connection, runtime: TmuxClaudeRuntime, tmux: FakeTmux) -> None:
    old = coordinator.start(conn, runtime, CONFIG, ASSETS)
    wait.claim(conn, "coordinator", 111, coord=old.uuid, alive=lambda _pid: True)
    _, new = coordinator.restart(conn, runtime, CONFIG, ASSETS, NOTES)
    assert set(tmux.panes) == {SESSION, f"{SESSION}-{old.generation}"}
    claimed = wait.claim(conn, "coordinator", 222, coord=new.uuid, alive=lambda _pid: True)
    assert claimed.retired == old.uuid
    assert coordinator.retire(conn, runtime, old.uuid)
    assert set(tmux.panes) == {SESSION}
    assert coordinator.current(conn) == coordinator.find(conn, new.uuid)


def test_retire_never_kills_the_live_session(conn: sqlite3.Connection,
                                             runtime: TmuxClaudeRuntime,
                                             tmux: FakeTmux) -> None:
    made = coordinator.start(conn, runtime, CONFIG, ASSETS)
    assert not coordinator.retire(conn, runtime, made.uuid)
    assert SESSION in tmux.panes


def test_a_dead_coordinator_is_retired_by_the_next_start(
        conn: sqlite3.Connection, runtime: TmuxClaudeRuntime, tmux: FakeTmux) -> None:
    first = coordinator.start(conn, runtime, CONFIG, ASSETS)
    tmux.kill_session(SESSION)
    second = coordinator.start(conn, runtime, CONFIG, ASSETS)
    found = coordinator.find(conn, first.uuid)
    assert found is not None
    assert found.retired_at is not None
    assert coordinator.current(conn) == second


def test_a_failed_boot_puts_the_old_coordinator_back(
        conn: sqlite3.Connection, runtime: TmuxClaudeRuntime, tmux: FakeTmux) -> None:
    old = coordinator.start(conn, runtime, CONFIG, ASSETS)

    def never_boots(found: FakePane) -> None:
        found.dialog = ["loading"]

    tmux.boot_screen = never_boots
    with pytest.raises(BootError, match="no prompt"):
        coordinator.restart(conn, runtime, CONFIG, ASSETS, NOTES)
    assert SESSION in tmux.panes
    assert coordinator.current(conn) == coordinator.find(conn, old.uuid)


def test_the_coordinator_starts_on_the_picked_profile(
        conn: sqlite3.Connection, runtime: TmuxClaudeRuntime, tmux: FakeTmux) -> None:
    profiles = AccountsConfig(profiles=["default", "spare"], dirs={"spare": "/p/spare"},
                              reserve=["spare"])
    accounts.record(conn, accounts.Reading("default", clock.stamp(), "ok", "seat", 10, None, 97,
                                           None))
    made = coordinator.start(conn, runtime, replace(CONFIG, accounts=profiles), ASSETS)
    command = tmux.commands[SESSION]
    assert "CLAUDE_CONFIG_DIR=/p/spare" in command
    row = conn.execute("SELECT account FROM coordinators WHERE uuid = ?", (made.uuid,)).fetchone()
    assert row["account"] == "spare"


def test_a_default_profile_coordinator_drops_an_inherited_config_dir(
        conn: sqlite3.Connection, runtime: TmuxClaudeRuntime, tmux: FakeTmux) -> None:
    coordinator.start(conn, runtime, CONFIG, ASSETS)
    assert "-u CLAUDE_CONFIG_DIR" in tmux.commands[SESSION]


def test_the_new_coordinator_retires_an_old_one_whose_wait_already_ended(
        conn: sqlite3.Connection, runtime: TmuxClaudeRuntime, tmux: FakeTmux) -> None:
    old = coordinator.start(conn, runtime, CONFIG, ASSETS)
    _, new = coordinator.restart(conn, runtime, CONFIG, ASSETS, NOTES)
    claimed = wait.claim(conn, "coordinator", 222, coord=new.uuid, alive=lambda _pid: False)
    assert claimed.retired is None
    assert coordinator.retire_older(conn, runtime, new.uuid) == [f"{SESSION}-{old.generation}"]
    assert set(tmux.panes) == {SESSION}
    found = coordinator.find(conn, old.uuid)
    assert found is not None
    assert found.retired_at is not None
    assert coordinator.retire_older(conn, runtime, new.uuid) == []
