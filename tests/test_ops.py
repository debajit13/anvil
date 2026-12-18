from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest

from anvil.cli import doctor
from anvil.core import clock, db, paths, proc
from anvil.core.config import Config
from anvil.daemon import main, supervisor, update
from anvil.fleet import accounts


def result(stdout: str = "", stderr: str = "", code: int = 0) -> proc.Result:
    return proc.Result(("x",), code, stdout, stderr, 0.1)


@dataclass
class FakeRun:
    replies: dict[str, proc.Result]
    seen: list[list[str]] = field(default_factory=list[list[str]])

    def __call__(self, argv: list[str], **_kwargs: object) -> proc.Result:
        self.seen.append(list(argv))
        for prefix, reply in self.replies.items():
            if " ".join(argv).startswith(prefix):
                return reply
        return result()


GOOD_GH = result(stdout="✓ Logged in to github.com\n  - Token scopes: 'gist', 'read:org', "
                        "'repo', 'workflow'\n")


def ctx(replies: dict[str, proc.Result], *, which: set[str] | None = None,
        up: bool = True) -> doctor.Context:
    tools = which if which is not None else {"tmux", "git", "gh", "claude"}
    base = {"gh auth status": GOOD_GH, "claude --version": result("2.1.351 (Claude Code)"),
            "claude -p --max-turns 1": result(stderr="Error: Input must be provided either")}
    return doctor.Context(Config(), run=FakeRun({**base, **replies}),
                          which=lambda name: f"/bin/{name}" if name in tools else None,
                          environ={}, board_up=lambda _port: up,
                          board_ours=lambda _port: up)


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ANVIL_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def named(checks: list[doctor.Check]) -> dict[str, doctor.Check]:
    return {c.name: c for c in checks}


def test_tools_gh_and_claude_all_green(home: Path) -> None:
    found = named(doctor.check_tools(ctx({})) + doctor.check_gh(ctx({}))
                  + doctor.check_claude(ctx({})))
    assert {c.level for c in found.values()} == {"ok"}
    assert found["--max-turns"].detail == "still accepted"


def test_a_missing_tool_and_a_missing_scope_name_their_fix(home: Path) -> None:
    gh = result(stdout="  - Token scopes: 'gist', 'read:org'\n")
    found = named(doctor.check_tools(ctx({}, which={"git", "gh", "claude"}))
                  + doctor.check_gh(ctx({"gh auth status": gh})))
    assert (found["tmux"].level, found["tmux"].fix) == ("fail", "brew install tmux")
    assert (found["gh scopes"].level, found["gh scopes"].fix) == ("fail",
                                                                   "gh auth refresh -s repo")


def test_gh_signed_out_and_a_dropped_max_turns_fail(home: Path) -> None:
    out = named(doctor.check_gh(ctx({"gh auth status": result(code=1)})))
    assert out["gh signed in"].fix == "gh auth login"
    dropped = ctx({"claude -p --max-turns 1": result(stderr="error: unknown option "
                                                            "'--max-turns'", code=1)})
    assert named(doctor.check_claude(dropped))["--max-turns"].level == "fail"


def test_a_newer_claude_minor_is_a_warning(home: Path) -> None:
    newer = ctx({"claude --version": result("2.3.0 (Claude Code)")})
    assert named(doctor.check_claude(newer))["claude"].level == "warn"


def test_database_and_profiles(home: Path) -> None:
    assert doctor.check_db(None)[0].fix == "anvil db migrate"
    conn = db.open_db()
    db.migrate(conn)
    assert doctor.check_db(conn)[0].level == "ok"
    accounts.record(conn, accounts.Reading("default", clock.stamp(), "logged_out", "probe"))
    found = named(doctor.check_profiles(conn, ctx({})))
    assert found["profile default"].level == "warn"
    assert found["profiles"].level == "fail"


def test_stale_heartbeats_fail(home: Path) -> None:
    conn = db.open_db()
    db.migrate(conn)
    conn.execute("INSERT INTO heartbeats (loop, at, ok, failures, ticks) VALUES "
                 "('sessions', '2026-01-01T00:00:00.000Z', 1, 0, 1)")
    assert doctor.check_heartbeats(conn, ctx({}))[0].level == "fail"


def test_worst_and_show() -> None:
    checks = [doctor.Check("a", "ok", "fine"), doctor.Check("b", "fail", "broken", "fix it")]
    assert doctor.worst(checks) == "fail"
    assert "fix: fix it" in doctor.show(checks)


def release(sha: str) -> Path:
    folder = paths.releases_dir() / sha
    (paths.release_bin(folder)).mkdir(parents=True)
    (paths.release_bin(folder) / "anvild").write_text("")
    return folder


@dataclass
class FakeRestarter:
    restarted: list[str] = field(default_factory=list[str])

    def restart(self, release: Path) -> None:
        self.restarted.append(release.name)


def probe(failing: set[str], *, migrate_to: int = 0) -> update.Probe:
    def since(_moment: datetime) -> tuple[set[str], set[str]]:
        if migrate_to:
            with sqlite3.connect(paths.db_path()) as conn:
                conn.execute("INSERT OR IGNORE INTO schema_migrations (version, name, "
                             "applied_at) VALUES (?, 'new', 'now')", (migrate_to,))
        return {"sessions", "board"} - failing, failing

    return update.Probe(since, lambda: True, lambda: {"sessions", "board"})


def steps() -> update.Steps:
    ticks = iter(range(0, 1000, 5))
    return update.Steps(sleep=lambda _s: None, monotonic=lambda: float(next(ticks)),
                        say=lambda _line: None)


def test_a_healthy_update_switches_and_stays(home: Path) -> None:
    release("aaa")
    release("bbb")
    update.swap(paths.releases_dir() / "aaa")
    restarter = FakeRestarter()
    report = update.update(source="/src", ref="main", sha="bbb", restarter=restarter,
                           probe=probe(set()), steps=steps(), canary_s=10)
    assert report.outcome == "updated"
    assert update.current_sha() == "bbb"
    assert restarter.restarted == ["bbb"]


def test_a_broken_loop_rolls_back_by_itself(home: Path) -> None:
    release("aaa")
    release("bbb")
    update.swap(paths.releases_dir() / "aaa")
    restarter = FakeRestarter()
    report = update.update(source="/src", ref="main", sha="bbb", restarter=restarter,
                           probe=probe({"board"}), steps=steps(), canary_s=10)
    assert report.outcome == "rolled_back"
    assert "failing loops: board" in report.detail[0]
    assert update.current_sha() == "aaa"
    assert restarter.restarted == ["bbb", "aaa"]


def test_a_rollback_restores_the_database_the_old_code_can_read(home: Path) -> None:
    conn = db.open_db()
    db.migrate(conn)
    known = len(db.applied_versions(conn))
    conn.close()
    release("aaa")
    release("bbb")
    update.swap(paths.releases_dir() / "aaa")
    report = update.update(source="/src", ref="main", sha="bbb", restarter=FakeRestarter(),
                           probe=probe({"board"}, migrate_to=999), steps=steps(), canary_s=10)
    assert any("restored the copy" in line for line in report.detail)
    with sqlite3.connect(paths.db_path()) as check:
        assert len(db.applied_versions(check)) == known


def test_the_same_release_is_already_current(home: Path) -> None:
    release("aaa")
    update.swap(paths.releases_dir() / "aaa")
    report = update.update(source="/src", ref="main", sha="aaa", restarter=FakeRestarter(),
                           probe=probe(set()), steps=steps())
    assert report.outcome == "current"


def test_a_board_from_another_home_is_named(home: Path) -> None:
    other = doctor.Context(Config(), run=FakeRun({}), which=lambda _n: None, environ={},
                           board_up=lambda _port: True, board_ours=lambda _port: False)
    board = named(doctor.check_web(other))["board"]
    assert (board.level, "another Anvil home" in board.detail) == ("fail", True)


def test_resolve_falls_back_to_a_local_branch(tmp_path: Path) -> None:
    source = tmp_path / "src"
    source.mkdir()
    steps_ = update.Steps(say=lambda _line: None)
    for argv in (["git", "init", "-q", "-b", "main"], ["git", "commit", "-q", "--allow-empty",
                                                       "-m", "one"]):
        proc.run(["git", "-C", str(source), "-c", "user.name=t", "-c", "user.email=t@t",
                  *argv[1:]], timeout=30)
    head = proc.run(["git", "-C", str(source), "rev-parse", "HEAD"], timeout=30).stdout.strip()
    assert update.resolve(str(source), "main", steps_) == head
    with pytest.raises(update.UpdateError):
        update.resolve(str(source), "nope", steps_)


def test_an_interrupted_canary_rolls_back(home: Path) -> None:
    release("aaa")
    release("bbb")
    update.swap(paths.releases_dir() / "aaa")
    restarter = FakeRestarter()

    def interrupted(_seconds: float) -> None:
        raise KeyboardInterrupt

    report = update.update(source="/src", ref="main", sha="bbb", restarter=restarter,
                           probe=probe(set()), steps=update.Steps(
                               sleep=interrupted, say=lambda _line: None), canary_s=10)
    assert (report.outcome, update.current_sha()) == ("rolled_back", "aaa")
    assert restarter.restarted == ["bbb", "aaa"]


def test_a_slow_loop_is_stale_later_than_a_fast_one() -> None:
    now = clock.utc_now()
    at = clock.stamp(now - timedelta(seconds=200))

    def beat(loop: str) -> supervisor.Heartbeat:
        return supervisor.Heartbeat(loop, at, True, None, 0, 1, at, 1)

    assert supervisor.is_stale(beat("sessions"), now)
    assert not supervisor.is_stale(beat("steward"), now)


def test_every_daemon_loop_has_a_known_interval() -> None:
    parts = main.Parts(sqlite3.connect(":memory:"), Config(), cast(Any, None), cast(Any, None))
    names = {loop.name for loop in main.build_loops(parts)}
    assert names <= set(supervisor.LOOP_INTERVALS)
