from __future__ import annotations

import stat
from dataclasses import replace
from pathlib import Path

import pytest

from anvil.briefs import protocols
from anvil.briefs.document import BriefDocument
from anvil.briefs.rules import Finding
from anvil.core import paths
from anvil.core.config import WipConfig, WorkersConfig
from anvil.fleet import git, jobs, ledger, seats, spawn
from anvil.fleet.spawn import Request, SpawnError, SpawnRefused
from anvil.runtime.base import BootError, Session
from anvil.runtime.claude_tmux import TmuxClaudeRuntime
from anvil.runtime.launch import LaunchSpec
from tests.fakes.clock import FakeClock
from tests.fakes.tmux import FakePane
from tests.fleetworld import ISSUE, TASK, TICKET, World


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(tmp_path, monkeypatch)


def test_a_ticket_spawn_makes_a_worktree_a_job_and_a_full_dispatch(world: World) -> None:
    made = world.spawn(TICKET)
    seat = made.seat
    assert (seat.label, seat.ticket, seat.repo, seat.state) == ("sbx-1", "SBX-1", "sandbox",
                                                                "dispatched")
    assert seat.branch == "SBX-1-add-a-multiply-function-to-calc"
    tree = Path(seat.worktree or "")
    assert tree == paths.worktrees_dir() / "sandbox-SBX-1"
    assert git.current_branch(tree) == seat.branch
    assert seat.brief_verdict == "SPAWNABLE"
    assert (seat.profile, seat.role, seat.model) == ("feature", "mechanical",
                                                     world.config.models.mid)
    dispatch = made.brief_path.read_text()
    assert dispatch.startswith(f"Work in `{tree}`")
    for block in ("## Acceptance", "## Builds on", "## Base freshness", "## Pull request",
                  "not authorized to open a pull request", "## Repository conventions"):
        assert block in dispatch
    assert stat.S_IMODE(made.brief_path.stat().st_mode) == 0o444
    job = jobs.get_job(world.conn, seat.job_id or "")
    assert (job.ticket, job.status) == ("SBX-1", "active")
    leg = jobs.legs_of(world.conn, job.id)[0]
    assert (leg.worktree, leg.branch, leg.created_worktree) == (str(tree), seat.branch, True)
    assert jobs.running_attempt(world.conn, job.id).seat_uuid == seat.uuid  # type: ignore[union-attr]
    assert world.tmux.panes[seat.uuid].submitted == [protocols.dispatch_pointer(made.brief_path)]
    assert world.gh.writes()[-1][:3] == ["issue", "edit", "1"]


def test_a_free_text_task_in_a_directory(world: World) -> None:
    made = world.spawn(Request(label="w1", task=TASK, cwd=world.tmp))
    assert made.seat.workdir == str(world.tmp.resolve())
    assert protocols.NO_MERGE_LINE in made.brief_path.read_text()
    assert world.gh.writes() == []


@pytest.mark.parametrize(("request_", "reason"), [
    (Request(label="x", task="a", task_file=Path("f")), "not both"),
    (Request(label="x", profile="bug"), "--profile needs --ticket"),
    (Request(label="x", ticket="SBX-1", profile="bug", task="t"), "cannot be combined"),
    (Request(label="x", task="t", new_worktree=True, no_worktree=True), "cannot be combined"),
    (Request(label="x", task="t", new_worktree=True), "needs --repo"),
    (Request(label="x", task="t", cwd=Path("/"), no_worktree=True), "cannot be combined"),
    (Request(label="x", task="t", repo="elsewhere"), "not configured"),
    (Request(label="x", ticket="ME-1"), "no repository for prefix ME"),
    (Request(label="x"), "give a task"),
    (Request(task="t"), "give a label"),
    (Request(label="x", resume_job="nope"), "no active job"),
    (Request(label="x", fork="nope", task="t"), "no seat"),
    (Request(label="x", resume_job="a", fork="b"), "cannot be combined"),
])
def test_bad_flag_combinations_are_refused_at_plan(world: World, request_: Request,
                                                   reason: str) -> None:
    with pytest.raises(SpawnRefused, match=reason) as refused:
        world.spawn(request_)
    assert refused.value.step == "plan"
    world.assert_nothing_left()
    assert world.refusals()[0].startswith("plan:")


def test_a_ticket_with_an_active_job_is_held(world: World) -> None:
    jobs.create_job(world.conn, label="old", ticket="SBX-1", brief_sha="s", brief_path="/b")
    with pytest.raises(SpawnRefused, match="already has an active job") as refused:
        world.spawn(TICKET)
    assert refused.value.step == "hold"
    assert not paths.worktrees_dir().exists()


def test_a_ticket_with_a_live_seat_is_held(world: World) -> None:
    seats.create(world.conn, uuid="u0", label="other", workdir="/", model="m", effort="",
                 brief_path="/b", brief_sha="s", placement={"ticket": "SBX-1"})
    with pytest.raises(SpawnRefused, match="already has a live seat"):
        world.spawn(TICKET)


def test_a_ticket_with_an_open_pr_is_held_unless_forced(world: World) -> None:
    world.gh.on("pr", "list", reply=[{"url": "https://github.com/owner/sandbox/pull/9",
                                      "title": "[SBX-1] earlier", "headRefName": "x",
                                      "body": ""}])
    with pytest.raises(SpawnRefused, match="an open PR names SBX-1"):
        world.spawn(TICKET)
    world.assert_nothing_left()
    made = world.spawn(replace(TICKET, force="the old PR is abandoned"))
    assert made.seat.ticket == "SBX-1"
    assert any(e.kind == "spawn.forced" for e in ledger.recent(world.conn))


def test_the_wip_limit_refuses(world: World) -> None:
    job = jobs.create_job(world.conn, label="o", ticket=None, brief_sha="s", brief_path="/b")
    jobs.add_leg(world.conn, job.id, repo="sandbox", repo_path=None, branch="b", base="main",
                 worktree=None, created_worktree=False)
    jobs.set_leg(world.conn, job.id, 1, pr_url="https://github.com/owner/sandbox/pull/1")
    config = replace(world.config, wip=WipConfig(open_prs=1))
    with pytest.raises(SpawnRefused, match="WIP limit is 1") as refused:
        world.spawn(TICKET, config=config)
    assert refused.value.step == "capacity"


def test_the_seat_limit_refuses(world: World) -> None:
    config = replace(world.config, workers=WorkersConfig(max_live=1))
    world.spawn(Request(label="w1", task=TASK, cwd=world.tmp), config=config)
    with pytest.raises(SpawnRefused, match="1 live seats, the limit is 1"):
        world.spawn(TICKET, config=config)
    assert not paths.worktrees_dir().exists()


def test_a_lint_error_refuses_and_is_recorded(world: World) -> None:
    with pytest.raises(SpawnRefused, match="acceptance") as refused:
        world.spawn(Request(label="w1", task="Just do something.", cwd=world.tmp))
    assert refused.value.step == "brief"
    kinds = [e.kind for e in ledger.recent(world.conn)]
    assert kinds == [ledger.SPAWN_REFUSED, ledger.BRIEF_REJECTED]
    world.assert_nothing_left()


def test_a_merge_grant_is_never_papered_over(world: World) -> None:
    with pytest.raises(SpawnRefused, match="merge-contradiction"):
        world.spawn(Request(label="w1", task=TASK + "\nThen merge the PR.", cwd=world.tmp))


def test_an_override_dispatches_and_is_recorded(world: World) -> None:
    made = world.spawn(Request(label="w1", task="Just do something.", cwd=world.tmp,
                               allow_unlinted="a quick experiment"))
    assert made.seat.brief_override == "a quick experiment"
    assert made.seat.brief_verdict == "READ (lint error: acceptance)"
    assert ledger.recent(world.conn)[0].kind == ledger.BRIEF_OVERRIDDEN


def test_a_crashing_linter_refuses(world: World) -> None:
    def crash(_document: BriefDocument) -> list[Finding]:
        raise RuntimeError("bad regex")

    with pytest.raises(SpawnRefused, match="the linter crashed"):
        world.spawn(Request(label="w1", task=TASK, cwd=world.tmp), lint=crash)
    world.assert_nothing_left()


def test_a_generated_brief_without_acceptance_refuses(world: World) -> None:
    world.gh.on("issue", "view", reply={**ISSUE, "body": "Make calc better."})
    with pytest.raises(SpawnRefused, match="acceptance"):
        world.spawn(TICKET)
    world.assert_nothing_left()


def test_a_failed_boot_undoes_everything(world: World) -> None:
    def never_boots(found: FakePane) -> None:
        found.dialog = ["loading"]

    world.tmux.boot_screen = never_boots
    with pytest.raises(SpawnError, match="no prompt within"):
        world.spawn(TICKET)
    world.assert_nothing_left()
    assert world.refusals()[0].startswith("launch:")


def test_a_reading_profile_works_in_an_artifacts_dir(world: World) -> None:
    made = world.spawn(Request(profile="research", ticket="SBX-1", repo="sandbox"))
    assert made.seat.workdir == str(paths.artifacts_dir() / "sbx-1")
    assert made.seat.worktree is None
    dispatch = made.brief_path.read_text()
    assert "## Pull request" not in dispatch
    assert (made.seat.model, made.seat.effort) == (world.config.models.mid, "medium")


def test_resume_starts_a_new_attempt_on_the_same_job_and_worktree(world: World) -> None:
    first = world.spawn(TICKET)
    world.runtime.stop(first.seat.uuid)
    seats.update(world.conn, first.seat.uuid, {"live_status": "gone"}, actor="anvil")
    again = world.spawn(Request(resume_job="sbx-1"))
    assert again.seat.job_id == first.seat.job_id
    assert again.seat.worktree == first.seat.worktree
    attempts = jobs.attempts_of(world.conn, first.seat.job_id or "")
    assert [a.outcome for a in attempts] == ["superseded", "running"]
    assert "## Acceptance" in again.brief_path.read_text()


def test_resume_refuses_while_the_old_seat_is_live(world: World) -> None:
    world.spawn(TICKET)
    with pytest.raises(SpawnRefused, match="already has a live seat"):
        world.spawn(Request(resume_job="sbx-1", label="sbx-1b"))


class RecordingRuntime(TmuxClaudeRuntime):
    specs: list[LaunchSpec]

    def start(self, spec: LaunchSpec) -> Session:
        self.specs.append(spec)
        return super().start(spec)


def test_a_fork_resumes_the_source_under_a_new_id(world: World) -> None:
    source = world.spawn(Request(label="w1", task=TASK, cwd=world.tmp))
    recording = RecordingRuntime(tmux=world.tmux, conn=world.conn, launch_dir=paths.launch_dir(),
                                 clock=FakeClock(), boot_timeout=10)
    recording.specs = []
    made = world.spawn(Request(label="w1-fork", fork="w1", task="Try the other approach."),
                       runtime=recording)
    spec = recording.specs[0]
    assert (spec.fork_from, spec.uuid) == (source.seat.uuid, made.seat.uuid)
    assert spec.boot_timeout == world.config.runtime.fork_boot_timeout
    text = made.brief_path.read_text()
    assert text.startswith("You are a fork of the worker `w1`")
    assert made.seat.brief_override == "fork of w1"


def test_boot_answers_the_trust_dialog_for_the_launch_dir_only(world: World) -> None:
    keys: list[str] = []

    def trusting(found: FakePane, key: str) -> None:
        keys.append(key)
        if key == "Enter":
            found.dialog = None

    def shows_trust(found: FakePane) -> None:
        found.dialog = [" Accessing workspace:", f" {paths.launch_dir().resolve()}",
                        " Do you trust this folder?", " ❯ 1. No, exit", " Enter to confirm"]
        found.on_key = trusting

    world.tmux.boot_screen = shows_trust
    world.spawn(Request(label="w1", task=TASK, cwd=world.tmp))
    assert keys[:2] == ["Down", "Enter"]


def test_boot_refuses_a_trust_dialog_for_another_folder(world: World) -> None:
    def shows_foreign_trust(found: FakePane) -> None:
        found.dialog = [" Accessing workspace:", " /somewhere/else",
                        " Do you trust this folder?", " Enter to confirm"]

    world.tmux.boot_screen = shows_foreign_trust
    spec = LaunchSpec(uuid="u1", model="m", effort="", launch_dir=paths.launch_dir(),
                      settings_path=Path("/s.json"))
    with pytest.raises(BootError, match="unexpected folder"):
        world.runtime.start(spec)


def test_worker_env_points_at_this_home(world: World) -> None:
    env = spawn.worker_env(Path("/h"))
    assert env[paths.HOME_ENV] == "/h"
    assert env["PATH"].split(":")[0].endswith("bin")

