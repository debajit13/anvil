from __future__ import annotations

import pytest

from anvil.runtime.guard import Facts, decide, segments

OWN = "SBX-1-add-multiply"


def facts(current: str | None = OWN, base: str | None = "main") -> Facts:
    return Facts(own_branch=OWN, base=base, current_branch=lambda _directory: current)


@pytest.mark.parametrize("command", [
    "gh pr merge 5",
    "gh pr merge --squash https://github.com/o/r/pull/5",
    "cd /w && gh pr merge 5 --auto",
    "GH_PAGER= gh pr merge 5",
    "git push origin main",
    "git push origin HEAD:main",
    "git push origin +main",
    "git push origin :main",
    "git push --all",
    "git push --mirror origin",
    "git push --force origin other-branch",
    "git push -f origin other-branch",
    "git push origin +other-branch",
    "git -C /w push --force-with-lease origin other",
    "true; git push origin main",
    "echo $(git push origin main)",
    'bash -c "gh pr merge 4 --squash"',
    "sh -c 'git push origin HEAD:main'",
    'zsh -lc "cd /w && git push --force origin main"',
    'bash -c "git push origin main; echo done"',
    'eval "gh pr merge 4"',
    "/bin/sh -c 'gh pr merge 4'",
    "gh api -X PUT repos/o/r/pulls/4/merge -f merge_method=squash",
    "gh api graphql -f query='mutation{mergePullRequest(input:{pullRequestId:\"x\"}){id}}'",
    "gh api graphql -f query='mutation{enablePullRequestAutoMerge(input:{}){id}}'",
    "anvil merge https://github.com/o/r/pull/4",
    "anvil merge on",
    "anvil pr unhold https://github.com/o/r/pull/4",
    "anvil review run 3",
    "anvil review queue https://github.com/o/r/pull/4 --force",
    "gh api -X POST repos/o/r/statuses/abc -f state=success -f context=anvil/claude-review",
    "gh api repos/o/r/statuses/abc -f state=success",
    "gh api --method PUT repos/o/r/pulls/1/reviews/2/dismissals -f message=x",
    "git push --force origin other-branch 2>&1",
    "git push origin main > /dev/null",
    "anvil heavy run -- gh pr merge 5",
    "anvil heavy run --wait 60 -- git push origin main",
    "anvil heavy run --timeout 600 gh pr merge 5",
    "anvil heavy run -- anvil merge https://github.com/o/r/pull/4",
])
def test_refused(command: str) -> None:
    decision = decide(command, facts())
    assert not decision.allow
    assert decision.reason


@pytest.mark.parametrize("command", [
    "git push",
    "git push -u origin SBX-1-add-multiply",
    "git push origin HEAD",
    "git push --force-with-lease origin SBX-1-add-multiply",
    "git push -f",
    "git status && git log --oneline -5",
    "gh pr view 5 --json state",
    "gh pr create --title x --body y",
    "gh api repos/o/r/statuses/abc",
    "gh api repos/o/r/pulls/1",
    "echo 'gh pr merge is not allowed'",
    "grep -r 'git push origin main' docs/",
    "python -m pytest tests/",
    'bash -c "git push -u origin SBX-1-add-multiply"',
    "sh -c 'echo gh pr merge is refused'",
    "anvil merge --check https://github.com/o/r/pull/4",
    "anvil merge status",
    "anvil pr status",
    "anvil set self state=pr-open pr_url=https://github.com/o/r/pull/4",
    "gh api repos/o/r/pulls/4/merge",
    "git push --force-with-lease origin SBX-1-add-multiply 2>&1",
    "git push --force-with-lease origin SBX-1-add-multiply 2>&1 | tail -3",
    "git push -f origin SBX-1-add-multiply > /tmp/push.log 2>/dev/null",
    "git push origin SBX-1-add-multiply &>/dev/null",
])
def test_allowed(command: str) -> None:
    assert decide(command, facts()).allow


def test_a_bare_push_while_on_the_default_branch_is_refused() -> None:
    decision = decide("git push", facts(current="main"))
    assert not decision.allow
    assert "default branch `main`" in decision.reason


def test_without_a_known_base_main_and_master_are_both_protected() -> None:
    assert not decide("git push origin master", facts(base=None)).allow
    assert not decide("git push origin main", facts(base=None)).allow
    assert decide("git push origin develop", facts(base=None)).allow


def test_a_worker_with_no_branch_of_its_own_cannot_force_push() -> None:
    no_branch = Facts(own_branch=None, base="main", current_branch=lambda _d: "scratch")
    assert not decide("git push --force", no_branch).allow


def test_segments_strip_assignments_and_prefixes() -> None:
    assert segments("FOO=1 sudo git push origin x && ls -la") == [
        ["git", "push", "origin", "x"], ["ls", "-la"]]


def test_a_worker_with_an_open_pr_cannot_open_another() -> None:
    mine = Facts(own_branch=OWN, base="main", current_branch=lambda _d: OWN,
                 own_pr="https://github.com/o/r/pull/4")
    decision = decide("gh pr create --title x --body y", mine)
    assert not decision.allow
    assert "pull/4" in decision.reason


def test_the_fleet_pr_limit_refuses_a_new_pr() -> None:
    full = Facts(own_branch=OWN, base="main", current_branch=lambda _d: OWN,
                 open_prs=lambda: (8, 8))
    assert "limit is 8" in decide("gh pr create --fill", full).reason
    room = Facts(own_branch=OWN, base="main", current_branch=lambda _d: OWN,
                 open_prs=lambda: (7, 8))
    assert decide("gh pr create --fill", room).allow


@pytest.mark.parametrize("command", [
    "anvil heavy run -- python3 -m pytest -q",
    "anvil heavy run --wait 60 -- make test",
    "anvil heavy run -- git push origin SBX-1-add-multiply",
    "anvil heavy status",
])
def test_heavy_runs_of_ordinary_commands_pass(command: str) -> None:
    assert decide(command, facts()).allow
