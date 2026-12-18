from __future__ import annotations

import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from anvil.core import paths
from anvil.core.clock import Clock, SystemClock
from anvil.core.config import RuntimeConfig
from anvil.runtime import deliver as delivery
from anvil.runtime import hooks, pane, records, status, transcript
from anvil.runtime.base import BootError, Session
from anvil.runtime.deliver import Delivery, Mode
from anvil.runtime.launch import LaunchSpec, launch_line
from anvil.runtime.status import Verdict
from anvil.runtime.tmux import Tmux, TmuxLike

BOOT_POLL = 0.5
TRUST_KEY_GAP = 0.5
RECENT_EVENTS = 60


@dataclass
class TmuxClaudeRuntime:
    tmux: TmuxLike
    conn: sqlite3.Connection
    launch_dir: Path
    config_dir_of: Callable[[str], Path] = lambda _uuid: records.config_dir(None)
    clock: Clock = field(default_factory=SystemClock)
    width: int = 250
    height: int = 50
    boot_timeout: float = 60.0
    relay_limit: int = 700
    hold_ttl: int = 3600
    _readers: dict[str, transcript.TranscriptReader] = field(default_factory=dict[
        str, transcript.TranscriptReader])

    def start(self, spec: LaunchSpec) -> Session:
        spec.launch_dir.mkdir(parents=True, exist_ok=True)
        started = self.tmux.new_session(spec.uuid, launch_line(spec), self.width, self.height)
        if not started.ok:
            raise BootError(spec.uuid, f"tmux refused the session: {started.describe()}")
        self.wait_for_box(spec.uuid, spec.launch_dir, spec.boot_timeout or self.boot_timeout)
        return Session(spec.uuid, self.attach_command(spec.uuid, read_only=False))

    def start_named(self, name: str, line: str, trusted_dir: Path,
                    timeout: float | None = None) -> Session:
        trusted_dir.mkdir(parents=True, exist_ok=True)
        started = self.tmux.new_session(name, line, self.width, self.height)
        if not started.ok:
            raise BootError(name, f"tmux refused the session: {started.describe()}")
        self.wait_for_box(name, trusted_dir, timeout or self.boot_timeout)
        return Session(name, self.attach_command(name, read_only=False))

    def wait_for_box(self, name: str, trusted_dir: Path, timeout: float) -> None:
        deadline = self.clock.monotonic() + timeout
        answered_trust = False
        tail = ""
        while self.clock.monotonic() < deadline:
            raw = self.tmux.capture(name)
            if raw is None:
                raise BootError(name, "the session exited while booting", tail)
            view = pane.parse(raw)
            tail = "\n".join(view.lines[-12:])
            if view.box_drawn:
                return
            if view.dialog == "trust":
                if answered_trust or not _names_dir(view.dialog_text, trusted_dir):
                    raise BootError(name, "a trust dialog for an unexpected folder", tail)
                self.tmux.send_keys(name, "Down")
                self.clock.sleep(TRUST_KEY_GAP)
                self.tmux.send_keys(name, "Enter")
                answered_trust = True
            elif view.dialog is not None:
                raise BootError(name, f"an unexpected {view.dialog} dialog at boot", tail)
            self.clock.sleep(BOOT_POLL)
        self.tmux.kill_session(name)
        raise BootError(name, f"no prompt within {timeout:.0f}s", tail)

    def rename(self, old: str, new: str) -> bool:
        return self.tmux.rename_session(old, new)

    def has_session(self, name: str) -> bool:
        return self.tmux.has_session(name)

    def kill(self, name: str) -> bool:
        return self.tmux.kill_session(name)

    def events(self, uuid: str) -> list[hooks.HookEvent]:
        return hooks.events_for(self.conn, uuid, limit=RECENT_EVENTS)

    def status(self, uuid: str) -> Verdict:
        raw = self.tmux.capture(uuid)
        if raw is None:
            return Verdict("gone", False, "pane")
        record = records.find(uuid, self.config_dir_of(uuid))
        return status.idle_verdict(True, self.events(uuid), record, pane.parse(raw))

    def _context(self) -> delivery.Context:
        return delivery.Context(tmux=self.tmux, verdict_of=self.status, clock=self.clock,
                                conn=self.conn, relays_dir=paths.relays_dir(),
                                locks_dir=paths.locks_dir(), relay_limit=self.relay_limit,
                                hold_ttl=self.hold_ttl)

    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery:
        return delivery.deliver(self._context(), uuid, text, sender, mode, timeout=timeout)

    def flush_held(self) -> list[Delivery]:
        return delivery.flush_held(self._context())

    def transcript_path(self, uuid: str) -> Path:
        for event in reversed(self.events(uuid)):
            given = event.payload.get("transcript_path")
            if event.event == "SessionStart" and given:
                return Path(str(given))
        return transcript.default_path(self.config_dir_of(uuid), self.launch_dir, uuid)

    def _reader(self, uuid: str) -> transcript.TranscriptReader:
        path = self.transcript_path(uuid)
        reader = self._readers.get(uuid)
        if reader is None or reader.path != path:
            reader = transcript.TranscriptReader(path)
            self._readers[uuid] = reader
        return reader

    def assistant_count(self, uuid: str) -> int:
        return self._reader(uuid).summary().assistant_count

    def last_words(self, uuid: str, chars: int = 400) -> str:
        message = status.last_stop_message(self.events(uuid))
        text = message if message else self._reader(uuid).summary().last_text
        return text[-chars:]

    def declared_done(self, uuid: str) -> bool:
        message = status.last_stop_message(self.events(uuid))
        if message is not None and transcript.has_sentinel(message):
            return True
        return self._reader(uuid).summary().declared_done

    def api_stop(self, uuid: str) -> transcript.ApiStop | None:
        return self._reader(uuid).summary().api_stop

    def transcript_moved_at(self, uuid: str) -> float | None:
        return self._reader(uuid).moved_at()

    def has_draft(self, uuid: str) -> bool:
        return self.status(uuid).has_draft

    def stop(self, uuid: str) -> None:
        self.tmux.kill_session(uuid)

    def attach_command(self, uuid: str, read_only: bool) -> list[str]:
        return self.tmux.attach_argv(uuid, read_only=read_only)

    def sessions(self) -> list[str]:
        return self.tmux.session_names()

    def pane_text(self, uuid: str) -> str:
        raw = self.tmux.capture(uuid, styles=False)
        return raw or ""

    def interrupt(self, uuid: str) -> bool:
        return self.tmux.send_keys(uuid, "Escape")


def _names_dir(dialog_text: str, launch_dir: Path) -> bool:
    wanted = {str(launch_dir), str(launch_dir.resolve())}
    return any(name in dialog_text for name in wanted)


PANE_ENV = "TMUX_PANE"


def build(config: RuntimeConfig, conn: sqlite3.Connection,
          clock: Clock | None = None) -> TmuxClaudeRuntime:
    return TmuxClaudeRuntime(tmux=Tmux(config.tmux_socket), conn=conn,
                             launch_dir=paths.launch_dir(), clock=clock or SystemClock(),
                             width=config.tmux_width, height=config.tmux_height,
                             boot_timeout=float(config.boot_timeout),
                             relay_limit=config.relay_limit, hold_ttl=config.hold_ttl)


def own_session_name(config: RuntimeConfig) -> str | None:
    pane_id = os.environ.get(PANE_ENV)
    return Tmux(config.tmux_socket).session_of_pane(pane_id) if pane_id else None
