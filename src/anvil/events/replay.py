from __future__ import annotations

import json
import sqlite3
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from anvil.core import clock
from anvil.events import wake
from anvil.events.wake import Rule, Verdict

RuleSet = Literal["current", "no-digest", "wake-all"]
RULE_SETS: tuple[RuleSet, ...] = ("current", "no-digest", "wake-all")
TURN = timedelta(seconds=60)
FIELDS = ("ts", "source", "kind", "key", "text")


@dataclass(frozen=True)
class Row:
    ts: str
    source: str
    kind: str
    key: str
    text: str


@dataclass(frozen=True)
class Outcome:
    rules: RuleSet
    verdicts: dict[str, int]
    printed: int
    wakeups: int
    wakeups_if_quiet: int
    digest_windows: int


def export(conn: sqlite3.Connection, since: datetime) -> Iterable[str]:
    rows = conn.execute("SELECT ts, source, kind, key, text FROM events WHERE ts >= ? AND "
                        "source != 'digest' ORDER BY id", (clock.stamp(since),))
    for row in rows:
        yield json.dumps({name: row[name] for name in FIELDS})


def load(path: Path) -> list[Row]:
    found: list[Row] = []
    for line in path.read_text().splitlines():
        if line.strip():
            item = json.loads(line)
            found.append(Row(**{name: str(item.get(name, "")) for name in FIELDS}))
    return found


def rules_for(name: RuleSet) -> tuple[Rule, ...]:
    if name == "wake-all":
        return (Rule("wake"),)
    if name == "no-digest":
        return tuple(Rule("wake", r.kind, r.source, r.text) if r.verdict == "digest" else r
                     for r in wake.RULES)
    return wake.RULES


def verdicts(rows: Sequence[Row], name: RuleSet) -> list[Verdict]:
    table = rules_for(name)
    return [wake.verdict_for(r.source, r.kind, r.text, table) for r in rows]


def wakeups(times: Sequence[datetime], turn: timedelta) -> int:
    ordered = sorted(times)
    count, index, free_at = 0, 0, None
    while index < len(ordered):
        start = ordered[index] if free_at is None else max(ordered[index], free_at)
        count += 1
        free_at = start + turn
        while index < len(ordered) and ordered[index] <= start:
            index += 1
    return count


def simulate(rows: Sequence[Row], name: RuleSet, digest_every: timedelta,
             turn: timedelta = TURN) -> Outcome:
    marks = verdicts(rows, name)
    times = [clock.parse(r.ts) for r in rows]
    wakes = [t for t, v in zip(times, marks, strict=True) if v == "wake"]
    digests = [t for t, v in zip(times, marks, strict=True) if v == "digest"]
    seconds = digest_every.total_seconds()
    windows = sorted({int(t.timestamp() // seconds) for t in digests})
    ends = [datetime.fromtimestamp((w + 1) * seconds, tz=UTC) for w in windows]
    return Outcome(name, dict(Counter(marks)), len(wakes) + len(ends),
                   wakeups([*wakes, *ends], turn), wakeups(wakes, turn), len(windows))


def cut(base: int, gated: int) -> float:
    return 0.0 if base == 0 else 1 - gated / base
