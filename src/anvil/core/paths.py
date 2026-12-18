from __future__ import annotations

import os
from pathlib import Path

HOME_ENV = "ANVIL_HOME"
CONFIG_ENV = "ANVIL_CONFIG"


def anvil_home() -> Path:
    override = os.environ.get(HOME_ENV)
    return Path(override).expanduser() if override else Path.home() / ".anvil"


def config_file() -> Path:
    override = os.environ.get(CONFIG_ENV)
    if override:
        return Path(override).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / "anvil" / "config.toml"


def db_path() -> Path:
    return anvil_home() / "anvil.db"


def briefs_dir() -> Path:
    return anvil_home() / "briefs"


def relays_dir() -> Path:
    return anvil_home() / "relays"


def logs_dir() -> Path:
    return anvil_home() / "logs"


def handoff_dir() -> Path:
    return anvil_home() / "handoff"


def artifacts_dir() -> Path:
    return anvil_home() / "artifacts"


def worktrees_dir() -> Path:
    return anvil_home() / "worktrees"


def review_dir() -> Path:
    return anvil_home() / "review"


def hooks_dir() -> Path:
    return anvil_home() / "hooks"


def probe_settings() -> Path:
    return hooks_settings().with_name("probe-settings.json")


def hooks_settings() -> Path:
    return hooks_dir() / "settings.json"


def launch_dir() -> Path:
    return anvil_home() / "launch"


def locks_dir() -> Path:
    return anvil_home() / "locks"


def coordinator_dir() -> Path:
    return anvil_home() / "coordinator"


def coordinator_settings() -> Path:
    return hooks_dir() / "coordinator-settings.json"


def assets_root() -> Path:
    return Path(__file__).resolve().parents[3]


def app_dir() -> Path:
    return anvil_home() / "app"


def releases_dir() -> Path:
    return app_dir() / "releases"


def current_release() -> Path:
    return app_dir() / "current"


def release_bin(release: Path) -> Path:
    return release / ".venv" / "bin"


def web_dir() -> Path:
    return anvil_home() / "web"


def ui_dist() -> Path:
    return assets_root() / "ui" / "dist"
