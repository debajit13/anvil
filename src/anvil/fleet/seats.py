from __future__ import annotations

import re
import sqlite3
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any, Protocol

from anvil.core import clock, db
from anvil.runtime.status import Verdict

STATES = ("dispatched", "working", "pushed", "pr-open", "in-review", "merged", "done", "blocked",
          "error")
SYSTEM_ONLY_STATES = frozenset({"merged", "dispatched", "error"})
KEEP_ON_COMPLETION = frozenset({"pushed", "pr-open", "in-review", "merged", "blocked", "error"})
SETTABLE = frozenset({"state", "note", "branch", "pr_url", "worktree", "wait_on"})
PLACEMENT = frozenset({"job_id", "ticket", "repo", "base", "branch", "worktree", "profile",
                       "role", "brief_verdict", "brief_override", "pr_authorized"})
LABEL = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
PR_URL = re.compile(r"^https://github\.com/[^/\s]+/[^/\s]+/pull/\d+$")
GONE = "gone"


class SeatError(Exception):
    pass


@dataclass(frozen=True)
class Seat:
    uuid: str
    label: str
    state: str
    note: str | None
    workdir: str | None
    branch: str | None
    pr_url: str | None
    worktree: str | None
    wait_on: str | None
    model: str | None
    effort: str | None
    account: str | None
    config_dir: str | None
    brief_path: str | None
    brief_sha: str | None
    transcript_path: str | None
    job_id: str | None
    ticket: str | None
    repo: str | None
    base: str | None
    profile: str | None
    role: str | None
    brief_verdict: str | None
    brief_override: str | None
    pr_authorized: int
    paused: int
    live_status: str | None
    live_source: str | None
    live_at: str | None
    assistant_count: int
    notified_count: int
    completed_at: str | None
    started_at: str
    updated_at: str

    @property
    def is_gone(self) -> bool:
        return self.live_status == GONE


COLUMNS = tuple(f.name for f in fields(Seat))


class LiveSource(Protocol):
    def status(self, uuid: str) -> Verdict: ...

    def declared_done(self, uuid: str) -> bool: ...

    def assistant_count(self, uuid: str) -> int: ...

    def transcript_path(self, uuid: str) -> Path: ...


def _seat(row: sqlite3.Row) -> Seat:
    return Seat(**{name: row[name] for name in COLUMNS})


def parse_assignments(words: Sequence[str]) -> dict[str, str]:
    found: dict[str, str] = {}
    for word in words:
        key, sep, value = word.partition("=")
        if not sep or not key:
            raise ValueError(f"expected key=value, got {word!r}")
        found[key.strip()] = value
    return found


def validate_update(current: Mapping[str, Any], changes: Mapping[str, str]) -> list[str]:
    problems = [f"unknown field {key} (settable: {', '.join(sorted(SETTABLE))})"
                for key in changes if key not in SETTABLE]
    state = changes.get("state")
    if state is not None:
        if state not in STATES:
            problems.append(f"{state} is not a state ({', '.join(STATES)})")
        elif state in SYSTEM_ONLY_STATES:
            problems.append(f"state {state} comes only from Anvil itself"
                            + (" (GitHub reports merges)" if state == "merged" else ""))
        if state == "pr-open" and not (changes.get("pr_url") or current.get("pr_url")):
            problems.append("state=pr-open needs pr_url=<pull request URL>")
        if state == "blocked" and not (changes.get("note") or "").strip():
            problems.append("state=blocked needs note=\"<what you are waiting for>\"")
    url = changes.get("pr_url")
    if url is not None and not PR_URL.match(url):
        problems.append("pr_url must be https://github.com/<owner>/<repo>/pull/<n>")
    return problems


def create(conn: sqlite3.Connection, *, uuid: str, label: str, workdir: str, model: str,
           effort: str, brief_path: str, brief_sha: str, config_dir: str | None = None,
           account: str | None = None, placement: Mapping[str, Any] | None = None) -> Seat:
    extra = dict(placement or {})
    unknown = set(extra) - PLACEMENT
    if unknown:
        raise SeatError(f"cannot place a seat with {', '.join(sorted(unknown))}")
    if not LABEL.match(label):
        raise SeatError(f"label {label!r}: use 1–40 lowercase letters, digits and dashes, "
                        "starting with a letter or digit")
    now = clock.stamp()
    try:
        with db.transaction(conn):
            conn.execute(
                "INSERT INTO seats (uuid, label, state, workdir, model, effort, account, "
                "config_dir, brief_path, brief_sha, live_status, started_at, created_at, "
                "updated_at) VALUES (?, ?, 'dispatched', ?, ?, ?, ?, ?, ?, ?, 'booting', ?, ?, ?)",
                (uuid, label, workdir, model, effort, account, config_dir, brief_path, brief_sha,
                 now, now, now))
            _history(conn, uuid, "state", None, "dispatched", actor="anvil", at=now)
            for key, value in extra.items():
                conn.execute(f"UPDATE seats SET {key} = ? WHERE uuid = ?", (value, uuid))
    except sqlite3.IntegrityError as clash:
        raise SeatError(f"label {label!r} is already used by a live seat") from clash
    return get(conn, uuid)


def get(conn: sqlite3.Connection, uuid: str) -> Seat:
    row = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM seats WHERE uuid = ?",
                       (uuid,)).fetchone()
    if row is None:
        raise SeatError(f"no seat {uuid}")
    return _seat(row)


def find(conn: sqlite3.Connection, name: str) -> Seat | None:
    row = conn.execute(
        f"SELECT {', '.join(COLUMNS)} FROM seats WHERE uuid = ? OR label = ? "
        "ORDER BY (live_status IS 'gone'), started_at DESC LIMIT 1", (name, name)).fetchone()
    return _seat(row) if row else None


def require(conn: sqlite3.Connection, name: str) -> Seat:
    found = find(conn, name)
    if found is None:
        raise SeatError(f"no seat named {name!r}")
    return found


def all_seats(conn: sqlite3.Connection, *, include_gone: bool = True) -> list[Seat]:
    where = "" if include_gone else "WHERE live_status IS NOT 'gone'"
    rows = conn.execute(f"SELECT {', '.join(COLUMNS)} FROM seats {where} ORDER BY started_at")
    return [_seat(row) for row in rows]


def _settled_note(current: Seat, changes: Mapping[str, Any]) -> dict[str, Any]:
    leaving = current.state == "blocked" and changes.get("state", "blocked") != "blocked"
    return {"note": None} if leaving else {}


def update(conn: sqlite3.Connection, uuid: str, changes: Mapping[str, Any], *,
           actor: str) -> Seat:
    current = get(conn, uuid)
    now = clock.stamp()
    with db.transaction(conn):
        for key, value in {**_settled_note(current, changes), **changes}.items():
            old = getattr(current, key)
            if old == value:
                continue
            conn.execute(f"UPDATE seats SET {key} = ?, updated_at = ? WHERE uuid = ?",
                         (value, now, uuid))
            _history(conn, uuid, key, old, value, actor=actor, at=now)
    return get(conn, uuid)


def set_fields(conn: sqlite3.Connection, uuid: str, changes: Mapping[str, str], *,
               actor: str) -> Seat:
    problems = validate_update(_as_mapping(get(conn, uuid)), changes)
    if problems:
        raise SeatError("; ".join(problems))
    return update(conn, uuid, changes, actor=actor)


def _as_mapping(seat: Seat) -> dict[str, Any]:
    return {name: getattr(seat, name) for name in COLUMNS}


def refresh(conn: sqlite3.Connection, runtime: LiveSource, seat: Seat, *,
            verdict: Verdict | None = None) -> Seat:
    if seat.is_gone:
        return seat
    verdict = verdict or runtime.status(seat.uuid)
    changes: dict[str, Any] = {"live_status": verdict.status, "live_source": verdict.source}
    if verdict.status != GONE:
        changes["assistant_count"] = runtime.assistant_count(seat.uuid)
        changes["transcript_path"] = str(runtime.transcript_path(seat.uuid))
    finished = (verdict.status == "idle" and seat.completed_at is None
                and runtime.declared_done(seat.uuid))
    if finished:
        changes["completed_at"] = clock.stamp()
        if seat.state not in KEEP_ON_COMPLETION:
            changes["state"] = "done"
    now = clock.stamp()
    conn.execute("UPDATE seats SET live_at = ? WHERE uuid = ?", (now, seat.uuid))
    return update(conn, seat.uuid, changes, actor="anvil")


def forget(conn: sqlite3.Connection, uuid: str) -> None:
    with db.transaction(conn):
        conn.execute("DELETE FROM seats WHERE uuid = ?", (uuid,))


def _history(conn: sqlite3.Connection, uuid: str, field: str, old: Any, new: Any, *, actor: str,
             at: str) -> None:
    conn.execute("INSERT INTO seat_history (seat, at, field, old, new, actor) "
                 "VALUES (?, ?, ?, ?, ?, ?)",
                 (uuid, at, field, None if old is None else str(old),
                  None if new is None else str(new), actor))
