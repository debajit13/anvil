from __future__ import annotations

import argparse
import os
from typing import Any

from anvil.asks import answer as answering
from anvil.asks import rules
from anvil.asks import store as asks
from anvil.cli.common import help_handler
from anvil.cli.fleetctx import SEAT_ENV, Fleet, fail
from anvil.fleet import seats

MATCHED = 3


def register(commands: Any) -> None:
    _ask(commands)
    _rules(commands, "preauth", "standing permissions the owner gave, checked before an ask")
    _rules(commands, "decided", "decisions the owner made, checked before an ask")


def _ask(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "ask", help="questions for the owner: file, list, show, answer, archive")
    sub = parser.add_subparsers(title="ask commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    add = sub.add_parser("add", help="file a question for the owner")
    add.add_argument("question", help="one question, at most 80 characters, ending with ?")
    add.add_argument("--why", required=True, help="why this needs the owner")
    add.add_argument("--option", action="append", default=[], help="a choice (two or more)")
    add.add_argument("--recommend", type=int, help="the option you recommend (1-based)")
    add.add_argument("--link", action="append", default=[])
    add.add_argument("--details", default="")
    add.add_argument("--ticket")
    add.add_argument("--importance", type=int, default=2, choices=range(1, 4))
    add.add_argument("--urgency", type=int, default=2, choices=range(1, 4))
    add.add_argument("--anyway", action="store_true",
                     help="file even when a standing permission or decision matches")
    add.set_defaults(handler=run_add)
    listing = sub.add_parser("list", help="open asks (or all with --all)")
    listing.add_argument("--all", action="store_true")
    listing.set_defaults(handler=run_list)
    show = sub.add_parser("show", help="one ask with its act log")
    show.add_argument("id", type=int)
    show.set_defaults(handler=run_show)
    reply = sub.add_parser("answer", help="answer an ask; it goes to the worker that asked")
    reply.add_argument("id", type=int)
    reply.add_argument("words", nargs="?", default="")
    reply.add_argument("--option", type=int)
    reply.set_defaults(handler=run_answer)
    drop = sub.add_parser("archive", help="close an ask without answering")
    drop.add_argument("id", type=int)
    drop.add_argument("--why", default="")
    drop.set_defaults(handler=run_archive)


def _rules(commands: Any, name: str, help_text: str) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(name, help=help_text)
    sub = parser.add_subparsers(title=f"{name} commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    add = sub.add_parser("add", help="record one (the owner's words go in --quote)")
    add.add_argument("text", help="the rule or the decision")
    add.add_argument("--quote", required=True, help="the owner's own words")
    if name == "preauth":
        add.add_argument("--scope", required=True, help="repo, ticket or area it covers")
    else:
        add.add_argument("--topic", required=True)
        add.add_argument("--how", default="", help="how to apply it")
    add.set_defaults(handler=run_rule_add, kind=name)
    check = sub.add_parser("check", help="does one cover this question?")
    check.add_argument("question")
    check.set_defaults(handler=run_rule_check, kind=name)
    listing = sub.add_parser("list")
    listing.set_defaults(handler=run_rule_list, kind=name)


def run_add(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        found = rules.matches(fleet.conn, args.question)
        if found and not args.anyway:
            for match in found:
                print(f"{match.kind} #{match.id} covers this: {match.text} "
                      f"(owner: \"{match.quote}\")")
            print("not filed: act on that, or pass --anyway if it does not apply")
            return MATCHED
        seat = os.environ.get(SEAT_ENV)
        asking = seats.find(fleet.conn, seat) if seat else None
        draft = asks.Draft(title=args.question, why=args.why, options=tuple(args.option),
                           recommended=args.recommend, details=args.details,
                           links=tuple(args.link), importance=args.importance,
                           urgency=args.urgency, seat=seat,
                           ticket=args.ticket or (asking.ticket if asking else None))
        filed = asks.file(fleet.conn, draft, actor=fleet.caller_label() or "coordinator")
        print(f"ask #{filed.id} filed: {filed.title}")
        return 0
    except asks.AskError as problem:
        return fail(str(problem))
    finally:
        fleet.close()


def run_list(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        found = asks.listed(fleet.conn, status=None if args.all else "open")
        if not found:
            print("no open asks" if not args.all else "no asks")
        for ask in found:
            who = ask.seat[:8] if ask.seat else "coordinator"
            print(f"#{ask.id} {ask.status:<8} u{ask.urgency} i{ask.importance} {who:<11} "
                  f"{ask.title}")
        return 0
    finally:
        fleet.close()


def run_show(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        ask = asks.get(fleet.conn, args.id)
        print(f"#{ask.id} [{ask.status}] {ask.title}\nwhy: {ask.why}")
        for index, option in enumerate(ask.options, start=1):
            mark = " (recommended)" if ask.recommended == index else ""
            print(f"  {index}. {option}{mark}")
        if ask.details:
            print(ask.details)
        if ask.answer:
            print(f"answer: {ask.answer} ({ask.delivery or 'not delivered'})")
        for act in asks.acts(fleet.conn, ask.id):
            print(f"  {act.at[11:19]} {act.act} by {act.actor}"
                  + (f": {act.detail}" if act.detail else ""))
        return 0
    except asks.AskError as problem:
        return fail(str(problem))
    finally:
        fleet.close()


def run_answer(args: argparse.Namespace) -> int:
    if os.environ.get(SEAT_ENV):
        return fail("workers do not answer asks; the owner does")
    fleet = Fleet()
    try:
        given = asks.Answer(option=args.option, words=args.words, actor="owner")
        done = answering.answer(fleet.conn, fleet.runtime, args.id, given)
        print(f"ask #{done.id} answered: {done.answer} ({done.delivery})")
        return 0
    except asks.AskError as problem:
        return fail(str(problem))
    finally:
        fleet.close()


def run_archive(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        asks.archive(fleet.conn, args.id, fleet.caller_label() or "owner", args.why)
        print(f"ask #{args.id} archived")
        return 0
    except asks.AskError as problem:
        return fail(str(problem))
    finally:
        fleet.close()


def run_rule_add(args: argparse.Namespace) -> int:
    if os.environ.get(SEAT_ENV):
        return fail("only the owner's words become standing rules")
    fleet = Fleet()
    try:
        if args.kind == "preauth":
            rule_id = rules.add_preauth(fleet.conn, args.scope, args.text, args.quote)
        else:
            rule_id = rules.add_decision(fleet.conn, args.topic, args.text, args.how, args.quote)
        print(f"{args.kind} #{rule_id} recorded")
        return 0
    finally:
        fleet.close()


def run_rule_check(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        found = [m for m in rules.matches(fleet.conn, args.question) if m.kind == args.kind]
        for match in found:
            print(f"#{match.id} {match.text} (owner: \"{match.quote}\")")
        if not found:
            print("nothing covers it")
        return 0 if found else 1
    finally:
        fleet.close()


def run_rule_list(args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        for rule_id, text, quote in rules.listed(fleet.conn, args.kind):
            print(f"#{rule_id} {text} (owner: \"{quote}\")")
        return 0
    finally:
        fleet.close()
