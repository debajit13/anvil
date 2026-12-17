from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Literal

from anvil.core import clock, io
from anvil.core.clock import Clock
from anvil.runtime import pane
from anvil.runtime.status import Verdict
from anvil.runtime.tmux import TmuxLike

Outcome = Literal["delivered", "held", "refused", "failed"]
Mode = Literal["when_idle", "force", "hold"]

ESCAPE_GAP = 0.3
ENTER_GAP = 0.15
POLL = 0.5
CONFIRM_BACKOFF = (0.5, 1.0, 2.0, 4.0)


@dataclass(frozen=True)
class Delivery:
    outcome: Outcome
    message_id: int
    detail: str
    relay_path: Path | None = None


@dataclass(frozen=True)
class Context:
    tmux: TmuxLike
    verdict_of: Callable[[str], Verdict]
    clock: Clock
    conn: sqlite3.Connection
    relays_dir: Path
    locks_dir: Path
    relay_limit: int = 700
    hold_ttl: int = 3600


@dataclass(frozen=True)
class Composed:
    line: str
    relay_path: Path | None


def compose(text: str, sender: str | None, target: str, *, relays_dir: Path, relay_limit: int,
            now_ms: int) -> Composed:
    prefix = f"[from {sender}] " if sender else ""
    line = prefix + text
    if "\n" not in text and len(line.encode()) <= relay_limit:
        return Composed(line, None)
    relay = relays_dir / f"{target}-{now_ms}.md"
    io.atomic_write(relay, text if text.endswith("\n") else text + "\n")
    size = len(text.encode())
    return Composed(f"{prefix}Read {relay} and act on it: a message of {size} bytes, too long "
                    "to type here.", relay)


def deliver(ctx: Context, target: str, text: str, sender: str | None, mode: Mode, *,
            timeout: float = 300.0) -> Delivery:
    now = ctx.clock.now()
    composed = compose(text, sender, target, relays_dir=ctx.relays_dir,
                       relay_limit=ctx.relay_limit, now_ms=int(now.timestamp() * 1000))
    message_id = _insert(ctx, target, sender, composed, "held" if mode == "hold" else "typing")
    if mode == "hold":
        return _held(ctx, message_id, composed, "held on request")
    if mode == "force":
        return _deliver_now(ctx, message_id, target, composed)
    deadline = ctx.clock.monotonic() + timeout
    last_reason = "busy"
    while True:
        verdict = ctx.verdict_of(target)
        if verdict.status == "gone":
            return _fail(ctx, message_id, composed, "the session is gone")
        if verdict.status == "idle" and not verdict.has_draft:
            outcome = _try_type(ctx, message_id, target, composed)
            if outcome is not None:
                return outcome
            last_reason = "another message is being typed"
        else:
            last_reason = "the box holds a draft" if verdict.has_draft else verdict.status
        if ctx.clock.monotonic() >= deadline:
            return _held(ctx, message_id, composed, f"not free after {timeout:.0f}s "
                                                   f"({last_reason})")
        ctx.clock.sleep(POLL)


def _deliver_now(ctx: Context, message_id: int, target: str, composed: Composed) -> Delivery:
    verdict = ctx.verdict_of(target)
    if verdict.status == "gone":
        return _fail(ctx, message_id, composed, "the session is gone")
    if verdict.has_draft:
        return _refuse(ctx, message_id, composed, "the box holds a draft; never typed over")
    outcome = _try_type(ctx, message_id, target, composed)
    return outcome or _held(ctx, message_id, composed, "another message is being typed")


def _try_type(ctx: Context, message_id: int, target: str, composed: Composed) -> Delivery | None:
    try:
        with io.file_lock(ctx.locks_dir / f"typing-{target}.lock", blocking=False):
            return _type_and_confirm(ctx, message_id, target, composed)
    except io.LockBusyError:
        return None


def _type_and_confirm(ctx: Context, message_id: int, target: str,
                      composed: Composed) -> Delivery:
    _bump_attempts(ctx, message_id)
    _type(ctx, target, composed.line)
    retyped = False
    for delay in CONFIRM_BACKOFF:
        ctx.clock.sleep(delay)
        raw = ctx.tmux.capture(target)
        if raw is None:
            return _fail(ctx, message_id, composed, "the pane went away while typing")
        view = pane.parse(raw)
        left = view.box_text if view.box_drawn else ""
        if not left.strip():
            return _done(ctx, message_id, composed)
        if pane.same_text(left, composed.line):
            ctx.tmux.send_keys(target, "Enter")
            continue
        if not retyped and _lost_head(left, composed.line):
            retyped = True
            ctx.tmux.send_keys(target, "C-u")
            _type(ctx, target, composed.line, escape=False)
            continue
        return _fail(ctx, message_id, composed, "the box holds text that is not this message")
    return _fail(ctx, message_id, composed, "the message stayed in the box after retries")


def _type(ctx: Context, target: str, line: str, *, escape: bool = True) -> None:
    if escape:
        ctx.tmux.send_keys(target, "Escape")
        ctx.clock.sleep(ESCAPE_GAP)
    ctx.tmux.send_literal(target, line)
    ctx.clock.sleep(ENTER_GAP)
    ctx.tmux.send_keys(target, "Enter")


def _lost_head(left: str, line: str) -> bool:
    typed, wanted = "".join(left.split()), "".join(line.split())
    return bool(typed) and typed != wanted and wanted.endswith(typed) and \
        len(wanted) - len(typed) <= 8


def flush_held(ctx: Context) -> list[Delivery]:
    now = ctx.clock.now()
    results: list[Delivery] = []
    rows = ctx.conn.execute("SELECT id, target, text, relay_path, expires_at FROM messages "
                            "WHERE status = 'held' ORDER BY id").fetchall()
    blocked: set[str] = set()
    for row in rows:
        composed = Composed(row["text"], Path(row["relay_path"]) if row["relay_path"] else None)
        if row["expires_at"] and clock.parse(row["expires_at"]) <= now:
            _set(ctx, row["id"], "expired", "not delivered before it expired")
            results.append(Delivery("failed", row["id"], "expired", composed.relay_path))
            continue
        target = row["target"]
        if target in blocked:
            continue
        verdict = ctx.verdict_of(target)
        if verdict.status != "idle" or verdict.has_draft:
            blocked.add(target)
            continue
        _set(ctx, row["id"], "typing", None)
        outcome = _try_type(ctx, row["id"], target, composed)
        if outcome is None:
            _set(ctx, row["id"], "held", "another message is being typed")
            blocked.add(target)
            continue
        results.append(outcome)
        blocked.add(target)
    return results


def _insert(ctx: Context, target: str, sender: str | None, composed: Composed,
            state: str) -> int:
    now = clock.stamp(ctx.clock.now())
    cursor = ctx.conn.execute(
        "INSERT INTO messages (target, sender, text, relay_path, status, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (target, sender, composed.line, str(composed.relay_path) if composed.relay_path else None,
         state, now, now))
    return int(cursor.lastrowid or 0)


def _set(ctx: Context, message_id: int, state: str, error: str | None, *,
         expires: str | None = None, delivered: bool = False) -> None:
    now = clock.stamp(ctx.clock.now())
    ctx.conn.execute(
        "UPDATE messages SET status = ?, last_error = ?, updated_at = ?, "
        "expires_at = COALESCE(?, expires_at), "
        "delivered_at = CASE WHEN ? THEN ? ELSE delivered_at END WHERE id = ?",
        (state, error, now, expires, delivered, now, message_id))


def _bump_attempts(ctx: Context, message_id: int) -> None:
    ctx.conn.execute("UPDATE messages SET attempts = attempts + 1 WHERE id = ?", (message_id,))


def _done(ctx: Context, message_id: int, composed: Composed) -> Delivery:
    _set(ctx, message_id, "delivered", None, delivered=True)
    return Delivery("delivered", message_id, "typed and submitted", composed.relay_path)


def _held(ctx: Context, message_id: int, composed: Composed, why: str) -> Delivery:
    expires = clock.stamp(ctx.clock.now() + timedelta(seconds=ctx.hold_ttl))
    _set(ctx, message_id, "held", why, expires=expires)
    return Delivery("held", message_id, why, composed.relay_path)


def _refuse(ctx: Context, message_id: int, composed: Composed, why: str) -> Delivery:
    _set(ctx, message_id, "failed", why)
    return Delivery("refused", message_id, why, composed.relay_path)


def _fail(ctx: Context, message_id: int, composed: Composed, why: str) -> Delivery:
    _set(ctx, message_id, "failed", why)
    return Delivery("failed", message_id, why, composed.relay_path)
