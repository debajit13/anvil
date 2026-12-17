from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from anvil.core import clock, io, paths, proc


def test_stamp_is_utc_with_milliseconds_and_z() -> None:
    moment = datetime(2026, 12, 17, 10, 0, 1, 234567, tzinfo=UTC)
    assert clock.stamp(moment) == "2026-12-17T10:00:01.234Z"


def test_stamp_converts_other_zones_to_utc() -> None:
    moment = datetime(2026, 12, 17, 15, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert clock.stamp(moment) == "2026-12-17T10:00:00.000Z"


def test_stamp_refuses_a_naive_time() -> None:
    with pytest.raises(ValueError, match="naive"):
        clock.stamp(datetime(2026, 1, 1))


def test_parse_inverts_stamp() -> None:
    moment = datetime(2026, 12, 17, 10, 0, 1, 234000, tzinfo=UTC)
    assert clock.parse(clock.stamp(moment)) == moment


def test_parse_refuses_a_zoneless_text() -> None:
    with pytest.raises(ValueError, match="without a zone"):
        clock.parse("2026-12-17T10:00:00")


def test_from_epoch_ms_reads_status_record_times() -> None:
    assert clock.stamp(clock.from_epoch_ms(1797483080712)) == "2026-12-17T04:51:20.712Z"


def test_run_reports_success_and_output() -> None:
    result = proc.run(["sh", "-c", "printf hi; printf err >&2"], timeout=5)
    assert result.ok
    assert (result.stdout, result.stderr) == ("hi", "err")


def test_run_turns_a_missing_binary_into_an_answer() -> None:
    result = proc.run(["anvil-no-such-binary"], timeout=5)
    assert result.missing
    assert not result.ok
    assert result.describe() == "anvil-no-such-binary: not found"


def test_run_turns_a_timeout_into_an_answer() -> None:
    result = proc.run(["sleep", "5"], timeout=0.2)
    assert result.timed_out
    assert not result.ok
    assert "timed out" in result.describe()


def test_run_reports_a_failing_exit() -> None:
    result = proc.run(["sh", "-c", "echo nope >&2; exit 3"], timeout=5)
    assert result.returncode == 3
    assert result.describe() == "sh: exit 3: nope"


def test_atomic_write_replaces_whole_and_sets_mode(tmp_path: Path) -> None:
    target = tmp_path / "deep" / "brief.md"
    io.atomic_write(target, "one")
    io.atomic_write(target, "two", mode=0o444)
    assert target.read_text() == "two"
    assert target.stat().st_mode & 0o777 == 0o444
    assert [p.name for p in target.parent.iterdir()] == ["brief.md"]


def test_a_held_lock_refuses_a_non_blocking_second_holder(tmp_path: Path) -> None:
    lock = tmp_path / "seats.lock"
    outcome: list[str] = []
    with io.file_lock(lock):
        def contend() -> None:
            try:
                with io.file_lock(lock, blocking=False):
                    outcome.append("took it")
            except io.LockBusyError:
                outcome.append("busy")
        worker = threading.Thread(target=contend)
        worker.start()
        worker.join()
    assert outcome == ["busy"]
    with io.file_lock(lock, blocking=False):
        pass


def test_paths_follow_anvil_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    assert paths.db_path() == tmp_path / "home" / "anvil.db"
    assert paths.hooks_settings() == tmp_path / "home" / "hooks" / "settings.json"


def test_paths_default_to_dot_anvil(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(paths.HOME_ENV, raising=False)
    assert paths.anvil_home() == Path.home() / ".anvil"


def test_config_file_honours_override_then_xdg(monkeypatch: pytest.MonkeyPatch,
                                               tmp_path: Path) -> None:
    monkeypatch.delenv(paths.CONFIG_ENV, raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    assert paths.config_file() == tmp_path / "xdg" / "anvil" / "config.toml"
    monkeypatch.setenv(paths.CONFIG_ENV, str(tmp_path / "c.toml"))
    assert paths.config_file() == tmp_path / "c.toml"


def test_atomic_write_makes_the_folders_it_needs(tmp_path: Path) -> None:
    target = tmp_path / "briefs" / "SBX-3.md"
    io.atomic_write(target, "brief")
    assert target.read_text() == "brief"
