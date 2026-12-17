from __future__ import annotations

import json
from dataclasses import dataclass, field

from anvil.core import proc

Reply = str | proc.Result


@dataclass
class FakeGh:
    replies: dict[tuple[str, ...], Reply] = field(default_factory=dict[tuple[str, ...], Reply])
    calls: list[list[str]] = field(default_factory=list[list[str]])
    inputs: list[str | None] = field(default_factory=list[str | None])

    def on(self, *prefix: str, reply: object) -> None:
        self.replies[prefix] = reply if isinstance(reply, str | proc.Result) else json.dumps(reply)

    def fail(self, *prefix: str, message: str = "boom") -> None:
        self.replies[prefix] = proc.Result(("gh", *prefix), 1, "", message, 0.0)

    def run(self, args: list[str], stdin: str | None = None) -> proc.Result:
        self.calls.append(args)
        self.inputs.append(stdin)
        best = max((p for p in self.replies if tuple(args[:len(p)]) == p), key=len, default=None)
        if best is None:
            return proc.Result(("gh", *args), 0, "", "", 0.0)
        reply = self.replies[best]
        if isinstance(reply, proc.Result):
            return reply
        return proc.Result(("gh", *args), 0, reply, "", 0.0)

    def writes(self) -> list[list[str]]:
        reads = {("issue", "view"), ("issue", "list"), ("pr", "list"), ("pr", "view")}
        return [c for c in self.calls if tuple(c[:2]) not in reads and not _api_read(c)]


def _api_read(call: list[str]) -> bool:
    if call[:1] != ["api"]:
        return False
    if call[1:2] == ["graphql"]:
        return not any("mutation" in part for part in call)
    method = "GET"
    for index, part in enumerate(call):
        if part in ("-X", "--method") and index + 1 < len(call):
            method = call[index + 1].upper()
    return method == "GET" and "--input" not in call and "-f" not in call
