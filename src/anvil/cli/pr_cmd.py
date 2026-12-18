from __future__ import annotations

import argparse
import json
import os
from typing import Any

from anvil.cli.common import help_handler
from anvil.cli.fleetctx import SEAT_ENV, Fleet, fail
from anvil.core import switches
from anvil.github import facts as pr_facts
from anvil.merge import command as merging
from anvil.prs import store as pulls
from anvil.prs import watch
from anvil.review import run as review_run
from anvil.review import stats as review_stats
from anvil.review import store as reviews

WORKER_REFUSAL = ("workers never merge, hold or review: push your branch and end with "
                  "TASK_COMPLETE; Anvil merges when its policy is met")


def register(commands: Any) -> None:
    _merge(commands)
    _pr(commands)
    _review(commands)


def _merge(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "merge", help="merge a PR when the policy is met, or switch automatic merging on/off")
    parser.add_argument("target", help="a pull request URL, or on | off | status")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="list what is unmet; change nothing")
    mode.add_argument("--dry-run", action="store_true", help="say what would be merged")
    parser.set_defaults(handler=run_merge)


def _pr(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "pr", help="watched pull requests: status, inbox, refresh, hold")
    sub = parser.add_subparsers(title="pr commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    status = sub.add_parser("status", help="every watched PR, or one, with what blocks it")
    status.add_argument("url", nargs="?")
    status.add_argument("--json", action="store_true")
    status.set_defaults(handler=run_status)
    inbox = sub.add_parser("inbox", help="what happened on watched PRs that nobody has read")
    inbox.add_argument("url", nargs="?")
    inbox.add_argument("--all", action="store_true", help="include lines already read")
    inbox.add_argument("--ack", action="store_true", help="mark the shown lines read")
    inbox.set_defaults(handler=run_inbox)
    refresh = sub.add_parser("refresh", help="read a PR now and act on it as the loop would")
    refresh.add_argument("url")
    refresh.set_defaults(handler=run_refresh)
    hold = sub.add_parser("hold", help="never merge this PR until unheld")
    hold.add_argument("url")
    hold.add_argument("reason", nargs="?", default="held by the owner")
    hold.set_defaults(handler=run_hold)
    unhold = sub.add_parser("unhold", help="lift a hold")
    unhold.add_argument("url")
    unhold.set_defaults(handler=run_unhold)
    track = sub.add_parser("watch", help="watch a PR no worker owns")
    track.add_argument("url")
    track.set_defaults(handler=run_watch)


def _review(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "review", help="the Claude PR review: queue one, see status, run a queued one")
    sub = parser.add_subparsers(title="review commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    queue = sub.add_parser("queue", help="queue a review of a PR's current head")
    queue.add_argument("url")
    queue.add_argument("--force", action="store_true", help="again, even if this head has one")
    queue.set_defaults(handler=run_review_queue)
    status = sub.add_parser("status", help="reviews per PR, and today's token spend")
    status.add_argument("url", nargs="?")
    status.set_defaults(handler=run_review_status)
    stats = sub.add_parser("stats", help="how the Claude review has done: rounds, and which "
                                         "findings were acted on, carried or left at merge")
    stats.set_defaults(handler=run_review_stats)
    run = sub.add_parser("run", help="run one queued review now (anvild does this)")
    run.add_argument("id", type=int)
    run.set_defaults(handler=run_review_run)


def _is_worker() -> bool:
    return bool(os.environ.get(SEAT_ENV))


def run_merge(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        if args.target in (switches.ON, switches.OFF, "status"):
            return _switch(fleet, args.target)
        if _is_worker() and not (args.check or args.dry_run):
            return fail(WORKER_REFUSAL)
        deps = merging.Deps(fleet.conn, fleet.gh, fleet.config)
        try:
            read = pr_facts.read(fleet.gh, args.target)
        except pr_facts.FactsError as problem:
            return fail(str(problem))
        pulls.save_facts(fleet.conn, read, by_pass=False)
        if args.check:
            decision = merging.check(deps, read)
            print(_decision_text(read, decision.unmet))
            return 0 if decision.mergeable else 1
        outcome = merging.merge(deps, read.url, dry_run=args.dry_run, by="owner", facts=read)
        print(f"{read.url}: {outcome.message}")
        return 0 if outcome.merged or (args.dry_run and outcome.decision.mergeable) else 1
    finally:
        fleet.close()


def _switch(fleet: Fleet, target: str) -> int:
    if target != "status":
        if _is_worker():
            return fail(WORKER_REFUSAL)
        switches.put(fleet.conn, switches.MERGE, target)
    state = switches.get(fleet.conn, switches.MERGE)
    configured = "" if fleet.config.merge.enabled else " (but merge.enabled = false in config)"
    print(f"automatic merging is {state}{configured}")
    return 0


def _decision_text(read: pr_facts.PullFacts, unmet: tuple[str, ...]) -> str:
    head = f"{read.url} at {read.head_sha[:7]}"
    if not unmet:
        return f"{head}: mergeable"
    return f"{head}: not mergeable\n" + "\n".join(f"  - {u}" for u in unmet)


def run_status(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        deps = merging.Deps(fleet.conn, fleet.gh, fleet.config)
        rows: list[dict[str, Any]] = []
        targets = [pulls.get(fleet.conn, pr_facts.parse_url(args.url).url)] if args.url \
            else pulls.all_pulls(fleet.conn)
        for pull in targets:
            if pull is None or pull.facts is None:
                continue
            read = pull.facts
            unmet = merging.check(deps, read).unmet if read.state == "OPEN" else ()
            latest = reviews.for_head(fleet.conn, read.url, read.head_sha)
            rows.append({"url": read.url, "title": read.title, "state": read.state,
                         "head": read.head_sha[:7], "unmet": list(unmet),
                         "review": review_run.describe(latest) if latest else "none on head",
                         "held": pull.hold_reason, "read_at": pull.read_at})
        if args.json:
            print(json.dumps(rows, indent=2))
            return 0
        if not rows:
            print("no watched pull requests yet (the prs loop finds them from workers)")
        for row in rows:
            print(f"{row['url']}  {row['state'].lower()}  {row['head']}  {row['title']}")
            print(f"  review: {row['review']}")
            if row["held"]:
                print(f"  held: {row['held']}")
            for item in row["unmet"]:
                print(f"  - {item}")
        return 0
    finally:
        fleet.close()


def run_inbox(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        url = pr_facts.parse_url(args.url).url if args.url else None
        lines = pulls.inbox(fleet.conn, url=url, include_acked=args.all)
        for line in lines:
            print(f"{line.at[11:19]} {line.kind:<8} {line.line}")
        if not lines:
            print("inbox is empty")
        if args.ack and lines:
            pulls.ack_inbox(fleet.conn, [line.id for line in lines])
        return 0
    finally:
        fleet.close()


def run_refresh(args: argparse.Namespace) -> int:
    if _is_worker():
        return fail(WORKER_REFUSAL)
    fleet = Fleet()
    try:
        url = pr_facts.parse_url(args.url).url
        pulls.track(fleet.conn, url, "manual")
        report = watch.pass_one(watch.Deps(fleet.conn, fleet.gh, fleet.config,
                                           teller=fleet.runtime), url)
        if report.error:
            return fail(report.error)
        for line in report.new:
            print(f"new: {line}")
        for name in report.notes:
            print(f"told the worker: {name}")
        for name in report.rebuilt:
            print(f"re-ran flaky check: {name}")
        if report.queued_review:
            print("queued a Claude review of the head")
        print("merged" if report.merged else
              "not merged: " + ("; ".join(report.unmet) or "nothing to do"))
        return 0
    finally:
        fleet.close()


def run_hold(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        pulls.hold(fleet.conn, args.url, "worker" if _is_worker() else "owner", args.reason)
        print(f"{args.url}: held ({args.reason})")
        return 0
    finally:
        fleet.close()


def run_unhold(args: argparse.Namespace) -> int:
    if _is_worker():
        return fail(WORKER_REFUSAL)
    fleet = Fleet()
    try:
        pulls.unhold(fleet.conn, args.url)
        print(f"{args.url}: hold lifted")
        return 0
    finally:
        fleet.close()


def run_watch(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        pulls.track(fleet.conn, args.url, "manual")
        print(f"watching {pr_facts.parse_url(args.url).url}")
        return 0
    except pr_facts.FactsError as problem:
        return fail(str(problem))
    finally:
        fleet.close()


def run_review_queue(args: argparse.Namespace) -> int:
    if _is_worker():
        return fail(WORKER_REFUSAL)
    fleet = Fleet()
    try:
        read = pr_facts.read(fleet.gh, args.url)
        pulls.save_facts(fleet.conn, read, by_pass=False)
        row = reviews.queue(fleet.conn, read.url, read.head_sha, force=args.force)
        print(f"{read.url}: review {row.id} round {row.round} on {read.head_sha[:7]} "
              f"is {row.verdict} (anvild runs it within 15 s)")
        return 0
    except pr_facts.FactsError as problem:
        return fail(str(problem))
    finally:
        fleet.close()


def run_review_status(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        urls = [pr_facts.parse_url(args.url).url] if args.url else sorted(
            {str(r["url"]) for r in fleet.conn.execute("SELECT url FROM reviews")})
        for url in urls:
            print(url)
            for row in reviews.of_url(fleet.conn, url):
                print(f"  {review_run.describe(row)}")
        spent = reviews.tokens_today(fleet.conn)
        print(f"tokens in the last 24 h: {spent:,} of {fleet.config.review.daily_budget:,}")
        return 0
    finally:
        fleet.close()


def run_review_run(args: argparse.Namespace) -> int:
    if _is_worker():
        return fail(WORKER_REFUSAL)
    fleet = Fleet()
    try:
        ran = review_run.run_one(review_run.Deps(fleet.conn, fleet.gh, fleet.config), args.id)
        print(f"review {args.id}: {ran.verdict}: {ran.message}")
        return 0 if ran.verdict in ("pass", "changes", "skipped", "waiting") else 1
    finally:
        fleet.close()


def _percent(value: float | None) -> str:
    return "—" if value is None else f"{value:.0%}"


def run_review_stats(_args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        found = review_stats.gather(fleet.conn)
    finally:
        fleet.close()
    if not found.reviews:
        print("no finished reviews yet")
        return 0
    rounds = ", ".join(f"{n} in {r} round{'s' if r > 1 else ''}"
                       for r, n in sorted(found.rounds.items()))
    print(f"{found.reviews} reviews on {found.prs} PRs; {found.passed_first_time} passed the "
          f"first round; {rounds}")
    print(f"spent {found.tokens:,} tokens, ${found.cost:.2f}")
    print(f"\n{'SEVERITY':<10}{'ACTED':>7}{'CARRIED':>9}{'AT MERGE':>10}{'PENDING':>9}"
          f"{'ACTED %':>9}")
    for severity in ("blocker", "should", "nit"):
        counts = found.fates.get(severity)
        if not counts:
            continue
        print(f"{severity:<10}{counts['acted']:>7}{counts['carried']:>9}"
              f"{counts['open_at_merge']:>10}{counts['pending']:>9}"
              f"{_percent(found.share(severity, 'acted')):>9}")
    print("\nacted: the next round on a new head did not raise it again; carried: it did; at "
          "merge: the PR merged with it standing")
    return 0
