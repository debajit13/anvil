from __future__ import annotations

import json
from pathlib import Path

import pytest

from anvil.github import facts as pr_facts
from anvil.merge.policy import Evidence, RepoPolicy, evaluate
from tests.pullfacts import HEAD, OLD, STATUS_ID, ci, pull, review, review_status, thread

FIXTURE = Path(__file__).parent / "fixtures" / "github" / "pr-facts-clean-unresolved-thread.json"
PASSED = Evidence(passed_status_ids=frozenset({STATUS_ID}))


DEFAULT_POLICY = RepoPolicy()


def unmet(facts: pr_facts.PullFacts, policy: RepoPolicy = DEFAULT_POLICY,
          evidence: Evidence = PASSED, **kwargs: str) -> tuple[str, ...]:
    return evaluate(facts, policy, evidence, **kwargs).unmet


def test_a_clean_reviewed_pull_request_is_mergeable() -> None:
    decision = evaluate(pull(), RepoPolicy(), PASSED)
    assert decision.mergeable
    assert decision.head == HEAD
    assert decision.strategy == "squash"


@pytest.mark.parametrize(("changes", "expected"), [
    ({"state": "MERGED"}, "pull request is merged"),
    ({"draft": True}, "pull request is a draft"),
    ({"checks": (ci(),)}, "claude review not on head"),
    ({"checks": (ci(), review_status("FAILURE"))}, "claude review is failure on head"),
    ({"checks": (ci(), review_status(status_id="SC_forged"))},
     "claude review status on head was not posted by anvild"),
    ({"checks": (ci("FAILURE"), review_status())}, "required check tests is failure"),
    ({"checks": (ci("PENDING"), review_status())}, "required check tests is pending"),
    ({"checks": (ci(), ci("FAILURE", required=False, name="lint"), review_status())},
     "check lint is failure"),
    ({"threads": (thread(),)}, "1 unresolved review thread"),
    ({"reviews": (review("CHANGES_REQUESTED"),)}, "changes requested by alice"),
    ({"merge_state": "BEHIND"}, "merge state is behind"),
    ({"merge_state": "DIRTY"}, "merge state is dirty"),
    ({"body": "Closes #3"}, "no ## Spec block in the body"),
    ({"labels": ("hold:owner",)}, "held by label hold:owner"),
])
def test_each_condition_is_reported(changes: dict[str, object], expected: str) -> None:
    assert expected in unmet(pull(**changes))


def test_a_head_that_moved_since_it_was_read_is_refused() -> None:
    assert unmet(pull(), expected_head=OLD) == (f"head moved: expected {OLD[:7]}, now {HEAD[:7]}",)


def test_a_hold_in_the_database_is_reported() -> None:
    evidence = Evidence(passed_status_ids=frozenset({STATUS_ID}), held="owner wants a look")
    assert unmet(pull(), evidence=evidence) == ("held: owner wants a look",)


def test_a_tolerated_failing_check_does_not_block() -> None:
    facts = pull(checks=(ci(), ci("FAILURE", required=False, name="GitGuardian"),
                         review_status()))
    assert unmet(facts, RepoPolicy(tolerated_checks=("Git*",))) == ()


def test_a_pending_optional_check_does_not_block() -> None:
    assert unmet(pull(checks=(ci(), ci("PENDING", required=False, name="slow"),
                              review_status()))) == ()


def test_resolved_threads_and_a_later_approval_do_not_block() -> None:
    facts = pull(threads=(thread(resolved=True),),
                 reviews=(review("CHANGES_REQUESTED"), review("APPROVED")))
    assert unmet(facts) == ()


def test_a_changed_ui_needs_a_picture() -> None:
    policy = RepoPolicy(ui_paths=("ui/*",))
    facts = pull(files=(("ui/App.tsx", 10, 2),))
    assert "UI changed but the body has no picture" in unmet(facts, policy)
    pictured = pull(files=(("ui/App.tsx", 10, 2),), body=pull().body + "\n![board](x.png)")
    assert unmet(pictured, policy) == ()


def test_class_claude_ignores_human_approval() -> None:
    assert unmet(pull(), RepoPolicy(merge_class="claude")) == ()


def test_class_human_needs_an_approval_from_someone_else_on_the_head() -> None:
    policy = RepoPolicy(merge_class="human")
    no_review = pull(checks=(ci(),))
    assert unmet(no_review, policy, Evidence()) == (
        "no approval on head from someone other than the author",)
    self_approved = pull(checks=(ci(),), reviews=(review("APPROVED", author="owner"),))
    assert unmet(self_approved, policy, Evidence()) != ()
    stale = pull(checks=(ci(),), reviews=(review("APPROVED", commit=OLD),))
    assert unmet(stale, policy, Evidence()) != ()
    carried = Evidence(approval_commits=frozenset({OLD}))
    assert unmet(stale, policy, carried) == ()
    assert unmet(pull(checks=(ci(),), reviews=(review("APPROVED"),)), policy, Evidence()) == ()


def test_class_both_needs_both() -> None:
    policy = RepoPolicy(merge_class="both")
    assert unmet(pull(), policy) == ("no approval on head from someone other than the author",)
    approved = pull(reviews=(review("APPROVED"),))
    assert unmet(approved, policy) == ()
    assert unmet(approved, policy, Evidence()) == (
        "claude review status on head was not posted by anvild",)


def test_class_never_is_never_mergeable() -> None:
    decision = evaluate(pull(), RepoPolicy(merge_class="never"), PASSED)
    assert not decision.mergeable
    assert decision.unmet[0] == "repo class is never: merge it by hand"


def test_the_recorded_spike_pull_request_is_blocked_by_its_thread_and_spec() -> None:
    data = json.loads(FIXTURE.read_text())
    facts = pr_facts.parse(data, pr_facts.parse_url(
        "https://github.com/debajit13/anvil-sandbox/pull/2"))
    found = unmet(facts, RepoPolicy(), Evidence())
    assert "1 unresolved review thread" in found
    assert "no ## Spec block in the body" in found
    assert "claude review status on head was not posted by anvild" in found
