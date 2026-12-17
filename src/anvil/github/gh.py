from __future__ import annotations

from typing import Protocol

from anvil.core import proc

GH = "gh"
GH_TIMEOUT = 60.0


class GhRunner(Protocol):
    def run(self, args: list[str]) -> proc.Result: ...


class Gh:
    def run(self, args: list[str]) -> proc.Result:
        return proc.run([GH, *args], timeout=GH_TIMEOUT)
