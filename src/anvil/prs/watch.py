from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Protocol

from anvil.core import clock, db, switches
from anvil.core.config import Config
from anvil.events import store as events
from anvil.fleet import jobs, seats
from anvil.github import facts as pr_facts
from anvil.github.facts import Check, PullFacts
from anvil.github.gh import GhRunner
from anvil.merge import command as merging
from anvil.merge.policy import REVIEW_CONTEXT, RepoPolicy
from anvil.prs import drive
from anvil.prs import store as pulls
from anvil.review import store as reviews
from anvil.runtime.deliver import Delivery, Mode

SOURCE = "anvild"
FINDING_MARK = "<!-- anvil-finding -->"
LOG_CHARS = 200_000
TERMINAL = frozenset({"SUCCESS", "FAILURE", "ERROR", "CANCELLED", "TIMED_OUT",
                      "ACTION_REQUIRED", "STARTUP_FAILURE", "NEUTRAL", "SKIPPED", "STALE"})


class Teller(Protocol):
    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery: ...


@dataclass
class Deps:
    conn: sqlite3.Connection
    gh: GhRunner
    config: Config
    teller: Teller | None = None
    read: Callable[[GhRunner, str], PullFacts] = pr_facts.read


@dataclass
class Report:
    url: str
    new: list[str] = field(default_factory=list[str])
    notes: list[str] = field(default_factory=list[str])
    queued_review: bool = False
    rebuilt: list[str] = field(default_factory=list[str])
    merged: bool = False
    unmet: tuple[str, ...] = ()
    error: str | None = None


def link_legs(conn: sqlite3.Connection) -> None:
    for seat in seats.all_seats(conn):
        if not seat.pr_url or not seat.job_id:
            continue
        legs = jobs.legs_of(conn, seat.job_id)
        if any(leg.pr_url == seat.pr_url for leg in legs):
            continue
        target = next((leg for leg in legs if leg.branch and leg.branch == seat.branch
                       and not leg.pr_url), None) or next(
            (leg for leg in legs if not leg.pr_url), None)
        if target is not None:
            jobs.set_leg(conn, seat.job_id, target.seq, pr_url=seat.pr_url)


def watch_set(conn: sqlite3.Connection, config: Config) -> list[str]:
    link_legs(conn)
    found: dict[str, str] = {}
    rows = conn.execute("SELECT pr_url FROM legs WHERE status = 'open' AND pr_url IS NOT NULL")
    for row in rows:
        found.setdefault(str(row["pr_url"]), "leg")
    for seat in seats.all_seats(conn, include_gone=False):
        if seat.pr_url and seat.state != "merged":
            found.setdefault(seat.pr_url, "leg")
    for url in config.prs.extra:
        found.setdefault(url, "extra")
    for pull in pulls.all_pulls(conn, open_only=True):
        if pull.source in ("extra", "manual", "own"):
            found.setdefault(pull.url, pull.source)
    urls: list[str] = []
    for url, source in found.items():
        try:
            pulls.track(conn, url, source)
        except pr_facts.FactsError:
            continue
        urls.append(pr_facts.parse_url(url).url)
    return urls


def seat_for(conn: sqlite3.Connection, url: str) -> seats.Seat | None:
    for seat in seats.all_seats(conn, include_gone=True):
        if seat.pr_url == url:
            return seat
    return None


def _first_line(text: str, limit: int = 160) -> str:
    line = next((part.strip() for part in text.splitlines()
                 if part.strip() and not part.strip().startswith("<!--")), "")
    return line if len(line) <= limit else line[:limit - 1] + "…"


def _check_key(facts: PullFacts, check: Check) -> str:
    return f"check:{check.name}:{facts.head_sha}:{check.state}"


def report_new(conn: sqlite3.Connection, facts: PullFacts) -> list[str]:
    url = facts.url
    items: dict[str, tuple[str, str, str]] = {}
    items[f"head:{facts.head_sha}"] = ("head", "pr.head",
                                       f"new head {facts.head_sha[:7]} on {url}")
    for review in facts.reviews:
        if review.ours:
            continue
        silent = review.state == "COMMENTED" and not review.body.strip()
        items[f"review:{review.id}"] = (
            "review", "pr.comment" if silent else "pr.review",
            f"{review.state.lower().replace('_', ' ')} by {review.author} on {url}: "
            f"{_first_line(review.body) or '(no text)'}")
    for thread in facts.threads:
        for comment in thread.comments:
            if FINDING_MARK in comment.body:
                continue
            items[f"comment:{comment.id}"] = (
                "comment", "pr.comment",
                f"{comment.author} on {thread.path}:{thread.line or ''} of {url}: "
                f"{_first_line(comment.body)}")
    for check in facts.checks:
        if check.state in TERMINAL and check.name != REVIEW_CONTEXT:
            items[_check_key(facts, check)] = (
                "ci", "pr.ci", f"{check.name} {check.state.lower()} at {facts.head_sha[:7]} "
                               f"on {url}")
    if facts.state in ("MERGED", "CLOSED"):
        items[f"state:{facts.state}"] = ("state", f"pr.{facts.state.lower()}",
                                         f"{url} is {facts.state.lower()}")
    first_time = not pulls.seen_any(conn, url)
    new = pulls.first_sight(conn, url, list(items))
    lines: list[str] = []
    for key in new:
        kind, event_kind, line = items[key]
        pulls.add_inbox(conn, url, kind, line)
        lines.append(line)
        if first_time and kind in ("ci", "head", "comment"):
            continue
        if kind == "state":
            continue
        events.add(conn, SOURCE, event_kind, f"{url}#{key}", line)
    return lines


def _signatures_hit(deps: Deps, facts: PullFacts, check: Check) -> bool:
    if check.run_id is None or not deps.config.prs.flake_signatures:
        return False
    result = deps.gh.run(["run", "view", str(check.run_id), "--log-failed", "-R", facts.repo])
    log = result.stdout[-LOG_CHARS:]
    return any(signature in log for signature in deps.config.prs.flake_signatures)


def rebuild_flakes(deps: Deps, facts: PullFacts, policy: RepoPolicy) -> list[str]:
    if not deps.config.prs.rebuild_flakes or pulls.rebuilt(deps.conn, facts.url, facts.head_sha):
        return []
    failing = [c for c in facts.checks if c.name in drive.failing_checks(facts, policy)]
    flaky = [c for c in failing if _signatures_hit(deps, facts, c)]
    if not flaky:
        return []
    for check in flaky:
        result = deps.gh.run(["run", "rerun", str(check.run_id), "--failed", "-R", facts.repo])
        outcome = "rerun" if result.ok else f"rerun failed: {result.describe()}"
        pulls.record_rebuild(deps.conn, facts.url, facts.head_sha, outcome)
        events.add(deps.conn, SOURCE, "pr.rebuild", f"{facts.url}#{facts.head_sha}",
                   f"{check.name} on {facts.url} failed on infrastructure; {outcome}")
    return [c.name for c in flaky]


def drive_worker(deps: Deps, facts: PullFacts, policy: RepoPolicy, *,
                 skip_ci: bool) -> list[str]:
    seat = seat_for(deps.conn, facts.url)
    wanted = drive.needs(facts, policy, skip_ci=skip_ci)
    if not wanted:
        return []
    if seat is None or seat.is_gone or deps.teller is None:
        names = ", ".join(need.name for need in wanted)
        events.add(deps.conn, SOURCE, "pr.stuck", f"{facts.url}#{facts.head_sha}",
                   f"{facts.url} needs {names} and no live worker owns it")
        return []
    sent: list[str] = []
    for need in wanted:
        note_id = pulls.add_note(deps.conn, facts.url, seat.uuid, need.name,
                                 head=facts.head_sha, text=need.text)
        if note_id is None:
            continue
        delivery = deps.teller.deliver(seat.uuid, need.text, "anvild", "when_idle", 0.0)
        pulls.set_note(deps.conn, note_id, delivery.outcome)
        events.add(deps.conn, SOURCE, "pr.note", f"{facts.url}#{need.name}#{facts.head_sha}",
                   f"told {seat.label} about {need.name} on {facts.url} ({delivery.outcome})")
        sent.append(need.name)
    return sent


def ci_settled(facts: PullFacts, policy: RepoPolicy) -> bool:
    others = [c for c in facts.checks if c.name != REVIEW_CONTEXT]
    if any(c.pending and c.required for c in others):
        return False
    return not drive.failing_checks(facts, policy) and not any(c.pending for c in others
                                                                if c.required)


def reviewable(deps: Deps, facts: PullFacts, policy: RepoPolicy) -> bool:
    config = deps.config.review
    return (config.enabled and switches.is_on(deps.conn, switches.REVIEW)
            and policy.merge_class in ("claude", "both")
            and facts.state == "OPEN" and not facts.draft
            and not merging.held_reason(deps.conn, facts.url)
            and wants_review(deps.conn, facts)
            and (not config.after_ci or ci_settled(facts, policy)))


def finding_threads(facts: PullFacts) -> list[pr_facts.Thread]:
    return [t for t in facts.threads
            if t.comments and FINDING_MARK in t.comments[0].body]


def wants_review(conn: sqlite3.Connection, facts: PullFacts) -> bool:
    latest = reviews.for_head(conn, facts.url, facts.head_sha)
    if latest is None:
        return True
    if latest.verdict != "changes":
        return False
    ours = finding_threads(facts)
    return bool(ours) and all(t.resolved for t in ours) and not facts.open_threads()


def queue_review(deps: Deps, facts: PullFacts, policy: RepoPolicy) -> bool:
    config = deps.config.review
    if not reviewable(deps, facts, policy):
        return False
    if reviews.rounds(deps.conn, facts.url) >= config.max_rounds:
        row = reviews.queue(deps.conn, facts.url, facts.head_sha, force=True)
        reviews.mark(deps.conn, row.id, verdict="skipped", error="round cap",
                     ended_at=clock.stamp())
        deps.gh.run(["api", "-X", "POST", f"repos/{facts.repo}/statuses/{facts.head_sha}",
                     "-f", "state=failure", "-f", f"context={REVIEW_CONTEXT}",
                     "-f", f"description=round cap ({config.max_rounds}) reached"])
        events.add(deps.conn, SOURCE, "review.round_cap", facts.url,
                   f"{facts.url} reached the review round cap ({config.max_rounds}). The owner "
                   "decides: merge as is, keep fixing, or close.")
        return False
    reviews.queue(deps.conn, facts.url, facts.head_sha, force=True)
    return True


def try_merge(deps: Deps, facts: PullFacts) -> tuple[bool, tuple[str, ...]]:
    decision = merging.check(merging.Deps(deps.conn, deps.gh, deps.config, deps.read), facts)
    if not decision.mergeable:
        return False, decision.unmet
    if not deps.config.merge.enabled or not switches.is_on(deps.conn, switches.MERGE):
        return False, ("merging is switched off",)
    outcome = merging.merge(merging.Deps(deps.conn, deps.gh, deps.config, deps.read), facts.url,
                            by="anvild", facts=facts)
    if not outcome.merged:
        events.add(deps.conn, SOURCE, "merge.failed", f"{facts.url}#{facts.head_sha}",
                   f"merging {facts.url} failed: {outcome.message}")
    return outcome.merged, outcome.decision.unmet


def settle_closed(deps: Deps, facts: PullFacts) -> None:
    key = f"settled:{facts.state}"
    if not pulls.first_sight(deps.conn, facts.url, [key]):
        return
    if facts.state == "MERGED":
        merging.landed(merging.Deps(deps.conn, deps.gh, deps.config, deps.read), facts)
        return
    with db.transaction(deps.conn):
        deps.conn.execute("UPDATE legs SET status = 'closed', updated_at = ? WHERE pr_url = ?",
                          (clock.stamp(), facts.url))
    events.add(deps.conn, SOURCE, "pr.closed", facts.url,
               f"{facts.url} was closed without merging")


def pass_one(deps: Deps, url: str) -> Report:
    report = Report(url)
    link_legs(deps.conn)
    try:
        facts = deps.read(deps.gh, url)
    except pr_facts.FactsError as failure:
        report.error = str(failure)
        return report
    pulls.save_facts(deps.conn, facts, by_pass=True)
    report.new = report_new(deps.conn, facts)
    if facts.state != "OPEN":
        if not merged_by_us(deps.conn, facts):
            settle_closed(deps, facts)
        return report
    return act_on(deps, facts, report)


def act_on(deps: Deps, facts: PullFacts, report: Report) -> Report:
    policy = merging.policy_for(deps.config, facts.repo)
    report.rebuilt = rebuild_flakes(deps, facts, policy)
    report.notes = drive_worker(deps, facts, policy, skip_ci=bool(report.rebuilt))
    report.queued_review = queue_review(deps, facts, policy)
    report.merged, report.unmet = try_merge(deps, facts)
    return report


def merged_by_us(conn: sqlite3.Connection, facts: PullFacts) -> bool:
    row = conn.execute("SELECT 1 FROM merges WHERE url = ? AND decision = 'merged'",
                       (facts.url,)).fetchone()
    if row is not None:
        pulls.first_sight(conn, facts.url, [f"settled:{facts.state}"])
    return row is not None


def due(pull: pulls.Pull | None, every: float) -> bool:
    if pull is None or not pull.read_at:
        return True
    return clock.utc_now() - clock.parse(pull.read_at) >= timedelta(seconds=every)


def reviewed_since_read(conn: sqlite3.Connection, url: str, pull: pulls.Pull | None) -> bool:
    read_at = (pull.read_at if pull else None) or ""
    return any(row.ended_at and row.ended_at > read_at for row in reviews.of_url(conn, url))


def tick(deps: Deps) -> list[Report]:
    done: list[Report] = []
    for url in watch_set(deps.conn, deps.config):
        pull = pulls.get(deps.conn, url)
        if not (due(pull, deps.config.prs.pass_every)
                or reviewed_since_read(deps.conn, url, pull)):
            probe = pr_facts.probe(deps.gh, url, pull.etag if pull else None)
            pulls.save_probe(deps.conn, url, probe.etag)
            if not probe.changed:
                continue
        done.append(pass_one(deps, url))
    return done
