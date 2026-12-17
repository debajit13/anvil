from __future__ import annotations

from typing import Protocol

from anvil.core import proc

TMUX = "tmux"
TIMEOUT = 10.0


class TmuxLike(Protocol):
    def new_session(self, name: str, command: str, width: int, height: int) -> proc.Result: ...

    def has_session(self, name: str) -> bool: ...

    def kill_session(self, name: str) -> bool: ...

    def rename_session(self, old: str, new: str) -> bool: ...

    def capture(self, name: str, *, styles: bool = True) -> str | None: ...

    def send_keys(self, name: str, *keys: str) -> bool: ...

    def send_literal(self, name: str, text: str) -> bool: ...

    def session_names(self) -> list[str]: ...

    def attach_argv(self, name: str, *, read_only: bool) -> list[str]: ...


class Tmux:
    def __init__(self, socket: str = "") -> None:
        self.socket = socket

    def _base(self) -> list[str]:
        return [TMUX, "-L", self.socket] if self.socket else [TMUX]

    def _run(self, *args: str) -> proc.Result:
        return proc.run([*self._base(), *args], timeout=TIMEOUT)

    def new_session(self, name: str, command: str, width: int, height: int) -> proc.Result:
        return self._run("new-session", "-d", "-s", name, "-x", str(width), "-y", str(height),
                         command)

    def has_session(self, name: str) -> bool:
        return self._run("has-session", "-t", f"={name}").ok

    def kill_session(self, name: str) -> bool:
        return self._run("kill-session", "-t", f"={name}").ok

    def rename_session(self, old: str, new: str) -> bool:
        return self._run("rename-session", "-t", f"={old}", new).ok

    def capture(self, name: str, *, styles: bool = True) -> str | None:
        flags = ["-e"] if styles else []
        result = self._run("capture-pane", "-p", *flags, "-t", f"={name}:")
        return result.stdout if result.ok else None

    def send_keys(self, name: str, *keys: str) -> bool:
        return self._run("send-keys", "-t", f"={name}:", *keys).ok

    def send_literal(self, name: str, text: str) -> bool:
        return self._run("send-keys", "-t", f"={name}:", "-l", "--", text).ok

    def session_names(self) -> list[str]:
        result = self._run("list-sessions", "-F", "#{session_name}")
        return result.stdout.split() if result.ok else []

    def attach_argv(self, name: str, *, read_only: bool) -> list[str]:
        return [*self._base(), "attach-session", *(["-r"] if read_only else []), "-t", f"={name}"]

    def session_of_pane(self, pane_id: str) -> str | None:
        result = self._run("display-message", "-p", "-t", pane_id, "#{session_name}")
        name = result.stdout.strip()
        return name if result.ok and name else None
