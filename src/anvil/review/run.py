from __future__ import annotations

import contextlib
import json
import os
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from anvil.core import clock, paths
from anvil.core.config import Config
from anvil.events import store as events
from anvil.fleet import git
from anvil.github import facts as pr_facts
from anvil.github.facts import PullFacts
from anvil.github.gh import GhRunner
from anvil.review import parse as answers
from anvil.review import post, prompt
from anvil.review import store as reviews
from anvil.review.store import ReviewRow
from anvil.runtime import print_call
from anvil.runtime.print_call import PrintResult, PrintSpec

SOURCE = "anvild"
MAX_ATTEMPTS = 2

Caller = Callable[[PrintSpec], PrintResult]


@dataclass
class Deps:
    conn: sqlite3.Connection
    gh: GhRunner
    config: Config
    call: Caller = print_call.call
    read: Callable[[GhRunner, str], PullFacts] = pr_facts.read
    checkout: Callable[[Path, PullFacts, Path], str] | None = None


@dataclass(frozen=True)
class Ran:
    verdict: str
    message: str


def model_for(config: Config) -> str:
    return config.review.model or config.models.strong


def repo_path(config: Config, facts: PullFacts) -> Path | None:
    for repo in config.repos.values():
        if repo.github.lower() == facts.repo.lower():
            return Path(repo.path).expanduser()
    return None


def conventions_for(config: Config, facts: PullFacts) -> tuple[tuple[str, ...], str]:
    for repo in config.repos.values():
        if repo.github.lower() == facts.repo.lower():
            return tuple(repo.conventions), repo.notes
    return (), ""


def default_checkout(repo: Path, facts: PullFacts, where: Path) -> str:
    git.fetch_pull(repo, facts.base_ref, facts.number)
    git.detached_checkout(repo, where, facts.head_sha)
    return git.diff_against(where, facts.base_ref, facts.head_sha)


def previous_round(conn: sqlite3.Connection, facts: PullFacts,
                   row: ReviewRow) -> prompt.Previous | None:
    earlier = [r for r in reviews.of_url(conn, facts.url)
               if r.round < row.round and r.verdict in ("pass", "changes")]
    if not earlier:
        return None
    last = earlier[-1]
    replies = tuple(f"{t.path}:{t.line} {'resolved' if t.resolved else 'open'}: "
                    + " / ".join(c.body.replace(post.FINDING_MARK, "").strip()[:300]
                                 for c in t.comments[1:])
                    for t in facts.threads if t.comments)
    return prompt.Previous(last.round, last.findings or "[]", replies)


def over_budget(deps: Deps) -> bool:
    return reviews.tokens_today(deps.conn) >= deps.config.review.daily_budget


def run_one(deps: Deps, review_id: int) -> Ran:
    row = reviews.get(deps.conn, review_id)
    facts = deps.read(deps.gh, row.url)
    if facts.head_sha != row.head_sha or facts.state != "OPEN":
        reviews.mark(deps.conn, row.id, verdict="skipped", ended_at=clock.stamp(),
                     error=f"head moved to {facts.head_sha[:7]} or PR {facts.state.lower()}")
        return Ran("skipped", "the head moved or the PR is no longer open")
    if over_budget(deps):
        reviews.mark(deps.conn, row.id, verdict="waiting", error="waiting for budget")
        post.post_status(deps.gh, facts, "waiting", "waiting for budget")
        return Ran("waiting", "the daily review budget is spent")
    reviews.mark(deps.conn, row.id, verdict="running", pid=os.getpid(),
                 model=model_for(deps.config), started_at=clock.stamp(),
                 attempts=row.attempts + 1)
    events.add(deps.conn, SOURCE, "review.started", f"{row.url}#{row.head_sha}",
               f"Claude review round {row.round} started on {row.url} at {row.head_sha[:7]}")
    try:
        return _review(deps, row, facts)
    except (git.GitError, post.PostError, OSError) as failure:
        return _failed(deps, row, facts, str(failure))


def _review(deps: Deps, row: ReviewRow, facts: PullFacts) -> Ran:
    repo = repo_path(deps.config, facts)
    if repo is None:
        return _failed(deps, row, facts, f"no [repos] entry has github = {facts.repo}")
    where = paths.review_dir() / f"{facts.repo.replace('/', '-')}-{facts.number}-" \
                                 f"{facts.head_sha[:7]}"
    checkout = deps.checkout or default_checkout
    try:
        diff = checkout(repo, facts, where)
        conventions, notes = conventions_for(deps.config, facts)
        built = prompt.build(prompt.Inputs(facts, diff, conventions, notes,
                                           previous_round(deps.conn, facts, row)),
                             deps.config.review.max_input_tokens)
        spec = PrintSpec(claude_bin=deps.config.runtime.claude_bin,
                         model=model_for(deps.config), prompt=built.text, cwd=where,
                         timeout=float(deps.config.review.timeout),
                         effort=deps.config.review.effort,
                         max_turns=deps.config.review.max_turns, read_only_tools=True)
        result = deps.call(spec)
    finally:
        if deps.checkout is None:
            git.worktree_discard(repo, where)
    if not result.ok:
        return _failed(deps, row, facts, result.error, tokens=result.tokens, cost=result.cost)
    try:
        answer = answers.parse(result.text)
    except answers.ParseError as bad:
        return _failed(deps, row, facts, f"bad answer: {bad}", tokens=result.tokens,
                       cost=result.cost)
    posted = post.publish(deps.gh, facts, answer, diff, row.round)
    reviews.mark(deps.conn, row.id, verdict=answer.verdict, summary=answer.summary,
                 findings=answer.findings_json(), review_id=posted.review_id,
                 status_id=posted.status_id, tokens=result.tokens, cost=result.cost,
                 ended_at=clock.stamp(), pid=None, error=None)
    events.add(deps.conn, SOURCE, "review.posted", f"{row.url}#{row.head_sha}",
               f"Claude review round {row.round} on {row.url}: {answer.verdict} "
               f"({posted.inline} inline, {posted.folded} in the summary)")
    return Ran(answer.verdict, post.describe(answer))


def _failed(deps: Deps, row: ReviewRow, facts: PullFacts, why: str, *, tokens: int = 0,
            cost: float = 0.0) -> Ran:
    current = reviews.get(deps.conn, row.id)
    retry = current.attempts < MAX_ATTEMPTS
    reviews.mark(deps.conn, row.id, verdict="queued" if retry else "error", error=why[:500],
                 tokens=(current.tokens or 0) + tokens, cost=(current.cost or 0.0) + cost,
                 pid=None, ended_at=None if retry else clock.stamp())
    if not retry:
        with contextlib.suppress(post.PostError):
            post.post_status(deps.gh, facts, "error", "Claude review failed; see anvil")
        events.add(deps.conn, SOURCE, "review.error", f"{row.url}#{row.head_sha}",
                   f"the Claude review of {row.url} failed twice: {why[:300]}")
    return Ran("queued" if retry else "error", why)


def describe(row: ReviewRow) -> str:
    findings: list[object] = json.loads(row.findings) if row.findings else []
    return (f"round {row.round} {row.head_sha[:7]} {row.verdict}"
            + (f" · {len(findings)} findings" if findings else "")
            + (f" · {row.tokens} tokens" if row.tokens else "")
            + (f" · {row.error}" if row.error else ""))
