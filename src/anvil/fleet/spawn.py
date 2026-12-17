from __future__ import annotations

import hashlib
import os
import sqlite3
import sys
import uuid as uuidlib
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from anvil.briefs import protocols
from anvil.core import io, paths
from anvil.core.config import Config
from anvil.fleet import seats
from anvil.runtime import hooks
from anvil.runtime.base import BootError, Session
from anvil.runtime.deliver import Delivery, Mode
from anvil.runtime.launch import LaunchSpec

PASSED_THROUGH_ENV = (paths.HOME_ENV, paths.CONFIG_ENV)


class Starter(Protocol):
    def start(self, spec: LaunchSpec) -> Session: ...

    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery: ...

    def stop(self, uuid: str) -> None: ...


class SpawnError(Exception):
    pass


@dataclass(frozen=True)
class Request:
    label: str
    task: str
    workdir: Path
    model: str | None = None


@dataclass(frozen=True)
class Spawned:
    seat: seats.Seat
    brief_path: Path
    delivery: Delivery


def choose_model(config: Config, requested: str | None) -> tuple[str, str]:
    models = config.models
    efforts = {models.strong: models.strong_effort, models.mid: models.mid_effort}
    model = requested or models.mid
    return model, efforts.get(model, "")


def worker_env(home: Path) -> dict[str, str]:
    passed = {name: value for name in PASSED_THROUGH_ENV if (value := os.environ.get(name))}
    bin_dir = str(Path(sys.executable).parent)
    path = os.environ.get("PATH", "")
    return {**passed, paths.HOME_ENV: str(home), "PATH": f"{bin_dir}:{path}" if path else bin_dir}


def write_brief(uuid: str, dispatch: str) -> tuple[Path, str]:
    target = paths.briefs_dir() / f"{uuid}.md"
    io.atomic_write(target, dispatch, mode=0o444)
    return target, hashlib.sha256(dispatch.encode()).hexdigest()


def spawn(conn: sqlite3.Connection, runtime: Starter, config: Config,
          request: Request) -> Spawned:
    if not request.task.strip():
        raise SpawnError("the task is empty")
    workdir = request.workdir.expanduser().resolve()
    if not workdir.is_dir():
        raise SpawnError(f"{workdir} is not a directory")
    model, effort = choose_model(config, request.model)
    uuid = str(uuidlib.uuid4())
    brief_path, sha = write_brief(uuid, protocols.compose_dispatch(request.task, workdir))
    try:
        seats.create(conn, uuid=uuid, label=request.label, workdir=str(workdir), model=model,
                     effort=effort, brief_path=str(brief_path), brief_sha=sha)
    except seats.SeatError:
        brief_path.unlink(missing_ok=True)
        raise
    spec = LaunchSpec(uuid=uuid, model=model, effort=effort, launch_dir=paths.launch_dir(),
                      settings_path=hooks.write_settings(), claude_bin=config.runtime.claude_bin,
                      compact_window=config.runtime.compact_window,
                      env=worker_env(paths.anvil_home()))
    try:
        runtime.start(spec)
        sent = runtime.deliver(uuid, protocols.dispatch_pointer(brief_path), None, "force")
        if sent.outcome != "delivered":
            raise BootError(uuid, f"the dispatch was not delivered: {sent.detail}")
    except BootError as failure:
        runtime.stop(uuid)
        seats.forget(conn, uuid)
        brief_path.unlink(missing_ok=True)
        detail = f"\n{failure.pane_tail}" if failure.pane_tail else ""
        raise SpawnError(f"{request.label}: {failure.reason}{detail}") from failure
    return Spawned(seats.get(conn, uuid), brief_path, sent)
