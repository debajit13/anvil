from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from anvil.runtime.deliver import Delivery, Mode
from anvil.runtime.launch import LaunchSpec
from anvil.runtime.status import Verdict


@dataclass(frozen=True)
class Session:
    uuid: str
    attach: list[str]


class BootError(Exception):
    def __init__(self, uuid: str, reason: str, pane_tail: str = "") -> None:
        super().__init__(f"{uuid}: {reason}")
        self.uuid = uuid
        self.reason = reason
        self.pane_tail = pane_tail


class Runtime(Protocol):
    def start(self, spec: LaunchSpec) -> Session: ...

    def status(self, uuid: str) -> Verdict: ...

    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery: ...

    def flush_held(self) -> list[Delivery]: ...

    def assistant_count(self, uuid: str) -> int: ...

    def last_words(self, uuid: str, chars: int = 400) -> str: ...

    def declared_done(self, uuid: str) -> bool: ...

    def stop(self, uuid: str) -> None: ...

    def attach_command(self, uuid: str, read_only: bool) -> list[str]: ...

    def pane_text(self, uuid: str) -> str: ...

    def interrupt(self, uuid: str) -> bool: ...
