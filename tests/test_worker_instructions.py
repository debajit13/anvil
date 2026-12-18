from __future__ import annotations

import json
from pathlib import Path

import pytest

from anvil.core import paths
from anvil.core.config import AccountsConfig, Config, WorkersConfig
from anvil.fleet import accounts
from anvil.runtime import hooks

PROFILES = AccountsConfig(profiles=["default", "work"], dirs={"work": "/profiles/work"})


@pytest.fixture(autouse=True)
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANVIL_HOME", str(tmp_path / "home"))


def written(config: Config) -> dict[str, object]:
    return json.loads(accounts.write_worker_settings(config).read_text())


def test_workers_load_the_owners_instructions_by_default() -> None:
    assert "claudeMdExcludes" not in written(Config(accounts=PROFILES))


def test_workers_can_skip_the_owners_instructions_on_every_profile() -> None:
    config = Config(accounts=PROFILES, workers=WorkersConfig(owner_instructions=False))
    settings = written(config)
    assert settings["claudeMdExcludes"] == [str(Path.home() / ".claude" / "CLAUDE.md"),
                                            "/profiles/work/CLAUDE.md"]
    assert settings["hooks"] == hooks.settings_document()["hooks"]


def test_the_settings_land_where_the_launch_reads_them() -> None:
    assert accounts.write_worker_settings(Config()) == paths.hooks_settings()
