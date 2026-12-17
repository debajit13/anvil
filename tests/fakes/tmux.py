from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from anvil.core import proc

RULE = "─" * 60


@dataclass
class FakePane:
    history: list[str] = field(default_factory=list[str])
    box: str = ""
    box_dim: bool = False
    busy: bool = False
    dialog: list[str] | None = None
    submitted: list[str] = field(default_factory=list[str])
    swallow_enters: int = 0
    eat_head: int = 0
    on_submit: Callable[[FakePane, str], None] | None = None
    on_key: Callable[[FakePane, str], None] | None = None

    def render(self) -> str:
        if self.dialog is not None:
            return "\n".join([*self.history, RULE, *self.dialog])
        box = f"\x1b[2m{self.box}\x1b[0m" if self.box_dim else self.box
        footer = "  ⏵⏵ bypass permissions on" + (" · esc to interrupt" if self.busy else "")
        return "\n".join([*self.history, RULE, f"❯ {box}", RULE, "  owner@host", footer])


class FakeTmux:
    def __init__(self) -> None:
        self.panes: dict[str, FakePane] = {}
        self.calls: list[tuple[str, tuple[str, ...]]] = []
        self.commands: dict[str, str] = {}
        self.boot_screen: Callable[[FakePane], None] | None = None

    def new_session(self, name: str, command: str, width: int, height: int) -> proc.Result:
        self.calls.append(("new_session", (name, command, str(width), str(height))))
        self.commands[name] = command
        self.panes[name] = FakePane()
        if self.boot_screen:
            self.boot_screen(self.panes[name])
        return proc.Result(("tmux",), 0, "", "", 0.0)

    def has_session(self, name: str) -> bool:
        return name in self.panes

    def kill_session(self, name: str) -> bool:
        self.calls.append(("kill_session", (name,)))
        return self.panes.pop(name, None) is not None

    def rename_session(self, old: str, new: str) -> bool:
        self.calls.append(("rename_session", (old, new)))
        if old not in self.panes or new in self.panes:
            return False
        self.panes[new] = self.panes.pop(old)
        self.commands[new] = self.commands.pop(old, "")
        return True

    def capture(self, name: str, *, styles: bool = True) -> str | None:
        found = self.panes.get(name)
        return found.render() if found else None

    def send_keys(self, name: str, *keys: str) -> bool:
        self.calls.append(("send_keys", (name, *keys)))
        found = self.panes.get(name)
        if found is None:
            return False
        for key in keys:
            self._press(found, key)
        return True

    def send_literal(self, name: str, text: str) -> bool:
        self.calls.append(("send_literal", (name, text)))
        found = self.panes.get(name)
        if found is None:
            return False
        if found.eat_head:
            text, found.eat_head = text[found.eat_head:], 0
        if found.box_dim:
            found.box, found.box_dim = "", False
        found.box += text
        return True

    def session_names(self) -> list[str]:
        return list(self.panes)

    def attach_argv(self, name: str, *, read_only: bool) -> list[str]:
        return ["tmux", "attach-session", *(["-r"] if read_only else []), "-t", f"={name}"]

    def typed_lines(self, name: str) -> list[str]:
        return [args[1] for kind, args in self.calls if kind == "send_literal" and args[0] == name]

    def _press(self, found: FakePane, key: str) -> None:
        if found.on_key:
            found.on_key(found, key)
        if key == "C-u":
            found.box = ""
        elif key == "Enter":
            if found.swallow_enters:
                found.swallow_enters -= 1
                return
            if found.box.strip() and not found.box_dim:
                text, found.box = found.box, ""
                found.submitted.append(text)
                if found.on_submit:
                    found.on_submit(found, text)
