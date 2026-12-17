from __future__ import annotations

import sqlite3
import stat
from pathlib import Path

import pytest

from anvil.briefs import protocols
from anvil.core import config as configuration
from anvil.core import db, paths
from anvil.fleet import seats, spawn
from anvil.runtime.base import BootError
from anvil.runtime.claude_tmux import TmuxClaudeRuntime
from anvil.runtime.launch import LaunchSpec
from tests.fakes.clock import FakeClock
from tests.fakes.tmux import FakePane, FakeTmux

CONFIG = configuration.load(Path("/nonexistent"), environ={}).config


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    return tmp_path / "home"


@pytest.fixture
def conn(home: Path) -> sqlite3.Connection:
    connection = db.open_db()
    db.migrate(connection)
    return connection


def runtime(conn: sqlite3.Connection, tmux: FakeTmux) -> TmuxClaudeRuntime:
    return TmuxClaudeRuntime(tmux=tmux, conn=conn, launch_dir=paths.launch_dir(),
                             clock=FakeClock(), boot_timeout=10)


def trust_dialog(launch_dir: Path) -> list[str]:
    return [" Accessing workspace:", f" {launch_dir}", " Do you trust this folder?",
            " ❯ 1. No, exit", "   2. Yes, I trust this folder", " Enter to confirm"]


def test_compose_dispatch_starts_with_the_workdir_and_carries_every_block() -> None:
    text = protocols.compose_dispatch("Write hello.txt.\n", Path("/w"))
    assert text.splitlines()[0] == "Work in `/w`: run `cd /w` before anything else."
    for block in (protocols.SENTINEL_BLOCK, protocols.BOARD_BLOCK, protocols.MERGE_BLOCK):
        assert block in text
    assert text.index("Write hello.txt.") < text.index(protocols.SENTINEL_BLOCK)


def test_spawn_writes_a_read_only_brief_creates_a_seat_and_types_the_pointer(
        conn: sqlite3.Connection, tmp_path: Path) -> None:
    tmux = FakeTmux()
    made = spawn.spawn(conn, runtime(conn, tmux), CONFIG,
                       spawn.Request("w1", "Write hello.txt.", tmp_path, "claude-haiku-5-5"))
    assert made.seat.state == "dispatched"
    assert (made.seat.model, made.seat.effort) == ("claude-haiku-5-5", "")
    assert stat.S_IMODE(made.brief_path.stat().st_mode) == 0o444
    assert "Write hello.txt." in made.brief_path.read_text()
    assert tmux.panes[made.seat.uuid].submitted == [protocols.dispatch_pointer(made.brief_path)]
    command = tmux.commands[made.seat.uuid]
    assert f"ANVIL_SEAT={made.seat.uuid}" in command
    assert paths.hooks_settings().exists()


def test_a_named_mid_model_gets_its_effort() -> None:
    assert spawn.choose_model(CONFIG, None) == (CONFIG.models.mid, CONFIG.models.mid_effort)
    assert spawn.choose_model(CONFIG, CONFIG.models.strong) == (CONFIG.models.strong,
                                                                CONFIG.models.strong_effort)


def test_a_failed_boot_leaves_nothing_behind(conn: sqlite3.Connection, tmp_path: Path) -> None:
    tmux = FakeTmux()

    def never_boots(found: FakePane) -> None:
        found.dialog = ["loading"]

    tmux.boot_screen = never_boots
    with pytest.raises(spawn.SpawnError, match="no prompt within"):
        spawn.spawn(conn, runtime(conn, tmux), CONFIG,
                    spawn.Request("w1", "task", tmp_path))
    assert seats.all_seats(conn) == []
    assert list(paths.briefs_dir().iterdir()) == []
    assert tmux.session_names() == []


def test_a_clashing_label_leaves_no_brief(conn: sqlite3.Connection, tmp_path: Path) -> None:
    spawn.spawn(conn, runtime(conn, FakeTmux()), CONFIG, spawn.Request("w1", "a", tmp_path))
    with pytest.raises(seats.SeatError):
        spawn.spawn(conn, runtime(conn, FakeTmux()), CONFIG, spawn.Request("w1", "b", tmp_path))
    assert len(list(paths.briefs_dir().iterdir())) == 1


def test_a_missing_workdir_is_refused(conn: sqlite3.Connection, tmp_path: Path) -> None:
    with pytest.raises(spawn.SpawnError, match="not a directory"):
        spawn.spawn(conn, runtime(conn, FakeTmux()), CONFIG,
                    spawn.Request("w1", "task", tmp_path / "missing"))


def spec_for(launch_dir: Path) -> LaunchSpec:
    return LaunchSpec(uuid="u1", model="m", effort="", launch_dir=launch_dir,
                      settings_path=Path("/s.json"))


def test_boot_answers_the_trust_dialog_for_the_launch_dir_only(conn: sqlite3.Connection) -> None:
    tmux = FakeTmux()
    launch_dir = paths.launch_dir()
    keys: list[str] = []

    def trusting(found: FakePane, key: str) -> None:
        keys.append(key)
        if key == "Enter":
            found.dialog = None

    def shows_trust(found: FakePane) -> None:
        found.dialog = trust_dialog(launch_dir.resolve())
        found.on_key = trusting

    tmux.boot_screen = shows_trust
    runtime(conn, tmux).start(spec_for(launch_dir))
    assert keys == ["Down", "Enter"]


def test_boot_refuses_a_trust_dialog_for_another_folder(conn: sqlite3.Connection) -> None:
    tmux = FakeTmux()

    def shows_foreign_trust(found: FakePane) -> None:
        found.dialog = trust_dialog(Path("/somewhere/else"))

    tmux.boot_screen = shows_foreign_trust
    with pytest.raises(BootError, match="unexpected folder"):
        runtime(conn, tmux).start(spec_for(paths.launch_dir()))
