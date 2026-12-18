from __future__ import annotations

import json
from dataclasses import dataclass

from anvil.core import jsonish
from anvil.github.facts import PullFacts
from anvil.github.gh import GhRunner
from anvil.review.diffmap import new_side_lines
from anvil.review.parse import Answer, Finding

CONTEXT = "anvil/claude-review"
FINDING_MARK = "<!-- anvil-finding -->"
DESCRIPTION_CHARS = 140
STATES = {"pass": "success", "changes": "failure", "error": "error", "waiting": "pending",
          "running": "pending"}


class PostError(Exception):
    pass


@dataclass(frozen=True)
class Posted:
    review_id: str
    status_id: str
    inline: int
    folded: int


def marker(head: str, round_number: int) -> str:
    return f"<!-- anvil-review head={head} round={round_number} -->"


def split_findings(answer: Answer, diff: str) -> tuple[list[Finding], list[Finding]]:
    lines = new_side_lines(diff)
    inline: list[Finding] = []
    folded: list[Finding] = []
    for finding in answer.findings:
        on_diff = finding.line is not None and finding.line in lines.get(finding.path, set())
        (inline if finding.blocks and on_diff else folded).append(finding)
    return inline, folded


def _comment(finding: Finding) -> str:
    fix = f"\n\n**Fix:** {finding.fix}" if finding.fix else ""
    return f"**{finding.severity}:** {finding.claim}{fix}\n\n{FINDING_MARK}"


def _folded(finding: Finding) -> str:
    fix = f" Fix: {finding.fix}" if finding.fix else ""
    return f"- **{finding.severity}** {finding.where()}: {finding.claim}{fix}"


def body(answer: Answer, head: str, round_number: int, folded: list[Finding]) -> str:
    verdict = "Pass" if answer.verdict == "pass" else "Changes needed"
    parts = [marker(head, round_number),
             f"### Claude review, round {round_number}: {verdict}", "", answer.summary]
    if answer.acceptance:
        parts += ["", "| Acceptance | Met | Evidence |", "|---|---|---|"]
        parts += [f"| {a.line} | {'yes' if a.met else 'no'} | {a.evidence or ''} |"
                  for a in answer.acceptance]
    if folded:
        parts += ["", "Other findings:"]
        parts += [_folded(f) for f in folded]
    parts += ["", f"_Posted by Anvil on {head[:7]}. Resolve each thread after fixing it._"]
    return "\n".join(parts)


def post_review(gh: GhRunner, facts: PullFacts, answer: Answer, diff: str,
                round_number: int) -> tuple[str, int, int]:
    inline, folded = split_findings(answer, diff)
    result = gh.run(["api", "-X", "POST", f"repos/{facts.repo}/pulls/{facts.number}/reviews",
                     "--input", "-"], stdin=json.dumps({
                         "commit_id": facts.head_sha, "event": "COMMENT",
                         "body": body(answer, facts.head_sha, round_number, folded),
                         "comments": [{"path": f.path, "line": f.line, "side": "RIGHT",
                                       "body": _comment(f)} for f in inline]}))
    if not result.ok and inline:
        folded = folded + inline
        inline = []
        result = gh.run(["api", "-X", "POST", f"repos/{facts.repo}/pulls/{facts.number}/reviews",
                         "--input", "-"], stdin=json.dumps({
                             "commit_id": facts.head_sha, "event": "COMMENT",
                             "body": body(answer, facts.head_sha, round_number, folded),
                             "comments": []}))
    if not result.ok:
        raise PostError(f"posting the review: {result.describe()}")
    data = jsonish.loads_obj(result.stdout) or {}
    review_id = jsonish.text(data, "node_id") or str(jsonish.integer(data, "id") or "")
    return review_id, len(inline), len(folded)


def post_status(gh: GhRunner, facts: PullFacts, verdict: str, description: str) -> str:
    state = STATES[verdict]
    result = gh.run(["api", "-X", "POST", f"repos/{facts.repo}/statuses/{facts.head_sha}",
                     "-f", f"state={state}", "-f", f"context={CONTEXT}",
                     "-f", f"description={description[:DESCRIPTION_CHARS]}"])
    if not result.ok:
        raise PostError(f"posting the status: {result.describe()}")
    data = jsonish.loads_obj(result.stdout) or {}
    return jsonish.text(data, "node_id") or str(jsonish.integer(data, "id") or "")


def describe(answer: Answer) -> str:
    if answer.verdict == "pass":
        return "Claude review passed"
    blockers = sum(1 for f in answer.findings if f.severity == "blocker")
    shoulds = sum(1 for f in answer.findings if f.severity == "should")
    unmet = sum(1 for a in answer.acceptance if not a.met)
    return f"changes: {blockers} blocker, {shoulds} should, {unmet} acceptance unmet"


def publish(gh: GhRunner, facts: PullFacts, answer: Answer, diff: str,
            round_number: int) -> Posted:
    review_id, inline, folded = post_review(gh, facts, answer, diff, round_number)
    status_id = post_status(gh, facts, answer.verdict, describe(answer))
    return Posted(review_id, status_id, inline, folded)
