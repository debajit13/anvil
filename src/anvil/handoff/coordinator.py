from __future__ import annotations

import os
import sqlite3
import uuid as uuidlib
from dataclasses import dataclass
from pathlib import Path
from string import Template
from typing import Protocol

from anvil.core import clock, db, io, paths
from anvil.core.config import Config
from anvil.fleet import accounts
from anvil.fleet.spawn import worker_env
from anvil.handoff import state
from anvil.runtime import hooks
from anvil.runtime.base import Session
from anvil.runtime.launch import CONFIG_DIR_ENV, coordinator_line

SESSION = "anvil-coord"
COORD_ENV = "ANVIL_COORD"
SKILL_NAME = "anvil"
DEFAULT_OWNER = "the owner"


class CoordinatorError(Exception):
    pass


class Sessions(Protocol):
    def start_named(self, name: str, line: str, trusted_dir: Path,
                    timeout: float | None = None) -> Session: ...

    def rename(self, old: str, new: str) -> bool: ...

    def kill(self, name: str) -> bool: ...

    def has_session(self, name: str) -> bool: ...


@dataclass(frozen=True)
class Generation:
    generation: int
    uuid: str
    session_name: str
    started_at: str
    retired_at: str | None


@dataclass(frozen=True)
class Assets:
    root: Path

    @property
    def script(self) -> Path:
        return self.root / "coordinator" / "start.sh"

    @property
    def prompt(self) -> Path:
        return self.root / "coordinator" / "START-PROMPT.md"

    @property
    def initial_state(self) -> Path:
        return self.root / "coordinator" / "INITIAL-STATE.md"

    @property
    def skill(self) -> Path:
        return self.root / "skill"

    def check(self) -> None:
        wanted = (self.script, self.prompt, self.initial_state, self.skill / "SKILL.md")
        missing = [p for p in wanted if not p.exists()]
        if missing:
            raise CoordinatorError(f"coordinator files missing: {', '.join(map(str, missing))}")


def _generation(row: sqlite3.Row) -> Generation:
    return Generation(int(row["generation"]), str(row["uuid"]), str(row["tmux_session"]),
                      str(row["started_at"]), row["retired_at"])


def generations(conn: sqlite3.Connection) -> list[Generation]:
    rows = conn.execute("SELECT generation, uuid, tmux_session, started_at, retired_at "
                        "FROM coordinators ORDER BY generation")
    return [_generation(row) for row in rows]


def current(conn: sqlite3.Connection) -> Generation | None:
    live = [g for g in generations(conn) if g.retired_at is None]
    return live[-1] if live else None


def find(conn: sqlite3.Connection, uuid: str) -> Generation | None:
    return next((g for g in generations(conn) if g.uuid == uuid), None)


def link_skill(assets: Assets, workdir: Path, *, user_skills: Path | None = None) -> Path:
    target = (user_skills or workdir / ".claude" / "skills") / SKILL_NAME
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.is_symlink() and target.resolve() == assets.skill.resolve():
        return target
    if target.exists() or target.is_symlink():
        raise CoordinatorError(f"{target} exists and is not a link to {assets.skill}")
    target.symlink_to(assets.skill, target_is_directory=True)
    return target


def render_prompt(assets: Assets, config: Config) -> str:
    state_file = state.state_path()
    shown = state_file if state_file.exists() else assets.initial_state
    return Template(assets.prompt.read_text()).safe_substitute(
        owner=config.coordinator.owner or DEFAULT_OWNER, state_file=str(shown),
        handoff_dir=str(paths.handoff_dir()))


def choose_account(conn: sqlite3.Connection, config: Config) -> accounts.Profile:
    settings = config.accounts
    try:
        if settings.coordinator:
            return accounts.profile_named(settings, settings.coordinator)
    except accounts.AccountError as unknown:
        raise CoordinatorError(f"[accounts] coordinator: {unknown}") from unknown
    picked = accounts.pick(accounts.standings(conn, settings), "coordinator", settings)
    if picked.profile is None:
        raise CoordinatorError(picked.why)
    return picked.profile


def assignments(config: Config, uuid: str, prompt_path: Path,
                profile: accounts.Profile | None = None) -> dict[str, str]:
    chosen = config.coordinator
    values = {**worker_env(paths.anvil_home()), COORD_ENV: uuid,
              "ANVIL_COORD_PROMPT": str(prompt_path),
              "ANVIL_COORD_MODEL": chosen.model or config.models.strong,
              "ANVIL_COORD_SETTINGS": str(paths.coordinator_settings()),
              "ANVIL_COORD_REMOTE": "1" if chosen.remote_control else "0",
              "ANVIL_CLAUDE_BIN": config.runtime.claude_bin}
    if chosen.effort:
        values["ANVIL_COORD_EFFORT"] = chosen.effort
    passed = os.environ.get(paths.CONFIG_ENV)
    if passed:
        values[paths.CONFIG_ENV] = passed
    if profile is not None and profile.config_dir:
        values[CONFIG_DIR_ENV] = profile.config_dir
    return values


def start(conn: sqlite3.Connection, sessions: Sessions, config: Config,
          assets: Assets) -> Generation:
    assets.check()
    if sessions.has_session(SESSION):
        raise CoordinatorError("a coordinator is already running (`anvil coord attach`); "
                               "use `anvil coord restart` to replace it")
    for stale in generations(conn):
        if stale.retired_at is None and not sessions.has_session(stale.session_name):
            _retire(conn, stale.uuid)
    workdir = paths.coordinator_dir()
    workdir.mkdir(parents=True, exist_ok=True)
    link_skill(assets, workdir)
    hooks.write_coordinator_settings(paths.coordinator_settings(),
                                     remote_control=config.coordinator.remote_control)
    profile = choose_account(conn, config)
    uuid = str(uuidlib.uuid4())
    prompt_path = workdir / "prompts" / f"{uuid}.md"
    io.atomic_write(prompt_path, render_prompt(assets, config))
    with db.transaction(conn):
        conn.execute("INSERT INTO coordinators (uuid, tmux_session, started_at, account) "
                     "VALUES (?, ?, ?, ?)", (uuid, SESSION, clock.stamp(), profile.name))
    line = coordinator_line(workdir, assets.script,
                            assignments(config, uuid, prompt_path, profile))
    try:
        sessions.start_named(SESSION, line, workdir, float(config.runtime.boot_timeout))
    except Exception:
        _retire(conn, uuid)
        raise
    found = find(conn, uuid)
    assert found is not None
    return found


def _retire(conn: sqlite3.Connection, uuid: str) -> None:
    with db.transaction(conn):
        conn.execute("UPDATE coordinators SET retired_at = COALESCE(retired_at, ?) "
                     "WHERE uuid = ?", (clock.stamp(), uuid))


def restart(conn: sqlite3.Connection, sessions: Sessions, config: Config, assets: Assets,
            notes: str) -> tuple[state.Written, Generation]:
    written = state.write(conn, notes)
    old = current(conn)
    parked: str | None = None
    if old is not None and sessions.has_session(old.session_name):
        parked = f"{SESSION}-{old.generation}"
        if not sessions.rename(old.session_name, parked):
            raise CoordinatorError(f"could not set aside the running coordinator "
                                   f"({old.session_name})")
        with db.transaction(conn):
            conn.execute("UPDATE coordinators SET tmux_session = ? WHERE uuid = ?",
                         (parked, old.uuid))
    try:
        new = start(conn, sessions, config, assets)
    except Exception:
        if old is not None and parked is not None:
            sessions.rename(parked, old.session_name)
            with db.transaction(conn):
                conn.execute("UPDATE coordinators SET tmux_session = ? WHERE uuid = ?",
                             (old.session_name, old.uuid))
        raise
    return written, new


def retire_older(conn: sqlite3.Connection, sessions: Sessions, uuid: str) -> list[str]:
    me = find(conn, uuid)
    if me is None:
        return []
    older = [g for g in generations(conn)
             if g.generation < me.generation and g.retired_at is None]
    for stale in older:
        retire(conn, sessions, stale.uuid)
    return [g.session_name for g in older]


def retire(conn: sqlite3.Connection, sessions: Sessions, uuid: str) -> bool:
    found = find(conn, uuid)
    if found is None or found.retired_at:
        return False
    stopped = found.session_name != SESSION and sessions.kill(found.session_name)
    _retire(conn, uuid)
    return stopped
