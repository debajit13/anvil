from __future__ import annotations

import json
import re
import sqlite3
import typing
from collections import Counter
from dataclasses import dataclass, field
from typing import Literal

from anvil.review import store
from anvil.review.store import ReviewRow

Fate = Literal["acted", "carried", "open_at_merge", "pending"]
SAME_CLAIM = 0.5
WORD = re.compile(r"[a-z0-9_]{3,}")


@dataclass(frozen=True)
class Finding:
    url: str
    round: int
    severity: str
    path: str
    claim: str


@dataclass
class Stats:
    reviews: int = 0
    prs: int = 0
    passed_first_time: int = 0
    rounds: Counter[int] = field(default_factory=Counter[int])
    verdicts: Counter[str] = field(default_factory=Counter[str])
    fates: dict[str, Counter[str]] = field(default_factory=dict[str, Counter[str]])
    tokens: int = 0
    cost: float = 0.0

    def share(self, severity: str, fate: str) -> float | None:
        counts = self.fates.get(severity)
        settled = sum(n for f, n in (counts or {}).items() if f != "pending")
        return (counts or Counter[str]())[fate] / settled if settled else None


def words(text: str) -> set[str]:
    return set(WORD.findall(text.lower()))


def same(one: Finding, other: Finding) -> bool:
    if one.path != other.path:
        return False
    left, right = words(one.claim), words(other.claim)
    if not left or not right:
        return False
    return len(left & right) / min(len(left), len(right)) >= SAME_CLAIM


def findings_of(row: ReviewRow) -> list[Finding]:
    try:
        raw = json.loads(row.findings or "[]")
    except ValueError:
        return []
    found: list[Finding] = []
    items = typing.cast(list[object], raw) if isinstance(raw, list) else []
    for item in items:
        if isinstance(item, dict):
            fields = typing.cast(dict[str, object], item)
            found.append(Finding(row.url, row.round, str(fields.get("severity", "should")),
                                 str(fields.get("path", "")), str(fields.get("claim", ""))))
    return found


def fate(finding: Finding, later: list[ReviewRow], merged: bool) -> Fate:
    following = [r for r in later if r.round > finding.round and r.verdict in ("pass", "changes")]
    if following:
        nearest = min(following, key=lambda r: r.round)
        again = any(same(finding, f) for f in findings_of(nearest))
        return "carried" if again else "acted"
    return "open_at_merge" if merged else "pending"


def merged_urls(conn: sqlite3.Connection) -> set[str]:
    return {r["url"] for r in conn.execute("SELECT url FROM merges WHERE decision = 'merged'")}


def gather(conn: sqlite3.Connection) -> Stats:
    rows = [store.get(conn, int(r["id"])) for r in conn.execute("SELECT id FROM reviews")]
    merged = merged_urls(conn)
    stats = Stats()
    by_url: dict[str, list[ReviewRow]] = {}
    for row in rows:
        by_url.setdefault(row.url, []).append(row)
    stats.prs = len(by_url)
    for url, reviews in by_url.items():
        done = [r for r in reviews if r.verdict in ("pass", "changes")]
        stats.reviews += len(done)
        if done:
            stats.rounds[max(r.round for r in done)] += 1
            first = min(done, key=lambda r: r.round)
            stats.passed_first_time += first.verdict == "pass"
        for row in reviews:
            stats.verdicts[row.verdict] += 1
            stats.tokens += row.tokens or 0
            stats.cost += row.cost or 0.0
            for finding in findings_of(row):
                counts = stats.fates.setdefault(finding.severity, Counter[str]())
                counts[fate(finding, reviews, url in merged)] += 1
    return stats
