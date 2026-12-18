from __future__ import annotations

from datetime import datetime
from pathlib import Path

from anvil.core import clock, io, paths

JOURNAL_NAME = "journal.md"
KEEP_LINES = 500
LINE_CHARS = 400


def journal_path() -> Path:
    return paths.handoff_dir() / JOURNAL_NAME


def add(text: str, *, now: datetime | None = None) -> str:
    flat = " ".join(text.split())[:LINE_CHARS]
    line = f"- {clock.stamp(now)} {flat}"
    target = journal_path()
    existing = target.read_text().splitlines() if target.exists() else []
    io.atomic_write(target, "\n".join([*existing[-(KEEP_LINES - 1):], line]) + "\n")
    return line


def tail(count: int = 15) -> list[str]:
    target = journal_path()
    return target.read_text().splitlines()[-count:] if target.exists() else []
