from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from anvil.core import jsonish
from anvil.core.jsonish import Obj

SENTINEL = "TASK_COMPLETE"
ERROR_TEXT = 300


@dataclass(frozen=True)
class ApiStop:
    kind: Literal["error", "limit"]
    record: str
    text: str


@dataclass(frozen=True)
class Usage:
    input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0

    @property
    def context(self) -> int:
        return self.input + self.cache_write + self.cache_read

    def plus(self, other: Usage) -> Usage:
        return Usage(self.input + other.input, self.cache_write + other.cache_write,
                     self.cache_read + other.cache_read, self.output + other.output)


def usage_of(usage: Obj) -> Usage:
    return Usage(jsonish.integer(usage, "input_tokens") or 0,
                 jsonish.integer(usage, "cache_creation_input_tokens") or 0,
                 jsonish.integer(usage, "cache_read_input_tokens") or 0,
                 jsonish.integer(usage, "output_tokens") or 0)


@dataclass(frozen=True)
class Summary:
    assistant_ids: tuple[str, ...] = ()
    last_text: str = ""
    last_message_text: str = ""
    human_prompts: tuple[str, ...] = ()
    output_tokens: int = 0
    api_stop: ApiStop | None = None
    by_model: tuple[tuple[str, Usage], ...] = ()
    last_usage: Usage = field(default_factory=Usage)

    @property
    def total(self) -> Usage:
        found = Usage()
        for _model, usage in self.by_model:
            found = found.plus(usage)
        return found

    @property
    def assistant_count(self) -> int:
        return len(self.assistant_ids)

    @property
    def declared_done(self) -> bool:
        return has_sentinel(self.last_message_text)


def has_sentinel(text: str) -> bool:
    return any(line.strip() == SENTINEL for line in text.splitlines())


def project_key(launch_dir: Path) -> str:
    return re.sub(r"[^A-Za-z0-9-]", "-", str(launch_dir.resolve()))


def default_path(config_dir: Path, launch_dir: Path, session_id: str) -> Path:
    return config_dir / "projects" / project_key(launch_dir) / f"{session_id}.jsonl"


@dataclass
class _Tally:
    ids: list[str] = field(default_factory=list[str])
    texts: dict[str, list[str]] = field(default_factory=dict[str, list[str]])
    prompts: list[str] = field(default_factory=list[str])
    last_text: str = ""
    output_tokens: int = 0
    api_stop: ApiStop | None = None
    by_model: dict[str, Usage] = field(default_factory=dict[str, Usage])
    last_usage: Usage = field(default_factory=Usage)

    def assistant(self, record: Obj) -> None:
        message = jsonish.obj(record, "message")
        self.api_stop = api_stop_of(record)
        message_id = (jsonish.text(message, "id") or jsonish.text(record, "uuid")
                      or str(len(self.ids)))
        if message_id not in self.texts:
            self.texts[message_id] = []
            self.ids.append(message_id)
            usage = jsonish.obj(message, "usage")
            self.output_tokens += jsonish.integer(usage, "output_tokens") or 0
            counted = usage_of(usage)
            model = jsonish.text(message, "model") or "unknown"
            self.by_model[model] = self.by_model.get(model, Usage()).plus(counted)
            if counted.context:
                self.last_usage = counted
        for block in map(jsonish.as_obj, jsonish.items(message, "content")):
            text = jsonish.text(block, "text")
            if jsonish.text(block, "type") == "text" and text:
                self.texts[message_id].append(text)
                self.last_text = text

    def user(self, record: Obj) -> None:
        content = jsonish.obj(record, "message").get("content")
        origin = jsonish.text(jsonish.obj(record, "origin"), "kind", "human")
        if isinstance(content, str) and origin == "human":
            self.prompts.append(content)

    def summary(self) -> Summary:
        last_message = "\n".join(self.texts[self.ids[-1]]) if self.ids else ""
        return Summary(tuple(self.ids), self.last_text, last_message, tuple(self.prompts),
                       self.output_tokens, self.api_stop, tuple(self.by_model.items()),
                       self.last_usage)


def api_stop_of(record: Obj) -> ApiStop | None:
    if record.get("isApiErrorMessage") is not True:
        return None
    limits = jsonish.obj(record, "quotaLimits")
    kind: Literal["error", "limit"] = (
        "limit" if jsonish.text(limits, "status") == "rejected" else "error")
    blocks = map(jsonish.as_obj, jsonish.items(jsonish.obj(record, "message"), "content"))
    said = " ".join(jsonish.text(block, "text") for block in blocks).strip()
    marker = jsonish.text(record, "uuid") or jsonish.text(record, "timestamp")
    return ApiStop(kind, marker, said[:ERROR_TEXT] or ("usage limit" if kind == "limit"
                                                        else "API error"))


def summarize(lines: list[str]) -> Summary:
    tally = _Tally()
    for line in lines:
        record = jsonish.loads_obj(line)
        if record is None or record.get("isSidechain"):
            continue
        kind = jsonish.text(record, "type")
        if kind == "assistant":
            tally.assistant(record)
        elif kind == "user":
            tally.user(record)
    return tally.summary()


@dataclass
class TranscriptReader:
    path: Path
    _stamp: tuple[float, int] | None = None
    _summary: Summary = field(default_factory=Summary)

    def summary(self) -> Summary:
        try:
            info = self.path.stat()
        except OSError:
            return self._summary
        stamp = (info.st_mtime, info.st_size)
        if stamp != self._stamp:
            self._summary = summarize(self.path.read_text(errors="replace").splitlines())
            self._stamp = stamp
        return self._summary

    def exists(self) -> bool:
        return self.path.exists()

    def moved_at(self) -> float | None:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return None
