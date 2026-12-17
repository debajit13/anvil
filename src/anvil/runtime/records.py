from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from anvil.core import clock, jsonish

KNOWN_STATUSES = frozenset({"idle", "busy", "waiting", "shell"})


@dataclass(frozen=True)
class Record:
    pid: int
    session_id: str
    status: str
    status_at: datetime | None
    tmux: str


def config_dir(profile_dir: str | None) -> Path:
    return Path(profile_dir).expanduser() if profile_dir else Path.home() / ".claude"


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def read_record(path: Path) -> Record | None:
    try:
        data = jsonish.loads_obj(path.read_text())
    except OSError:
        return None
    if data is None:
        return None
    pid, session = jsonish.integer(data, "pid"), jsonish.text(data, "sessionId")
    if pid is None or not session:
        return None
    moment = jsonish.integer(data, "statusUpdatedAt") or jsonish.integer(data, "updatedAt")
    return Record(pid=pid, session_id=session, status=jsonish.text(data, "status"),
                  status_at=clock.from_epoch_ms(moment) if moment else None,
                  tmux=jsonish.text(data, "tmux"))


def find(session_id: str, directory: Path,
         alive: Callable[[int], bool] = pid_alive) -> Record | None:
    sessions = directory / "sessions"
    if not sessions.is_dir():
        return None
    matches = [record for path in sessions.glob("*.json")
               if (record := read_record(path)) is not None
               and (record.session_id == session_id or record.tmux.startswith(f"{session_id}:"))
               and alive(record.pid)]
    if not matches:
        return None
    return max(matches, key=lambda r: r.status_at.timestamp() if r.status_at else 0.0)
