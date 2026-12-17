from __future__ import annotations

import fnmatch
import re
from collections.abc import Collection
from dataclasses import dataclass, field

from anvil.core.config import MergeClass
from anvil.github.facts import PullFacts

REVIEW_CONTEXT = "anvil/claude-review"
MERGEABLE_STATES = frozenset({"CLEAN", "HAS_HOOKS"})
SPEC_HEADING = re.compile(r"(?im)^#{2,3}\s*spec\b")
PICTURE = re.compile(r"!\[[^\]]*\]\([^)]+\)|<img\s", re.I)


@dataclass(frozen=True)
class RepoPolicy:
    merge_class: MergeClass = "claude"
    strategy: str = "squash"
    require_spec: bool = True
    require_picture: bool = True
    ui_paths: tuple[str, ...] = ()
    tolerated_checks: tuple[str, ...] = ()


@dataclass(frozen=True)
class Evidence:
    passed_status_ids: frozenset[str] = frozenset()
    held: str | None = None
    approval_commits: frozenset[str] = field(default_factory=frozenset[str])


@dataclass(frozen=True)
class Decision:
    mergeable: bool
    unmet: tuple[str, ...]
    strategy: str
    head: str


def evaluate(facts: PullFacts, policy: RepoPolicy, evidence: Evidence = Evidence(), *,
             expected_head: str | None = None) -> Decision:
    unmet = [
        *_state(facts, expected_head),
        *_approval(facts, policy, evidence),
        *_checks(facts, policy.tolerated_checks),
        *_threads(facts),
        *_changes_requested(facts),
        *_merge_state(facts),
        *_body(facts, policy),
        *_holds(facts, evidence),
    ]
    if policy.merge_class == "never":
        unmet.insert(0, "repo class is never: merge it by hand")
    return Decision(not unmet, tuple(unmet), policy.strategy, facts.head_sha)


def _state(facts: PullFacts, expected_head: str | None) -> list[str]:
    found: list[str] = []
    if facts.state != "OPEN":
        found.append(f"pull request is {facts.state.lower()}")
    if facts.draft:
        found.append("pull request is a draft")
    if expected_head and expected_head != facts.head_sha:
        found.append(f"head moved: expected {expected_head[:7]}, now {facts.head_sha[:7]}")
    return found


def claude_pass(facts: PullFacts, evidence: Evidence) -> str | None:
    status = facts.check(REVIEW_CONTEXT)
    if status is None:
        return "claude review not on head"
    if status.state != "SUCCESS":
        return f"claude review is {status.state.lower()} on head"
    if status.id not in evidence.passed_status_ids:
        return "claude review status on head was not posted by anvild"
    return None


def human_pass(facts: PullFacts, evidence: Evidence) -> str | None:
    commits = evidence.approval_commits | {facts.head_sha}
    approved = any(r.state == "APPROVED" and r.author != facts.author and r.commit in commits
                   for r in facts.reviews)
    return None if approved else "no approval on head from someone other than the author"


def _approval(facts: PullFacts, policy: RepoPolicy, evidence: Evidence) -> list[str]:
    wanted = {"claude": ("claude",), "human": ("human",), "both": ("claude", "human"),
              "never": ()}[policy.merge_class]
    checks = {"claude": claude_pass, "human": human_pass}
    return [miss for name in wanted if (miss := checks[name](facts, evidence))]


def tolerated(name: str, patterns: Collection[str]) -> bool:
    return any(fnmatch.fnmatchcase(name, pattern) for pattern in patterns)


def _checks(facts: PullFacts, allowed: Collection[str]) -> list[str]:
    found: list[str] = []
    for check in facts.checks:
        if check.name == REVIEW_CONTEXT:
            continue
        if check.required and not check.green:
            found.append(f"required check {check.name} is {check.state.lower()}")
        elif not check.required and not check.green and not check.pending \
                and not tolerated(check.name, allowed):
            found.append(f"check {check.name} is {check.state.lower()}")
    return found


def _threads(facts: PullFacts) -> list[str]:
    count = len(facts.open_threads())
    if not count:
        return []
    return [f"{count} unresolved review thread{'s' if count != 1 else ''}"]


def _changes_requested(facts: PullFacts) -> list[str]:
    latest: dict[str, str] = {}
    for review in facts.reviews:
        if review.state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[review.author] = review.state
    return [f"changes requested by {who}" for who, state in sorted(latest.items())
            if state == "CHANGES_REQUESTED"]


def _merge_state(facts: PullFacts) -> list[str]:
    if facts.merge_state in MERGEABLE_STATES:
        return []
    if facts.merge_state == "UNSTABLE":
        return []
    return [f"merge state is {facts.merge_state.lower() or 'unknown'}"]


def touches_ui(facts: PullFacts, ui_paths: Collection[str]) -> bool:
    return any(fnmatch.fnmatchcase(path, pattern) or path.startswith(pattern.rstrip("*"))
               for path, _, _ in facts.files for pattern in ui_paths)


def _body(facts: PullFacts, policy: RepoPolicy) -> list[str]:
    found: list[str] = []
    if policy.require_spec and not SPEC_HEADING.search(facts.body):
        found.append("no ## Spec block in the body")
    if policy.require_picture and policy.ui_paths and touches_ui(facts, policy.ui_paths) \
            and not PICTURE.search(facts.body):
        found.append("UI changed but the body has no picture")
    return found


def _holds(facts: PullFacts, evidence: Evidence) -> list[str]:
    found = [f"held by label {label}" for label in facts.labels if label.startswith("hold:")]
    if evidence.held:
        found.append(f"held: {evidence.held}")
    return found
