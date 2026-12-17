from __future__ import annotations

import plistlib
from collections.abc import Sequence
from pathlib import Path

import pytest

from anvil.core import proc
from anvil.daemon import service
from anvil.daemon.service import Manager, ServiceError

ENV = {"PATH": "/usr/bin:/bin", "HOME": "/Users/me", "SECRET_THING": "x"}


def describe(tmp_path: Path, kind: service.Platform, home: Path | None = None) -> service.Service:
    user = tmp_path / "user"
    return service.describe(home=home or user / ".anvil", kind=kind, environ=ENV,
                            user_home=user, executable="/venv/bin/python")


def test_the_launchd_plist_runs_the_venv_anvild_with_only_the_listed_variables(
        tmp_path: Path) -> None:
    described = describe(tmp_path, "launchd")
    assert described.name == "anvil.anvild"
    assert described.path == tmp_path / "user/Library/LaunchAgents/anvil.anvild.plist"
    document = plistlib.loads(described.document().encode())
    assert document["ProgramArguments"] == ["/venv/bin/anvild", "run"]
    assert document["EnvironmentVariables"] == {
        "ANVIL_HOME": str(tmp_path / "user/.anvil"), "PATH": "/usr/bin:/bin",
        "HOME": "/Users/me"}
    assert document["KeepAlive"] == {"SuccessfulExit": False}


def test_a_scratch_home_gets_its_own_service_name(tmp_path: Path) -> None:
    first = describe(tmp_path, "launchd", home=tmp_path / "a")
    second = describe(tmp_path, "launchd", home=tmp_path / "b")
    assert first.name.startswith("anvil.anvild.")
    assert first.name != second.name
    assert describe(tmp_path, "systemd", home=tmp_path / "a").name.startswith("anvild-")


def test_the_systemd_unit_restarts_on_failure(tmp_path: Path) -> None:
    unit = describe(tmp_path, "systemd").document()
    assert 'ExecStart="/venv/bin/anvild" "run"' in unit
    assert "Restart=on-failure" in unit
    assert 'Environment="PATH=/usr/bin:/bin"' in unit
    assert "SECRET_THING" not in unit


def test_unknown_platforms_are_refused() -> None:
    with pytest.raises(ServiceError, match="anvild run"):
        service.platform_kind("win32")


class Recorder:
    def __init__(self, failing: tuple[str, ...] = ()) -> None:
        self.calls: list[list[str]] = []
        self.failing = failing

    def __call__(self, argv: Sequence[str], *, timeout: float) -> proc.Result:
        self.calls.append(list(argv))
        code = 1 if any(word in argv for word in self.failing) else 0
        return proc.Result(tuple(argv), code, "", "", 0.0)


def test_launchd_start_bootstraps_when_not_loaded_and_kickstarts_when_loaded(
        tmp_path: Path) -> None:
    described = describe(tmp_path, "launchd")
    recorder = Recorder(failing=("print",))
    manager = Manager(described, run=recorder, uid=501)
    manager.install()
    assert described.path.exists()
    manager.start()
    assert recorder.calls[-1] == ["launchctl", "bootstrap", "gui/501", str(described.path)]
    loaded = Recorder()
    Manager(described, run=loaded, uid=501).start()
    assert loaded.calls[-1] == ["launchctl", "kickstart", "-k", "gui/501/anvil.anvild"]


def test_uninstall_stops_and_removes_the_file(tmp_path: Path) -> None:
    described = describe(tmp_path, "launchd")
    recorder = Recorder()
    manager = Manager(described, run=recorder, uid=501)
    manager.install()
    manager.uninstall()
    assert not described.path.exists()
    assert ["launchctl", "bootout", "gui/501/anvil.anvild"] in recorder.calls


def test_start_before_install_is_refused(tmp_path: Path) -> None:
    with pytest.raises(ServiceError, match="anvil daemon install"):
        Manager(describe(tmp_path, "launchd"), run=Recorder()).start()
