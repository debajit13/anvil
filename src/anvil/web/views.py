from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from anvil.asks import store as asks_store
from anvil.asks.store import Ask
from anvil.core import clock, switches
from anvil.core.config import AccountsConfig, Config
from anvil.daemon.supervisor import Heartbeat, heartbeats
from anvil.events import store as events
from anvil.fleet import accounts, cost, heavy
from anvil.fleet import seats as seats_store
from anvil.fleet.seats import Seat
from anvil.github.facts import PullFacts
from anvil.merge import command as merging
from anvil.prs import store as pulls_store
from anvil.review import store as reviews
from anvil.review.store import ReviewRow

STALE_FACTOR = 3.0
MIN_STALE = timedelta(seconds=90)
EVENTS_SHOWN = 40
LOOP_INTERVALS = {"sessions": 5, "questions": 5, "board": 30, "seatcheck": 60, "waits": 60,
                  "comments": 120, "prs": 60, "reviews": 15, "steward": 300, "accounts": 300,
                  "digest": 600, "context": 60}
NEEDS_YOU = frozenset({"blocked"})


def chip(seat: Seat, asking: frozenset[str]) -> str:
    if seat.state == "merged":
        return "merged"
    if seat.paused:
        return "parked"
    if seat.state == "error" or (seat.live_status == "gone" and seat.state not in ("done",)):
        return "failed"
    if seat.state in NEEDS_YOU or seat.live_status == "waiting" or seat.uuid in asking:
        return "needs_you"
    if seat.state in ("done", "pushed", "pr-open", "in-review") \
            or seat.live_status in ("idle", "shell"):
        return "idle"
    return "working"


def seat_card(seat: Seat, asking: frozenset[str]) -> dict[str, Any]:
    return {"uuid": seat.uuid, "label": seat.label, "ticket": seat.ticket, "repo": seat.repo,
            "branch": seat.branch, "state": seat.state, "chip": chip(seat, asking),
            "live": seat.live_status, "paused": bool(seat.paused), "pr_url": seat.pr_url,
            "model": seat.model,
            "effort": seat.effort, "account": seat.account, "note": seat.note,
            "messages": seat.assistant_count, "started_at": seat.started_at,
            "completed_at": seat.completed_at}


def ask_card(ask: Ask, labels: dict[str, str]) -> dict[str, Any]:
    return {"id": ask.id, "title": ask.title, "why": ask.why, "body": ask.body,
            "details": ask.details, "options": list(ask.options),
            "recommended": ask.recommended, "links": list(ask.links),
            "importance": ask.importance, "urgency": ask.urgency, "status": ask.status,
            "seat": ask.seat, "seat_label": labels.get(ask.seat or ""),
            "ticket": ask.ticket, "source": ask.source, "created_at": ask.created_at,
            "answer": ask.answer}


@dataclass(frozen=True)
class PullView:
    facts: PullFacts
    review: ReviewRow | None
    unmet: tuple[str, ...]
    held: str | None


def checks_summary(facts: PullFacts) -> dict[str, int]:
    counted = [c for c in facts.checks if c.name != "anvil/claude-review"]
    return {"passed": sum(1 for c in counted if c.green),
            "failed": sum(1 for c in counted if not c.green and not c.pending),
            "pending": sum(1 for c in counted if c.pending)}


WORKER_SIGNS = ("unresolved", "check ", "required check", "merge state", "no ## Spec",
                "changes requested", "UI changed")
OWNER_SIGNS = ("held", "repo class is never", "no approval")
REVIEW_BUSY = frozenset({"queued", "running", "waiting"})


def _owner_turn(view: PullView) -> bool:
    capped = view.review is not None and view.review.error == "round cap"
    return bool(view.held) or capped or any(u.startswith(OWNER_SIGNS) for u in view.unmet)


def _worker_turn(view: PullView) -> bool:
    return any(u.startswith(WORKER_SIGNS) or "claude review is failure" in u
               for u in view.unmet)


def whose_turn(view: PullView) -> str:
    review_busy = view.review is not None and view.review.verdict in REVIEW_BUSY
    turns = (("done", view.facts.state != "OPEN"),
             ("you", _owner_turn(view)),
             ("ci", checks_summary(view.facts)["pending"] > 0),
             ("worker", _worker_turn(view)),
             ("anvil", review_busy))
    return next((name for name, due in turns if due), "anvil")


def pull_row(view: PullView) -> dict[str, Any]:
    facts = view.facts
    review = view.review
    return {"url": facts.url, "repo": facts.repo, "number": facts.number,
            "title": facts.title, "state": facts.state, "draft": facts.draft,
            "head": facts.head_sha[:7], "author": facts.author, "base": facts.base_ref,
            "checks": checks_summary(facts),
            "review": None if review is None else {
                "round": review.round, "verdict": review.verdict,
                "error": review.error},
            "unmet": list(view.unmet), "held": view.held, "turn": whose_turn(view),
            "threads": len(facts.open_threads()),
            "issues": [i.number for i in facts.issues]}


def heartbeat_row(beat: Heartbeat, now: datetime) -> dict[str, Any]:
    interval = LOOP_INTERVALS.get(beat.loop, 60)
    age = (now - clock.parse(beat.at)).total_seconds()
    stale = age > max(interval * STALE_FACTOR, MIN_STALE.total_seconds())
    return {"loop": beat.loop, "at": beat.at, "ok": beat.ok, "error": beat.error,
            "failures": beat.failures, "ticks": beat.ticks, "age": round(age),
            "stale": stale}


def account_verdict(standing: accounts.Standing, config: AccountsConfig) -> str:
    reading = standing.reading
    if reading is None:
        return "unread"
    if reading.state != "ok":
        return reading.state.replace("_", " ")
    weekly, five = reading.seven_day_pct or 0.0, reading.five_hour_pct or 0.0
    if weekly >= config.weekly_line or five >= config.five_hour_line:
        return "resting"
    return "lean" if weekly > config.weekly_prefer else "ok"


def _share(value: float | None) -> float | None:
    return None if value is None else round(value / 100, 4)


def account_card(standing: accounts.Standing, config: AccountsConfig) -> dict[str, Any]:
    reading = standing.reading
    return {"name": standing.profile.name,
            "five_hour": _share(reading.five_hour_pct if reading else None),
            "seven_day": _share(reading.seven_day_pct if reading else None),
            "resets_at": reading.seven_day_resets if reading else None,
            "read_at": reading.at if reading else None,
            "verdict": account_verdict(standing, config), "seats": standing.live}


def pool_card(pool: accounts.Pool | None) -> dict[str, Any] | None:
    if pool is None:
        return None
    return {"verdict": pool.verdict, "detail": pool.detail, "cap": pool.cap}


def performance_card(conn: sqlite3.Connection, config: Config) -> dict[str, Any]:
    found = heavy.performance(conn, config.heavy)
    return {"cores": found.cores, "slots": found.slots, "busy": len(found.busy),
            "load": round(found.load, 2),
            "load_line": round(found.cores * config.heavy.load_factor, 1),
            "recent": [{"command": r["command"], "outcome": r["outcome"],
                        "waited": round(r["waited_s"] or 0), "ran": round(r["ran_s"] or 0),
                        "at": r["queued_at"]} for r in found.recent]}


def budget_card(conn: sqlite3.Connection, config: Config, now: datetime) -> dict[str, Any]:
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    spend = cost.spend_since(conn, midnight)
    found = cost.coordinator_context(conn)
    return {"total": round(spend.total, 4), "workers": round(spend.workers, 4),
            "coordinator": round(spend.coordinator, 4), "reviews": round(spend.reviews, 4),
            "digest": round(spend.digest, 4), "merged_prs": spend.merged_prs,
            "per_merged_pr": round(spend.per_merged_pr, 4) if spend.per_merged_pr else None,
            "seats": [{"label": c.label, "cost": round(c.cost, 4), "context": c.context}
                      for c in cost.live_seats(conn)],
            "coordinator_context": found[1] if found else None,
            "restart_tokens": config.coordinator.restart_tokens}


def compose(*, seats: list[Seat], asks: list[Ask], pulls: list[PullView],
            merged_today: list[dict[str, Any]], beats: list[Heartbeat],
            recent: list[dict[str, Any]], merge_on: bool, version: int,
            now: datetime, last_answer: str | None, started_at: str | None,
            standings: list[accounts.Standing] | None = None, pool: accounts.Pool | None = None,
            accounts_config: AccountsConfig | None = None,
            budget: dict[str, Any] | None = None,
            performance: dict[str, Any] | None = None) -> dict[str, Any]:
    settings = accounts_config or AccountsConfig()
    asking = frozenset(a.seat for a in asks if a.seat)
    labels = {s.uuid: s.label for s in seats}
    cards = [seat_card(s, asking) for s in seats]
    open_pulls = [pull_row(p) for p in pulls if p.facts.state == "OPEN"]
    health = [heartbeat_row(b, now) for b in beats]
    return {
        "version": version, "now": clock.stamp(now),
        "seats": cards,
        "asks": [ask_card(a, labels) for a in asks],
        "pulls": open_pulls, "merged_today": merged_today,
        "heartbeats": health, "events_recent": recent,
        "accounts": [account_card(s, settings) for s in standings or []],
        "pool": pool_card(pool), "budget": budget, "performance": performance,
        "merge_on": merge_on, "last_answer_at": last_answer, "anvild_started_at": started_at,
        "badges": {"asks": len(asks),
                   "workers_failed": any(c["chip"] == "failed" for c in cards),
                   "prs_yours": any(p["turn"] == "you" for p in open_pulls),
                   "health_stale": any(h["stale"] or not h["ok"] for h in health)},
    }


def version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT version FROM board_meta WHERE id = 1").fetchone()
    return int(row["version"]) if row is not None else 0


def _pull_views(conn: sqlite3.Connection, config: Config) -> list[PullView]:
    deps = merging.Deps(conn, gh=_NoGh(), config=config)
    views: list[PullView] = []
    for pull in pulls_store.all_pulls(conn):
        if pull.facts is None:
            continue
        facts = pull.facts
        unmet = merging.check(deps, facts).unmet if facts.state == "OPEN" else ()
        views.append(PullView(facts, reviews.for_head(conn, facts.url, facts.head_sha), unmet,
                              pull.hold_reason))
    return views


class _NoGh:
    def run(self, args: list[str], stdin: str | None = None) -> Any:
        raise RuntimeError("the board never calls GitHub")


def _merged_today(conn: sqlite3.Connection, now: datetime) -> list[dict[str, Any]]:
    since = clock.stamp(now - timedelta(hours=24))
    rows = conn.execute("SELECT m.url, m.head_sha, m.at, m.by, p.facts FROM merges m "
                        "LEFT JOIN pulls p ON p.url = m.url WHERE m.decision = 'merged' "
                        "AND m.at >= ? ORDER BY m.at DESC", (since,))
    found: list[dict[str, Any]] = []
    for row in rows:
        facts: dict[str, Any] = json.loads(row["facts"]) if row["facts"] else {}
        found.append({"url": row["url"], "head": (row["head_sha"] or "")[:7], "at": row["at"],
                      "by": row["by"], "title": facts.get("title", ""),
                      "repo": facts.get("repo", ""), "number": facts.get("number")})
    return found


def _recent(conn: sqlite3.Connection, now: datetime) -> list[dict[str, Any]]:
    rows = events.listed(conn, since=now - timedelta(hours=6))
    return [{"id": e.id, "ts": e.ts, "kind": e.kind, "key": e.key, "text": e.text,
             "verdict": e.verdict} for e in rows[-EVENTS_SHOWN:]][::-1]


def _started(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT MAX(ts) AS ts FROM events WHERE kind = 'daemon.started'"
                       ).fetchone()
    return row["ts"] if row is not None else None


def board(conn: sqlite3.Connection, config: Config, now: datetime | None = None) -> dict[str, Any]:
    moment = now or clock.utc_now()
    return compose(
        seats=seats_store.all_seats(conn), asks=asks_store.listed(conn),
        pulls=_pull_views(conn, config), merged_today=_merged_today(conn, moment),
        beats=heartbeats(conn), recent=_recent(conn, moment),
        merge_on=config.merge.enabled and switches.is_on(conn, switches.MERGE),
        version=version(conn), now=moment, last_answer=asks_store.last_answered_at(conn),
        started_at=_started(conn),
        standings=accounts.standings(conn, config.accounts, moment),
        pool=accounts.last_pool(conn), accounts_config=config.accounts,
        budget=budget_card(conn, config, moment), performance=performance_card(conn, config))
