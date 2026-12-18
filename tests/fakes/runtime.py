from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from anvil.runtime.base import Session
from anvil.runtime.deliver import Delivery, Mode
from anvil.runtime.launch import LaunchSpec
from anvil.runtime.status import Status, Verdict
from anvil.runtime.transcript import ApiStop


@dataclass
class FakeWorker:
    status: Status = "busy"
    snippet: str = ""
    draft: bool = False
    count: int = 0
    words: str = ""
    done: bool = False
    stop: ApiStop | None = None
    moved_at: float | None = None
    transcript: Path = Path("/nonexistent/transcript.jsonl")
    pane: str = ""


@dataclass
class FakeRuntime:
    workers: dict[str, FakeWorker] = field(default_factory=dict[str, FakeWorker])
    typed: list[tuple[str, str, Mode]] = field(default_factory=list[tuple[str, str, Mode]])
    flushes: int = 0
    stopped: list[str] = field(default_factory=list[str])
    interrupted: list[str] = field(default_factory=list[str])

    def worker(self, uuid: str) -> FakeWorker:
        return self.workers.setdefault(uuid, FakeWorker())

    def status(self, uuid: str) -> Verdict:
        found = self.worker(uuid)
        source = "pane" if found.status == "gone" else "hook"
        return Verdict(found.status, found.draft, source, found.snippet)

    def declared_done(self, uuid: str) -> bool:
        return self.worker(uuid).done

    def assistant_count(self, uuid: str) -> int:
        return self.worker(uuid).count

    def transcript_path(self, uuid: str) -> Path:
        return self.worker(uuid).transcript

    def last_words(self, uuid: str, chars: int = 400) -> str:
        return self.worker(uuid).words[-chars:]

    def api_stop(self, uuid: str) -> ApiStop | None:
        return self.worker(uuid).stop

    def transcript_moved_at(self, uuid: str) -> float | None:
        return self.worker(uuid).moved_at

    def pane_text(self, uuid: str) -> str:
        return self.worker(uuid).pane

    def start(self, spec: LaunchSpec) -> Session:
        raise AssertionError(f"the fake runtime does not start workers ({spec.uuid})")

    def sessions(self) -> list[str]:
        return [uuid for uuid, worker in self.workers.items() if worker.status != "gone"]

    def attach_command(self, uuid: str, read_only: bool) -> list[str]:
        return ["tmux", "attach", "-t", uuid] + (["-r"] if read_only else [])

    def interrupt(self, uuid: str) -> bool:
        self.interrupted.append(uuid)
        return True

    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery:
        self.typed.append((uuid, text, mode))
        return Delivery("delivered", len(self.typed), "typed")

    def flush_held(self) -> list[Delivery]:
        self.flushes += 1
        return []

    def stop(self, uuid: str) -> None:
        self.stopped.append(uuid)
        self.worker(uuid).status = "gone"
