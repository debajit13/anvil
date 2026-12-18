from __future__ import annotations

import hashlib
import os
import plistlib
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from anvil.core import io, paths, proc

BASE_LABEL = "anvil.anvild"
UNIT_STEM = "anvild"
PASSED_ENV = (paths.HOME_ENV, paths.CONFIG_ENV, "PATH", "HOME", "LANG")
COMMAND_TIMEOUT = 30.0
Platform = Literal["launchd", "systemd"]


class ServiceError(Exception):
    pass


class Runner(Protocol):
    def __call__(self, argv: Sequence[str], *, timeout: float) -> proc.Result: ...


def platform_kind(system: str = sys.platform) -> Platform:
    if system == "darwin":
        return "launchd"
    if system.startswith("linux"):
        return "systemd"
    raise ServiceError(f"no service manager for {system}: run `anvild run` yourself")


def suffix(home: Path, default_home: Path) -> str:
    if home.resolve() == default_home.resolve():
        return ""
    return "." + hashlib.sha256(str(home.resolve()).encode()).hexdigest()[:8]


@dataclass(frozen=True)
class Service:
    kind: Platform
    name: str
    path: Path
    program: tuple[str, ...]
    env: Mapping[str, str]
    log_path: Path

    def document(self) -> str:
        return launchd_plist(self) if self.kind == "launchd" else systemd_unit(self)


def describe(*, home: Path | None = None, kind: Platform | None = None,
             environ: Mapping[str, str] | None = None, user_home: Path | None = None,
             executable: str | None = None) -> Service:
    chosen = kind or platform_kind()
    anvil_home = home or paths.anvil_home()
    user = user_home or Path.home()
    tail = suffix(anvil_home, user / ".anvil")
    source = os.environ if environ is None else environ
    env = {key: source[key] for key in PASSED_ENV if source.get(key)}
    env[paths.HOME_ENV] = str(anvil_home)
    installed = paths.release_bin(paths.current_release())
    default_bin = installed if (installed / "anvild").exists() else Path(sys.executable).parent
    binary = (Path(executable).parent if executable else default_bin) / "anvild"
    log_path = anvil_home / "logs" / "anvild.out"
    if chosen == "launchd":
        name = BASE_LABEL + tail
        path = user / "Library" / "LaunchAgents" / f"{name}.plist"
    else:
        name = UNIT_STEM + tail.replace(".", "-")
        path = user / ".config" / "systemd" / "user" / f"{name}.service"
    return Service(chosen, name, path, (str(binary), "run"), env, log_path)


def launchd_plist(service: Service) -> str:
    document = {
        "Label": service.name,
        "ProgramArguments": list(service.program),
        "EnvironmentVariables": dict(service.env),
        "RunAtLoad": True,
        "KeepAlive": {"SuccessfulExit": False},
        "ThrottleInterval": 10,
        "ProcessType": "Background",
        "StandardOutPath": str(service.log_path),
        "StandardErrorPath": str(service.log_path),
    }
    return plistlib.dumps(document).decode()


def _quote(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def systemd_unit(service: Service) -> str:
    env_lines = [f"Environment={_quote(f'{k}={v}')}" for k, v in sorted(service.env.items())]
    return "\n".join([
        "[Unit]",
        "Description=Anvil supervisor (anvild)",
        "",
        "[Service]",
        f"ExecStart={' '.join(_quote(part) for part in service.program)}",
        *env_lines,
        "Restart=on-failure",
        "RestartSec=10",
        f"StandardOutput=append:{service.log_path}",
        f"StandardError=append:{service.log_path}",
        "",
        "[Install]",
        "WantedBy=default.target",
        "",
    ])


@dataclass(frozen=True)
class Manager:
    service: Service
    run: Runner = proc.run
    uid: int = os.getuid()

    @property
    def _domain(self) -> str:
        return f"gui/{self.uid}"

    @property
    def _target(self) -> str:
        return f"{self._domain}/{self.service.name}"

    def _call(self, *argv: str, check: bool = True) -> proc.Result:
        result = self.run(list(argv), timeout=COMMAND_TIMEOUT)
        if check and not result.ok:
            raise ServiceError(result.describe())
        return result

    def install(self) -> Path:
        self.service.log_path.parent.mkdir(parents=True, exist_ok=True)
        io.atomic_write(self.service.path, self.service.document())
        if self.service.kind == "systemd":
            self._call("systemctl", "--user", "daemon-reload")
            self._call("systemctl", "--user", "enable", self.service.name)
        return self.service.path

    def uninstall(self) -> None:
        self.stop()
        if self.service.kind == "systemd":
            self._call("systemctl", "--user", "disable", self.service.name, check=False)
        self.service.path.unlink(missing_ok=True)
        if self.service.kind == "systemd":
            self._call("systemctl", "--user", "daemon-reload", check=False)

    def loaded(self) -> bool:
        if self.service.kind == "launchd":
            return self._call("launchctl", "print", self._target, check=False).ok
        return self._call("systemctl", "--user", "is-active", "--quiet", self.service.name,
                          check=False).ok

    def start(self) -> None:
        if not self.service.path.exists():
            raise ServiceError("not installed: run `anvil daemon install` first")
        if self.service.kind == "systemd":
            self._call("systemctl", "--user", "start", self.service.name)
        elif self.loaded():
            self._call("launchctl", "kickstart", "-k", self._target)
        else:
            self._call("launchctl", "bootstrap", self._domain, str(self.service.path))

    def stop(self) -> None:
        if self.service.kind == "systemd":
            self._call("systemctl", "--user", "stop", self.service.name, check=False)
        elif self.loaded():
            self._call("launchctl", "bootout", self._target)
