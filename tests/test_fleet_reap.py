from __future__ import annotations

from pathlib import Path

import pytest

from anvil.core import paths
from anvil.fleet import git, jobs, ledger, reap, seats
from anvil.fleet.spawn import Request
from anvil.runtime.base import Session
from anvil.runtime.claude_tmux import TmuxClaudeRuntime
from anvil.runtime.launch import LaunchSpec
from tests.fakes.clock import FakeClock
from tests.fleetworld import BRANCH, TASK, TICKET, World
from tests.gitrepo import commit_file
from tests.gitrepo import git as run_git

PR = "https://github.com/owner/sandbox/pull/5"


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    return World(tmp_path, monkeypatch)


def ticket_seat(world: World) -> seats.Seat:
    return world.spawn(TICKET).seat


def test_reaping_a_clean_worktree_removes_exactly_what_the_leg_registered(world: World) -> None:
    seat = ticket_seat(world)
    tree = Path(seat.worktree or "")
    done = reap.reap(world.reap_deps(), "sbx-1")
    assert not tree.exists()
    assert not git.branch_exists(world.clone, BRANCH)
    assert world.clone.exists()
    assert seats.find(world.conn, "sbx-1") is None
    assert world.tmux.session_names() == []
    job = jobs.get_job(world.conn, seat.job_id or "")
    assert job.status == "retired"
    assert [a.outcome for a in jobs.attempts_of(world.conn, job.id)] == ["reaped"]
    assert (paths.briefs_dir() / "archive" / f"{seat.uuid}.md").exists()
    assert not (paths.briefs_dir() / f"{seat.uuid}.md").exists()
    assert str(tree) in done.removed
    assert ledger.recent(world.conn)[0].kind == ledger.SEAT_REAPED
    assert "--remove-label" in world.gh.writes()[-1]


def test_a_dirty_worktree_is_refused_and_nothing_is_touched(world: World) -> None:
    seat = ticket_seat(world)
    tree = Path(seat.worktree or "")
    (tree / "calc.py").write_text("half done")
    with pytest.raises(reap.ReapError, match=r"uncommitted changes .*; nothing was touched"):
        reap.reap(world.reap_deps(), "sbx-1")
    assert tree.exists()
    assert git.branch_exists(world.clone, BRANCH)
    assert seats.find(world.conn, "sbx-1") is not None
    assert world.tmux.session_names() == [seat.uuid]


def test_unpushed_commits_are_refused_then_reaped_once_pushed(world: World) -> None:
    seat = ticket_seat(world)
    tree = Path(seat.worktree or "")
    commit_file(tree, "calc.py", "def multiply(a, b):\n    return a * b\n", "[SBX-1] multiply")
    with pytest.raises(reap.ReapError, match="1 commit"):
        reap.reap(world.reap_deps(), "sbx-1")
    run_git(tree, "push", "-q", "-u", "origin", BRANCH)
    reap.reap(world.reap_deps(), "sbx-1")
    assert not tree.exists()


def test_python_caches_left_in_the_worktree_do_not_block_a_reap(world: World) -> None:
    seat = ticket_seat(world)
    tree = Path(seat.worktree or "")
    (tree / "__pycache__").mkdir()
    (tree / "__pycache__" / "calc.cpython-312.pyc").write_bytes(b"\0")
    (tree / ".pytest_cache").mkdir()
    (tree / ".pytest_cache" / "README.md").write_text("cache")
    reap.reap(world.reap_deps(), "sbx-1")
    assert not tree.exists()


def test_a_squash_merged_leg_is_reaped_although_its_commits_are_not_on_the_base(
        world: World) -> None:
    seat = ticket_seat(world)
    tree = Path(seat.worktree or "")
    commit_file(tree, "calc.py", "def multiply(a, b):\n    return a * b\n", "[SBX-1] multiply")
    jobs.set_leg(world.conn, seat.job_id or "", 1, pr_url=PR)
    world.gh.on("pr", "view", reply={"state": "MERGED"})
    reap.reap(world.reap_deps(), "sbx-1")
    assert not tree.exists()


def test_an_open_pr_is_refused_unless_forced(world: World) -> None:
    seat = ticket_seat(world)
    jobs.set_leg(world.conn, seat.job_id or "", 1, pr_url=PR)
    world.gh.on("pr", "view", reply={"state": "OPEN"})
    with pytest.raises(reap.ReapError, match="still open"):
        reap.reap(world.reap_deps(), "sbx-1")
    reap.reap(world.reap_deps(), "sbx-1", force=True)
    assert seats.find(world.conn, "sbx-1") is None


def test_reap_merged_takes_only_seats_whose_prs_all_merged(world: World) -> None:
    seat = ticket_seat(world)
    other = world.spawn(Request(label="w2", task=TASK, cwd=world.tmp)).seat
    jobs.set_leg(world.conn, seat.job_id or "", 1, pr_url=PR)
    world.gh.on("pr", "view", reply={"state": "MERGED"})
    done = reap.reap_merged(world.reap_deps())
    assert [r.label for r in done] == ["sbx-1"]
    assert jobs.legs_of(world.conn, seat.job_id or "")[0].status == "merged"
    assert seats.find(world.conn, other.label) is not None


def test_a_directory_anvil_did_not_create_is_never_removed(world: World) -> None:
    seat = world.spawn(Request(label="w1", task=TASK, cwd=world.tmp)).seat
    reap.reap(world.reap_deps(), "w1")
    assert Path(seat.workdir or "").exists()


def test_kill_keeps_the_checkout_and_the_job(world: World) -> None:
    seat = ticket_seat(world)
    stopped = reap.kill(world.reap_deps(), "sbx-1")
    assert (stopped.paused, stopped.live_status) == (1, "gone")
    assert Path(seat.worktree or "").exists()
    assert jobs.get_job(world.conn, seat.job_id or "").status == "active"
    assert world.tmux.session_names() == []


class Recording(TmuxClaudeRuntime):
    specs: list[LaunchSpec]

    def start(self, spec: LaunchSpec) -> Session:
        self.specs.append(spec)
        return super().start(spec)


def recording(world: World) -> Recording:
    runtime = Recording(tmux=world.tmux, conn=world.conn, launch_dir=paths.launch_dir(),
                        clock=FakeClock(), boot_timeout=10)
    runtime.specs = []
    return runtime


def give_transcript(runtime: TmuxClaudeRuntime, uuid: str) -> None:
    path = runtime.transcript_path(uuid)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}\n")


def test_reconcile_classifies_every_seat(world: World, monkeypatch: pytest.MonkeyPatch,
                                         tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    alive = world.spawn(Request(label="alive", task=TASK, cwd=world.tmp)).seat
    lost = world.spawn(Request(label="lost", task=TASK, cwd=world.tmp)).seat
    gone = world.spawn(Request(label="gone", task=TASK, cwd=world.tmp)).seat
    stopped = world.spawn(Request(label="stopped", task=TASK, cwd=world.tmp)).seat
    give_transcript(world.runtime, lost.uuid)
    world.tmux.kill_session(lost.uuid)
    world.tmux.kill_session(gone.uuid)
    give_transcript(world.runtime, stopped.uuid)
    reap.kill(world.reap_deps(), stopped.label)
    world.tmux.new_session("0f0f0f0f-0000-4000-8000-000000000000", "claude", 10, 10)
    result = reap.reconcile(world.reap_deps())
    kinds = {c.seat.label: c.kind for c in result.classified}
    assert kinds == {"alive": "alive", "lost": "resumable", "gone": "gone",
                     "stopped": "resumable"}
    assert result.orphans == ("0f0f0f0f-0000-4000-8000-000000000000",)
    assert result.applied == ()
    assert alive.uuid in world.tmux.session_names()


def test_reconcile_apply_resumes_with_context_and_drops_the_gone(
        world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    lost = ticket_seat(world)
    gone = world.spawn(Request(label="gone", task=TASK, cwd=world.tmp)).seat
    give_transcript(world.runtime, lost.uuid)
    world.tmux.kill_session(lost.uuid)
    world.tmux.kill_session(gone.uuid)
    runtime = recording(world)
    result = reap.reconcile(world.reap_deps(runtime=runtime), apply=True)
    assert set(result.applied) == {"resumed sbx-1", "dropped gone"}
    spec = runtime.specs[0]
    assert (spec.uuid, spec.resume, spec.model) == (lost.uuid, True, lost.model)
    assert lost.uuid in world.tmux.session_names()
    assert world.tmux.panes[lost.uuid].submitted == [reap.RESUMED_NOTE]
    assert seats.find(world.conn, "gone") is None
    attempt = jobs.attempt_for_seat(world.conn, lost.uuid)
    assert attempt is not None
    assert attempt.outcome == "running"


def test_a_finished_seat_is_resumable_so_it_can_take_review(
        world: World, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    seat = world.spawn(Request(label="w1", task=TASK, cwd=world.tmp)).seat
    seats.update(world.conn, seat.uuid, {"completed_at": "2026-12-17T00:00:00.000Z"},
                 actor="anvil")
    give_transcript(world.runtime, seat.uuid)
    world.tmux.kill_session(seat.uuid)
    result = reap.reconcile(world.reap_deps(), apply=True)
    assert [c.kind for c in result.classified] == ["resumable"]
    assert result.applied == ("resumed w1",)


def test_apply_leaves_a_killed_seat_stopped(world: World, monkeypatch: pytest.MonkeyPatch,
                                            tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    seat = world.spawn(Request(label="w1", task=TASK, cwd=world.tmp)).seat
    give_transcript(world.runtime, seat.uuid)
    reap.kill(world.reap_deps(), "w1")
    result = reap.reconcile(world.reap_deps(), apply=True)
    assert [c.kind for c in result.classified] == ["resumable"]
    assert result.applied == ()
    assert world.tmux.session_names() == []
