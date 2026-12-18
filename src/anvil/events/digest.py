from __future__ import annotations

import json
import sqlite3
import typing
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from anvil.core import clock, db, paths, switches
from anvil.core.config import Config
from anvil.events import store
from anvil.events.store import Event
from anvil.runtime import print_call
from anvil.runtime.print_call import PrintResult, PrintSpec

SOURCE = "digest"
KIND = "digest"
MODEL_SWITCH = "digest_model"
SAID_WINDOW = timedelta(hours=2)
MAX_TEXT = 1900
CHARS_PER_TOKEN = 4
BOARD_SEATS = 30
JOURNAL_LINES = 15
GONE_STATES = ("merged", "done")
Outcome = Literal["quiet", "needs", "raw", "dry"]
Caller = Callable[[PrintSpec], PrintResult]

INSTRUCTIONS = """You are the attention gate for Anvil's coordinator, a Claude session that
runs a fleet of coding workers for its owner. Below are low-priority events that did not wake it.
Decide which of them need someone to act now. Most do not.

Answer with JSON only, one of:
{"quiet": true}
{"needs": [{"key": "e<id>", "for": "owner" or "coordinator", "action": "<one short line>"}],
 "record": ["<one short line worth keeping>"]}

Rules:
- "key" is the id of the event that needs action, exactly as shown (e.g. "e42").
- Say "owner" only when a human decision or login is required; otherwise "coordinator".
- An answered question that a worker already received needs nothing.
- Put nothing in "needs" just to report progress; that belongs in "record", or nowhere.
"""


@dataclass(frozen=True)
class Need:
    event: Event
    who: str
    action: str


@dataclass
class Decision:
    quiet: bool
    needs: list[Need] = field(default_factory=list[Need])
    record: list[str] = field(default_factory=list[str])


class DigestError(Exception):
    pass


@dataclass(frozen=True)
class Deps:
    conn: sqlite3.Connection
    config: Config
    call: Caller = print_call.call
    journal: Callable[[], str] = lambda: ""


@dataclass(frozen=True)
class Run:
    outcome: Outcome
    rows: int
    needs: int = 0
    dropped: int = 0
    error: str = ""
    text: str = ""
    prompt_tokens: int = 0


def tokens_in(text: str) -> int:
    return len(text) // CHARS_PER_TOKEN + 1


def pending(conn: sqlite3.Connection, limit: int) -> list[Event]:
    rows = conn.execute(f"SELECT {', '.join(store.COLUMNS)} FROM events WHERE verdict = "
                        "'digest' AND batch IS NULL AND acked_at IS NULL ORDER BY id LIMIT ?",
                        (limit,))
    return [Event(**{n: r[n] for n in store.COLUMNS}) for r in rows]


def board_lines(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute("SELECT label, state, note, pr_url FROM seats WHERE "
                        "COALESCE(live_status, '') != 'gone' ORDER BY started_at DESC LIMIT ?",
                        (BOARD_SEATS,))
    return [f"- {r['label']}: {r['state']}" + (f" ({r['note']})" if r["note"] else "")
            + (f" {r['pr_url']}" if r["pr_url"] else "") for r in rows]


def event_line(event: Event) -> str:
    return f"e{event.id} [{event.kind}] {event.key}: {event.text}"


def build_prompt(rows: Sequence[Event], board: Sequence[str], journal: str,
                 cap: int) -> tuple[str, list[Event]]:
    tail = "\n".join(journal.strip().splitlines()[-JOURNAL_LINES:])
    head = (f"{INSTRUCTIONS}\n## The board\n" + ("\n".join(board) or "(no live workers)")
            + f"\n\n## The coordinator's journal (last lines)\n{tail or '(empty)'}\n\n## Events\n")
    used: list[Event] = []
    lines: list[str] = []
    budget = cap - tokens_in(head)
    for event in rows:
        line = event_line(event)
        if tokens_in(line) > budget and used:
            break
        budget -= tokens_in(line)
        used.append(event)
        lines.append(line)
    return head + "\n".join(lines) + "\n", used


def _json_object(text: str) -> dict[str, Any]:
    body = text.strip()
    if body.startswith("```"):
        body = body.strip("`").removeprefix("json").strip()
    start, end = body.find("{"), body.rfind("}")
    if start < 0 or end < start:
        raise DigestError("the gate's answer has no JSON object")
    try:
        found = json.loads(body[start:end + 1])
    except ValueError as bad:
        raise DigestError(f"the gate's answer is not JSON: {bad}") from bad
    if not isinstance(found, dict):
        raise DigestError("the gate's answer is not a JSON object")
    return found  # type: ignore[return-value]


def _strings(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(v) for v in typing.cast(list[object], value) if str(v).strip()]


def parse(text: str, rows: Sequence[Event]) -> Decision:
    found = _json_object(text)
    if found.get("quiet") is True and not found.get("needs"):
        return Decision(True, record=_strings(found.get("record")))
    by_key = {f"e{r.id}": r for r in rows}
    needs: list[Need] = []
    raw_needs = found.get("needs")
    if not isinstance(raw_needs, list):
        raise DigestError("the gate's answer has neither quiet nor a needs list")
    for item in raw_needs:  # type: ignore[union-attr]
        if not isinstance(item, dict):
            raise DigestError("a need is not an object")
        key = str(item.get("key", ""))  # type: ignore[union-attr]
        if key not in by_key:
            raise DigestError(f"the gate named an unknown event {key!r}")
        who = "owner" if item.get("for") == "owner" else "coordinator"  # type: ignore[union-attr]
        action = str(item.get("action", "")).strip()  # type: ignore[union-attr]
        needs.append(Need(by_key[key], who, action or by_key[key].text))
    record = _strings(found.get("record"))
    return Decision(not needs and not record, needs, record)


def subject(event: Event) -> str:
    return f"{event.source}:{event.kind}:{event.key}"


def _said_lately(conn: sqlite3.Connection, event: Event, now: datetime) -> bool:
    row = conn.execute("SELECT 1 FROM digest_said WHERE subject = ? AND at >= ? LIMIT 1",
                       (subject(event), clock.stamp(now - SAID_WINDOW))).fetchone()
    return row is not None


def _stale(conn: sqlite3.Connection, event: Event) -> bool:
    seat = conn.execute("SELECT state, live_status FROM seats WHERE label = ? OR uuid = ? "
                        "ORDER BY started_at DESC LIMIT 1", (event.key, event.key)).fetchone()
    if seat is not None and (seat["state"] in GONE_STATES or seat["live_status"] == "gone"):
        return True
    pull = conn.execute("SELECT state FROM pulls WHERE url = ?", (event.key,)).fetchone()
    return pull is not None and pull["state"] in ("MERGED", "CLOSED")


def guard(conn: sqlite3.Connection, needs: Sequence[Need], now: datetime) -> tuple[list[Need],
                                                                                    int]:
    kept = [n for n in needs if not _said_lately(conn, n.event, now) and not _stale(conn, n.event)]
    return kept, len(needs) - len(kept)


def render(needs: Sequence[Need], record: Sequence[str]) -> str:
    parts: list[str] = []
    yours = [n.action for n in needs if n.who == "owner"]
    mine = [n.action for n in needs if n.who != "owner"]
    if yours:
        parts.append("NEEDS YOU — " + "; ".join(yours))
    if mine:
        parts.append("FOR THE COORDINATOR — " + "; ".join(mine))
    if record:
        parts.append("for the record — " + "; ".join(record))
    text = "digest: " + " · ".join(parts)
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT - 1] + "…"


def model_for(conn: sqlite3.Connection, config: Config) -> str:
    chosen = switches.get(conn, MODEL_SWITCH, "")
    return chosen or config.digest.model or config.models.small


def calls_in_window(conn: sqlite3.Connection, config: Config, now: datetime) -> int:
    since = clock.stamp(now - timedelta(minutes=config.digest.budget_window_minutes))
    row = conn.execute("SELECT COUNT(*) AS n FROM digest_runs WHERE called = 1 AND at >= ?",
                       (since,)).fetchone()
    return int(row["n"])


def _consume(conn: sqlite3.Connection, rows: Sequence[Event], run_id: int, now: datetime) -> None:
    with db.transaction(conn):
        conn.executemany("UPDATE events SET batch = ?, acked_at = ? WHERE id = ?",
                         [(f"digest-{run_id}", clock.stamp(now), r.id) for r in rows])


def _raw(conn: sqlite3.Connection, rows: Sequence[Event]) -> None:
    with db.transaction(conn):
        conn.executemany("UPDATE events SET verdict = 'wake' WHERE id = ?",
                         [(r.id,) for r in rows])


def _record_run(conn: sqlite3.Connection, attempt: Attempt, run: Run, *, called: bool,
                result: PrintResult | None, event_id: int | None) -> int:
    with db.transaction(conn):
        cursor = conn.execute(
            "INSERT INTO digest_runs (at, rows, prompt_tokens, called, outcome, needs, dropped, "
            "model, tokens, cost, error, event_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (clock.stamp(attempt.now), run.rows, run.prompt_tokens, int(called), run.outcome,
             run.needs, run.dropped, attempt.model, result.tokens if result else 0,
             result.cost if result else 0.0, run.error, event_id))
        return int(cursor.lastrowid or 0)


def _ask(deps: Deps, prompt: str, model: str) -> PrintResult:
    config = deps.config
    spec = PrintSpec(claude_bin=config.runtime.claude_bin, model=model, prompt=prompt,
                     cwd=paths.launch_dir(), timeout=float(config.digest.timeout))
    return deps.call(spec)


@dataclass(frozen=True)
class Attempt:
    rows: list[Event]
    now: datetime
    size: int
    model: str


def _blocked(deps: Deps, now: datetime) -> str | None:
    if not switches.is_on(deps.conn, switches.DIGEST):
        return "the digest gate is off"
    if calls_in_window(deps.conn, deps.config, now) >= deps.config.digest.budget_calls:
        return "the digest budget is spent"
    return None


def tick(deps: Deps, now: datetime | None = None, *, dry: bool = False) -> Run | None:
    conn, config, moment = deps.conn, deps.config, now or clock.utc_now()
    rows = pending(conn, config.digest.max_rows)
    if not rows:
        return None
    prompt, used = build_prompt(rows, board_lines(conn), deps.journal(),
                                config.digest.max_prompt_tokens)
    attempt = Attempt(used, moment, tokens_in(prompt), model_for(conn, config))
    if dry:
        return Run("dry", len(used), text=prompt, prompt_tokens=attempt.size)
    blocked = _blocked(deps, moment)
    if blocked:
        return _fall_back(deps, attempt, blocked, None)
    result = _ask(deps, prompt, attempt.model)
    if not result.ok:
        return _fall_back(deps, attempt, result.error or "claude -p failed", result)
    try:
        decision = parse(result.text, used)
    except DigestError as bad:
        return _fall_back(deps, attempt, str(bad), result)
    return _decided(deps, attempt, decision, result)


def _fall_back(deps: Deps, attempt: Attempt, why: str, result: PrintResult | None) -> Run:
    _raw(deps.conn, attempt.rows)
    run = Run("raw", len(attempt.rows), error=why, prompt_tokens=attempt.size)
    _record_run(deps.conn, attempt, run, called=result is not None, result=result,
                event_id=None)
    return run


def _decided(deps: Deps, attempt: Attempt, decision: Decision, result: PrintResult) -> Run:
    conn, now, rows = deps.conn, attempt.now, attempt.rows
    kept, dropped = guard(conn, decision.needs, now)
    text = render(kept, decision.record) if kept or decision.record else ""
    run = Run("needs" if kept else "quiet", len(rows), needs=len(kept), dropped=dropped,
              text=text, prompt_tokens=attempt.size)
    event_id: int | None = None
    if kept:
        added = store.add(conn, SOURCE, KIND, clock.stamp(now), text, now=now, verdict="wake")
        event_id = added.event.id
        with db.transaction(conn):
            conn.executemany("INSERT INTO digest_said (subject, at) VALUES (?, ?)",
                             [(subject(n.event), clock.stamp(now)) for n in kept])
    run_id = _record_run(conn, attempt, run, called=True, result=result, event_id=event_id)
    _consume(conn, rows, run_id, now)
    return run


def journal_reader(path: Path) -> Callable[[], str]:
    def read() -> str:
        try:
            return path.read_text()
        except OSError:
            return ""
    return read
