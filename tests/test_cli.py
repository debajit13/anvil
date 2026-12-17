from __future__ import annotations

from pathlib import Path

import pytest

from anvil.cli.main import main
from anvil.core import paths


@pytest.fixture(autouse=True)
def scratch_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    monkeypatch.setenv(paths.CONFIG_ENV, str(tmp_path / "config.toml"))
    return tmp_path


def test_help_lists_the_command_groups(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as done:
        main(["--help"])
    assert done.value.code == 0
    out = capsys.readouterr().out
    assert "config" in out
    assert "db" in out


def test_no_command_prints_help_and_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert "usage: anvil" in capsys.readouterr().out


def test_config_show_prints_sources(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "not found, defaults apply" in out
    assert "max_live = 4  # default" in out


def test_config_show_reports_a_bad_file(scratch_home: Path,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    (scratch_home / "config.toml").write_text("[workers]\nmax_live = 'x'\n")
    assert main(["config", "show"]) == 1
    assert "workers.max_live" in capsys.readouterr().err


def test_db_migrate_then_status(scratch_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["db", "migrate", "--status"]) == 0
    assert "pending" in capsys.readouterr().out
    assert main(["db", "migrate"]) == 0
    assert "applied 0001 meta" in capsys.readouterr().out
    assert main(["db", "migrate"]) == 0
    assert "up to date" in capsys.readouterr().out
    assert (scratch_home / "home" / "anvil.db").exists()
