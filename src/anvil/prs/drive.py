from __future__ import annotations

from dataclasses import dataclass

from anvil.github.facts import PullFacts
from anvil.merge.policy import (
    PICTURE,
    REVIEW_CONTEXT,
    SPEC_HEADING,
    RepoPolicy,
    tolerated,
    touches_ui,
)

COMMENT_CHARS = 400
BEHIND_STATES = frozenset({"BEHIND", "DIRTY"})
REPLY = ("gh api graphql -f query='mutation($t:ID!,$b:String!){addPullRequestReviewThreadReply("
         "input:{pullRequestReviewThreadId:$t,body:$b}){comment{id}}}' -f t=<thread> "
         "-f b='<what you changed>'")
RESOLVE = ("gh api graphql -f query='mutation($t:ID!){resolveReviewThread(input:{threadId:$t})"
           "{thread{isResolved}}}' -f t=<thread>")


@dataclass(frozen=True)
class Need:
    name: str
    text: str


def _clip(text: str, limit: int = COMMENT_CHARS) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[:limit - 1] + "…"


def _said(text: str, facts: PullFacts) -> str:
    flat = " ".join(text.replace("<!-- anvil-finding -->", "").split())
    if len(flat) <= COMMENT_CHARS:
        return flat
    return (flat[:COMMENT_CHARS - 1] + "… (cut: read the whole thread with "
            f"`gh api repos/{facts.repo}/pulls/{facts.number}/comments`)")


def threads_need(facts: PullFacts) -> Need | None:
    open_threads = facts.open_threads()
    if not open_threads:
        return None
    lines: list[str] = []
    for thread in open_threads:
        first = thread.comments[0] if thread.comments else None
        where = f"{thread.path}:{thread.line}" if thread.line else thread.path
        said = _said(first.body, facts) if first else ""
        lines.append(f"- {where} (thread {thread.id}): {said}")
    return Need("threads", (
        f"Your PR {facts.url} has {len(open_threads)} unresolved review "
        f"thread{'s' if len(open_threads) != 1 else ''} on {facts.head_sha[:7]}:\n"
        + "\n".join(lines) +
        f"\nFix each one, then reply on the thread with what you changed ({REPLY}) and resolve "
        f"it ({RESOLVE}). Run the tests, push, and run `anvil set self state=in-review`."))


def failing_checks(facts: PullFacts, policy: RepoPolicy) -> list[str]:
    return [c.name for c in facts.checks
            if c.name != REVIEW_CONTEXT and not c.green and not c.pending
            and (c.required or not tolerated(c.name, policy.tolerated_checks))]


def ci_need(facts: PullFacts, policy: RepoPolicy) -> Need | None:
    failing = [c for c in facts.checks if c.name in failing_checks(facts, policy)]
    if not failing:
        return None
    lines: list[str] = []
    for check in failing:
        how = (f"`gh run view {check.run_id} --log-failed -R {facts.repo} | tail -80`"
               if check.run_id else check.details_url or "the check's page")
        lines.append(f"- {check.name}: {check.state.lower()} ({how})")
    return Need("ci", (f"CI failed on your PR {facts.url} at {facts.head_sha[:7]}:\n"
                       + "\n".join(lines) + "\nRead the failure, fix it, run the tests, push."))


def rebase_need(facts: PullFacts) -> Need | None:
    if facts.merge_state not in BEHIND_STATES:
        return None
    what = "conflicts with" if facts.merge_state == "DIRTY" else "is behind"
    return Need("rebase", (
        f"Your PR {facts.url} {what} `{facts.base_ref}`. Run `git fetch origin {facts.base_ref}` "
        f"and `git rebase origin/{facts.base_ref}`, resolve conflicts in your own changes only, "
        "run the tests, and `git push --force-with-lease`."))


def changes_need(facts: PullFacts) -> Need | None:
    latest: dict[str, str] = {}
    bodies: dict[str, str] = {}
    for review in facts.reviews:
        if review.ours:
            continue
        if review.state in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[review.author] = review.state
            bodies[review.author] = review.body
    asked = [who for who, state in latest.items() if state == "CHANGES_REQUESTED"]
    if not asked:
        return None
    said = "\n".join(f"- {who}: {_clip(bodies[who])}" for who in asked)
    return Need("changes_requested", (
        f"Changes were requested on your PR {facts.url}:\n{said}\n"
        "Address them, push, and say what you changed in a PR comment."))


def body_needs(facts: PullFacts, policy: RepoPolicy) -> list[Need]:
    found: list[Need] = []
    if policy.require_spec and not SPEC_HEADING.search(facts.body):
        found.append(Need("spec", (
            f"Your PR {facts.url} has no `## Spec` block. Add one (Asked, Evidence, Decision, "
            f"Risks, Tests) with `gh pr edit {facts.url} --body-file <file>`.")))
    if policy.require_picture and policy.ui_paths and touches_ui(facts, policy.ui_paths) \
            and not PICTURE.search(facts.body):
        found.append(Need("picture", (
            f"Your PR {facts.url} changes UI but its body has no picture. Add a screenshot of "
            "the change to the body.")))
    return found


def needs(facts: PullFacts, policy: RepoPolicy, *, skip_ci: bool = False) -> list[Need]:
    if facts.state != "OPEN":
        return []
    found = [threads_need(facts), None if skip_ci else ci_need(facts, policy),
             rebase_need(facts), changes_need(facts)]
    return [n for n in found if n is not None] + body_needs(facts, policy)
