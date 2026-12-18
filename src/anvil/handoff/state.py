from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from anvil.asks import store as asks
from anvil.core import clock, io, paths
from anvil.events import store
from anvil.fleet import jobs, seats

MAX_BYTES = 8 * 1024
STATE_NAME = "STATE.md"
REQUIRED_NOTES = ("## Next",)
HEADING = re.compile(r"^## ", re.MULTILINE)
WRITTEN = re.compile(r"^# Anvil state, written (?P<stamp>\S+)")
RECENT_WAKES = 10
NOTE_CHARS = 80
TRIMMED = "\n…(trimmed to fit 8 KB)\n"


class HandoffError(Exception):
    pass


@dataclass(frozen=True)
class Written:
    path: Path
    size: int


def state_path() -> Path:
    return paths.handoff_dir() / STATE_NAME


def _cell(value: object, limit: int = NOTE_CHARS) -> str:
    text = "-" if value in (None, "") else " ".join(str(value).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def board_section(conn: sqlite3.Connection) -> str:
    rows = [s for s in seats.all_seats(conn) if not s.is_gone or s.completed_at is None]
    lines = ["## Board", ""]
    if not rows:
        return "\n".join([*lines, "No workers.", ""])
    lines += ["| label | state | live | ticket | branch | PR | note |",
              "|---|---|---|---|---|---|---|"]
    lines += [f"| {s.label} | {s.state} | {_cell(s.live_status)} | {_cell(s.ticket)} | "
              f"{_cell(s.branch)} | {_cell(s.pr_url)} | {_cell(s.note)} |" for s in rows]
    return "\n".join([*lines, ""])


def _active_jobs(conn: sqlite3.Connection) -> list[jobs.Job]:
    rows = conn.execute("SELECT id FROM jobs WHERE status = 'active' ORDER BY created_at")
    return [jobs.get_job(conn, str(row["id"])) for row in rows]


def jobs_section(conn: sqlite3.Connection) -> str:
    lines = ["## Jobs and pull requests", ""]
    active = _active_jobs(conn)
    if not active:
        return "\n".join([*lines, "No active jobs.", ""])
    for job in active:
        legs = jobs.legs_of(conn, job.id)
        attempts = jobs.attempts_of(conn, job.id)
        latest = attempts[-1].outcome if attempts else "none"
        lines.append(f"- {job.ticket or job.label} (job {job.id}, attempt {len(attempts)}: "
                     f"{latest})")
        lines += [f"  - leg {leg.seq} {leg.repo}: branch `{leg.branch or '-'}`, "
                  f"PR {leg.pr_url or 'none'} ({leg.status})" for leg in legs]
    return "\n".join([*lines, ""])


def holds_section(conn: sqlite3.Connection) -> str:
    held = [j.ticket for j in _active_jobs(conn) if j.ticket]
    paused = [s.label for s in seats.all_seats(conn) if s.paused]
    open_asks = [f"#{a.id} {_cell(a.title)}" for a in asks.listed(conn)]
    return "\n".join(["## Holds", "",
                      f"- Tickets with an active job (spawning them again is refused): "
                      f"{', '.join(held) or 'none'}",
                      f"- Workers stopped with `anvil kill`: {', '.join(paused) or 'none'}",
                      f"- Open asks: {'; '.join(open_asks) or 'none'}", ""])


def recent_section(conn: sqlite3.Connection) -> str:
    wakes = store.listed(conn, verdicts=("wake",))[-RECENT_WAKES:]
    lines = ["## Recent wake events", ""]
    lines += [f"- {_cell(event.line(), 200)}" for event in wakes] or ["- none"]
    return "\n".join([*lines, ""])


def notes_problems(notes: str) -> list[str]:
    return [f"the notes need a `{heading}` section" for heading in REQUIRED_NOTES
            if not re.search(rf"^{re.escape(heading)}\b", notes, re.MULTILINE)]


def _fit(fixed: list[str], notes: str) -> str:
    head = "\n".join(fixed)
    room = MAX_BYTES - len(head.encode()) - len(TRIMMED.encode())
    if room <= 0:
        raise HandoffError("the board alone is over 8 KB; reap finished workers first")
    body = notes.encode()
    if len(body) <= room + len(TRIMMED.encode()):
        return head + notes
    return head + body[:room].decode(errors="ignore").rstrip() + TRIMMED


def compose(conn: sqlite3.Connection, notes: str, *, now: datetime | None = None) -> str:
    problems = notes_problems(notes)
    if problems:
        raise HandoffError("; ".join(problems))
    title = f"# Anvil state, written {clock.stamp(now)}\n"
    fixed = [title, board_section(conn), jobs_section(conn), holds_section(conn),
             recent_section(conn), "# The coordinator's notes\n"]
    return _fit(fixed, notes.strip() + "\n")


def write(conn: sqlite3.Connection, notes: str, *, now: datetime | None = None) -> Written:
    text = compose(conn, notes, now=now)
    target = state_path()
    if target.exists():
        archive = paths.handoff_dir() / "archive"
        archive.mkdir(parents=True, exist_ok=True)
        stamp = _written_at(target) or clock.stamp(now)
        target.replace(archive / f"STATE-{stamp.replace(':', '')}.md")
    io.atomic_write(target, text)
    return Written(target, len(text.encode()))


def _written_at(path: Path) -> str | None:
    with path.open() as handle:
        found = WRITTEN.match(handle.readline())
    return found["stamp"] if found else None


def check(conn: sqlite3.Connection, path: Path | None = None) -> list[str]:
    target = path or state_path()
    try:
        text = target.read_text()
    except OSError:
        return [f"{target} does not exist: run `anvil handoff write --notes F`"]
    problems: list[str] = []
    size = len(text.encode())
    if size > MAX_BYTES:
        problems.append(f"{target} is {size} bytes, over the 8 KB limit")
    for heading in ("## Board", "## Jobs and pull requests", "## Holds", *REQUIRED_NOTES):
        if heading not in text:
            problems.append(f"missing the `{heading}` section")
    missing = [s.label for s in seats.all_seats(conn, include_gone=False)
               if f"| {s.label} |" not in text]
    if missing:
        problems.append(f"live workers missing from the board section: {', '.join(missing)} "
                        "(write the handoff again)")
    if len(HEADING.findall(text)) < len(REQUIRED_NOTES) + 3:
        problems.append("too few sections")
    return problems
