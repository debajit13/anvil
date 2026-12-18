from __future__ import annotations

import json
import shlex
import sqlite3
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from anvil.core import io, jsonish, paths
from anvil.core.jsonish import Obj

EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Notification", "Stop",
          "SubagentStop", "SessionEnd")
TOOL_EVENTS = frozenset({"PreToolUse", "PostToolUse"})
HOOK_MODULE = "anvil.runtime.hook"
STATUSLINE_MODULE = "anvil.runtime.statusline"
PROBE_REFRESH_SECONDS = 5


@dataclass(frozen=True)
class HookEvent:
    id: int
    session_id: str
    event: str
    payload: Obj
    at: str

    @property
    def notification_type(self) -> str:
        return jsonish.text(self.payload, "notification_type")

    @property
    def tool_name(self) -> str:
        return jsonish.text(self.payload, "tool_name")

    @property
    def prompt(self) -> str:
        return jsonish.text(self.payload, "prompt")


def module_command(python: str, module: str, *args: str) -> str:
    return shlex.join([python, "-I", "-m", module, *args])


def settings_document(python: str | None = None, *,
                      skip_instructions: Sequence[str] = ()) -> dict[str, Any]:
    interpreter = python or sys.executable
    hooks: dict[str, list[dict[str, Any]]] = {}
    for event in EVENTS:
        block: dict[str, Any] = {"hooks": [{"type": "command",
                                            "command": module_command(interpreter, HOOK_MODULE,
                                                                      event)}]}
        if event in TOOL_EVENTS:
            block["matcher"] = "*"
        hooks[event] = [block]
    return {
        "hooks": hooks,
        "statusLine": {"type": "command",
                       "command": module_command(interpreter, STATUSLINE_MODULE)},
        "remoteControlAtStartup": False,
        **({"claudeMdExcludes": list(skip_instructions)} if skip_instructions else {}),
    }


def coordinator_settings_document(python: str | None = None, *,
                                  remote_control: bool = True) -> dict[str, Any]:
    interpreter = python or sys.executable
    return {"statusLine": {"type": "command",
                           "command": module_command(interpreter, STATUSLINE_MODULE)},
            "remoteControlAtStartup": remote_control}


def write_coordinator_settings(target: Path, *, remote_control: bool) -> Path:
    document = coordinator_settings_document(remote_control=remote_control)
    io.atomic_write(target, json.dumps(document, indent=2) + "\n")
    return target


def write_settings(target: Path | None = None, python: str | None = None, *,
                   skip_instructions: Sequence[str] = ()) -> Path:
    destination = target or paths.hooks_settings()
    document = settings_document(python, skip_instructions=skip_instructions)
    io.atomic_write(destination, json.dumps(document, indent=2) + "\n")
    return destination


def write_probe_settings() -> Path:
    document = settings_document()
    document["statusLine"]["refreshInterval"] = PROBE_REFRESH_SECONDS
    io.atomic_write(paths.probe_settings(), json.dumps(document, indent=2) + "\n")
    return paths.probe_settings()


def events_for(conn: sqlite3.Connection, session_id: str, *, after_id: int = 0,
               limit: int = 200) -> list[HookEvent]:
    rows = conn.execute("SELECT id, session_id, event, payload, at FROM hook_events "
                        "WHERE session_id = ? AND id > ? ORDER BY id DESC LIMIT ?",
                        (session_id, after_id, limit)).fetchall()
    return [_event(row) for row in reversed(rows)]


def _event(row: sqlite3.Row) -> HookEvent:
    payload = jsonish.loads_obj(str(row["payload"])) or {}
    return HookEvent(int(row["id"]), str(row["session_id"]), str(row["event"]), payload,
                     str(row["at"]))
