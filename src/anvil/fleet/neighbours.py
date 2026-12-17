from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from anvil.fleet import git, seats

MAX_LINES = 15
FILES_SHOWN = 6

ChangedFiles = Callable[[Path, str], list[str]]


@dataclass(frozen=True)
class Neighbour:
    label: str
    branch: str | None
    pr_url: str | None
    files: tuple[str, ...]
    overlap: tuple[str, ...]

    def line(self) -> str:
        where = f"on `{self.branch}`" if self.branch else "with no branch yet"
        pr = f" (PR {self.pr_url})" if self.pr_url else ""
        if not self.files:
            return f"- {self.label} {where}{pr}: no changes yet"
        shown = ", ".join(f"`{f}`" for f in self.files[:FILES_SHOWN])
        hidden = len(self.files) - FILES_SHOWN
        more = f" and {hidden} more" if hidden > 0 else ""
        flag = f"; overlaps yours on {', '.join(f'`{f}`' for f in self.overlap)}" if (
            self.overlap) else ""
        return f"- {self.label} {where}{pr}: changes {shown}{more}{flag}"


def _safe_changed(path: Path, base: str) -> list[str]:
    try:
        return git.changed_files(path, base)
    except git.GitError:
        return []


def find(conn: sqlite3.Connection, repo: str, *, exclude: str | None = None,
         focus: list[str] | None = None,
         changed: ChangedFiles = _safe_changed) -> list[Neighbour]:
    wanted = set(focus or [])
    found: list[Neighbour] = []
    for seat in seats.all_seats(conn, include_gone=False):
        if seat.repo != repo or seat.uuid == exclude:
            continue
        files: list[str] = []
        if seat.worktree and Path(seat.worktree).is_dir():
            files = changed(Path(seat.worktree), seat.base or "main")
        overlap = tuple(sorted(wanted & set(files)))
        found.append(Neighbour(seat.label, seat.branch, seat.pr_url, tuple(files), overlap))
    return sorted(found, key=lambda n: (not n.overlap, n.label))


def lines(neighbours: list[Neighbour]) -> list[str]:
    shown = [n.line() for n in neighbours[:MAX_LINES]]
    if len(neighbours) > MAX_LINES:
        shown[-1] = f"- … and {len(neighbours) - MAX_LINES + 1} more (run `anvil neighbours`)"
    return shown
