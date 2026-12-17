from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from anvil.briefs import generate, issues, rules, verdict
from anvil.briefs.document import parse
from anvil.cli.common import help_handler
from anvil.cli.fleetctx import fail
from anvil.core import config as configuration
from anvil.core import io
from anvil.fleet import git
from anvil.github.gh import Gh

LINT_FAILED = 1


def register(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "brief", help="generate and check briefs")
    sub = parser.add_subparsers(title="brief commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    new = sub.add_parser("new", help="generate a brief from a ticket")
    new.add_argument("key", help="the issue: PREFIX-N or owner/repo#N")
    new.add_argument("--profile", choices=generate.PROFILES,
                     help="the brief's profile (default: bug for bug-labelled issues, else "
                          "feature)")
    new.add_argument("--repo", required=True, help="a repository from config [repos]")
    new.add_argument("--out", type=Path, help="write the brief here (default: print it)")
    new.set_defaults(handler=run_new)
    check = sub.add_parser("check", help="lint a brief and give its verdict")
    check.add_argument("file", type=Path, help="the brief")
    check.add_argument("--json", action="store_true", help="print JSON")
    check.set_defaults(handler=run_check)


def run_new(args: argparse.Namespace) -> int:
    config = configuration.load().config
    try:
        ref = issues.parse_key(args.key, config.issues.prefixes)
        made = generate.ticket_brief(Gh(), config, ref, profile=args.profile,
                                     repo_name=args.repo, label=ref.key.lower())
    except (issues.IssueError, generate.GenerateError, git.GitError) as problem:
        return fail(str(problem))
    if args.out is None:
        print(made.text, end="")
        return 0
    io.atomic_write(args.out, made.text)
    print(f"wrote {args.out} ({made.profile} brief for {ref.key}: {made.issue.title})")
    return 0


def run_check(args: argparse.Namespace) -> int:
    try:
        document = parse(args.file.read_text())
    except OSError as problem:
        return fail(f"cannot read {args.file}: {problem.strerror}")
    findings = rules.lint(document)
    decided = verdict.decide(document, findings)
    if args.json:
        print(json.dumps({"profile": document.profile, "verdict": decided.verdict,
                          "reasons": list(decided.reasons),
                          "findings": [{"rule": f.rule, "severity": f.severity,
                                        "message": f.message} for f in findings]}, indent=2))
    else:
        print(f"{args.file}: {document.profile or 'no profile'}")
        for finding in findings:
            print(f"  {finding.severity:<8} {finding.rule}: {finding.message}")
        if not findings:
            print("  no findings")
        print(f"verdict: {decided.summary}")
    return LINT_FAILED if rules.errors(findings) else 0
