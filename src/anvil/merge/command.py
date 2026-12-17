from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field

from anvil.core import clock, db
from anvil.core.config import Config, RepoConfig
from anvil.events import store as events
from anvil.fleet import seats
from anvil.github import facts as pr_facts
from anvil.github.facts import PullFacts
from anvil.github.gh import GhRunner
from anvil.merge.policy import Decision, Evidence, RepoPolicy, evaluate
from anvil.review import store as reviews

SOURCE = "anvild"


class MergeError(Exception):
    pass


@dataclass(frozen=True)
class Deps:
    conn: sqlite3.Connection
    gh: GhRunner
    config: Config
    read: Callable[[GhRunner, str], PullFacts] = field(default=pr_facts.read)


@dataclass(frozen=True)
class Outcome:
    decision: Decision
    merged: bool
    message: str
    facts: PullFacts


def repo_for(config: Config, repo: str) -> RepoConfig | None:
    return next((r for r in config.repos.values() if r.github.lower() == repo.lower()), None)


def policy_for(config: Config, repo: str) -> RepoPolicy:
    found = repo_for(config, repo)
    merge = config.merge
    return RepoPolicy(merge_class=found.merge_class if found else "claude",
                      strategy=merge.strategy, require_spec=merge.require_spec,
                      require_picture=merge.require_picture,
                      ui_paths=tuple(found.ui_paths) if found else (),
                      tolerated_checks=tuple(merge.tolerated_checks))


def held_reason(conn: sqlite3.Connection, url: str) -> str | None:
    row = conn.execute("SELECT held_by, hold_reason FROM pulls WHERE url = ?", (url,)).fetchone()
    if row is None or not row["held_by"]:
        return None
    return f"{row['hold_reason'] or 'no reason given'} (by {row['held_by']})"


def evidence_for(conn: sqlite3.Connection, facts: PullFacts) -> Evidence:
    return Evidence(passed_status_ids=reviews.passed_status_ids(conn, facts.url, facts.head_sha),
                    held=held_reason(conn, facts.url))


def check(deps: Deps, facts: PullFacts, *, expected_head: str | None = None) -> Decision:
    return evaluate(facts, policy_for(deps.config, facts.repo), evidence_for(deps.conn, facts),
                    expected_head=expected_head)


def _record(conn: sqlite3.Connection, url: str, head: str, decision: str, unmet: tuple[str, ...],
            *, by: str) -> None:
    with db.transaction(conn):
        conn.execute("INSERT INTO merges (url, head_sha, decision, unmet, at, by) "
                     "VALUES (?, ?, ?, ?, ?, ?)",
                     (url, head, decision, json.dumps(list(unmet)), clock.stamp(), by))


def merge(deps: Deps, url: str, *, dry_run: bool = False, by: str = "owner",
          facts: PullFacts | None = None) -> Outcome:
    read = facts or deps.read(deps.gh, url)
    decision = check(deps, read)
    if not decision.mergeable:
        _record(deps.conn, read.url, read.head_sha, "refused", decision.unmet, by=by)
        return Outcome(decision, False, "refused: " + "; ".join(decision.unmet), read)
    if dry_run:
        _record(deps.conn, read.url, read.head_sha, "dry-run", (), by=by)
        return Outcome(decision, False, f"would {decision.strategy}-merge {read.head_sha[:7]}",
                       read)
    result = deps.gh.run(["pr", "merge", read.url, f"--{decision.strategy}",
                          "--match-head-commit", read.head_sha])
    if not result.ok:
        _record(deps.conn, read.url, read.head_sha, "failed", (result.describe(),), by=by)
        return Outcome(decision, False, f"gh pr merge failed: {result.describe()}", read)
    after = deps.read(deps.gh, read.url)
    if after.state != "MERGED":
        _record(deps.conn, read.url, read.head_sha, "failed", (f"state is {after.state}",), by=by)
        return Outcome(decision, False, f"merge did not take: the PR is {after.state}", after)
    _record(deps.conn, read.url, read.head_sha, "merged", (), by=by)
    landed(deps, after)
    if deps.config.merge.delete_branch and after.head_ref:
        deps.gh.run(["api", "-X", "DELETE",
                     f"repos/{after.repo}/git/refs/heads/{after.head_ref}"])
    return Outcome(decision, True, f"merged {after.head_sha[:7]} ({decision.strategy})", after)


def landed(deps: Deps, facts: PullFacts) -> None:
    at = clock.stamp()
    with db.transaction(deps.conn):
        deps.conn.execute("UPDATE legs SET status = 'merged', updated_at = ? WHERE pr_url = ?",
                          (at, facts.url))
        deps.conn.execute("UPDATE pulls SET state = 'MERGED', facts = ?, updated_at = ? "
                          "WHERE url = ?", (facts.to_json(), at, facts.url))
    for seat in seats.all_seats(deps.conn, include_gone=False):
        if seat.pr_url == facts.url and seat.state != "merged":
            seats.update(deps.conn, seat.uuid, {"state": "merged"}, actor="anvild")
    closes = ", ".join(f"#{i.number}" for i in facts.issues) or "no linked issue"
    events.add(deps.conn, SOURCE, "pr.merged", facts.url,
               f"LANDED {facts.url} ({facts.title}) at {facts.head_sha[:7]}; closes {closes}")
