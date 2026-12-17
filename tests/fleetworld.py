from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from anvil.core import db, paths
from anvil.core.config import Config, IssuesConfig, RepoConfig
from anvil.fleet import git, ledger, reap, seats, spawn
from anvil.fleet.spawn import Deps, Request
from anvil.runtime.claude_tmux import TmuxClaudeRuntime
from tests.fakes.clock import FakeClock
from tests.fakes.gh import FakeGh
from tests.fakes.tmux import FakeTmux
from tests.gitrepo import make_clone

ISSUE = {
    "title": "Add a multiply function to calc",
    "body": "`calc.py` has `add`.\n\n## Acceptance\n- [ ] `calc.multiply(a, b)` works\n"
            "- [ ] it has a test\n",
    "labels": [{"name": "points:2"}], "comments": [], "assignees": [], "state": "OPEN",
    "url": "https://github.com/owner/sandbox/issues/1",
}
TASK = "# Write hello\n\n## Acceptance\n- [ ] hello.txt exists\n"


class World:
    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
        self.tmp = tmp_path
        self.clone = make_clone(tmp_path / "repo")
        self.conn = db.open_db()
        db.migrate(self.conn)
        self.tmux = FakeTmux()
        self.gh = FakeGh()
        self.gh.on("issue", "view", reply=ISSUE)
        self.gh.on("pr", "list", reply=[])
        self.gh.on("issue", "list", reply=[])
        self.config = Config(
            repos={"sandbox": RepoConfig(path=str(self.clone), github="owner/sandbox",
                                         conventions=["pytest"])},
            issues=IssuesConfig(prefixes={"SBX": "owner/sandbox"}))
        self.runtime = TmuxClaudeRuntime(tmux=self.tmux, conn=self.conn,
                                         launch_dir=paths.launch_dir(), clock=FakeClock(),
                                         boot_timeout=10)

    def deps(self, **overrides: object) -> Deps:
        base = Deps(conn=self.conn, runtime=self.runtime, config=self.config, gh=self.gh)
        return replace(base, **overrides)  # type: ignore[arg-type]

    def spawn(self, request: Request, **overrides: object) -> spawn.Spawned:
        return spawn.spawn(self.deps(**overrides), request)

    def reap_deps(self, **overrides: object) -> reap.Deps:
        base = reap.Deps(conn=self.conn, runtime=self.runtime, config=self.config, gh=self.gh)
        return replace(base, **overrides)  # type: ignore[arg-type]

    def assert_nothing_left(self) -> None:
        assert seats.all_seats(self.conn) == []
        assert self.conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        briefs = paths.briefs_dir()
        assert not briefs.exists() or list(briefs.iterdir()) == []
        trees = paths.worktrees_dir()
        assert not trees.exists() or list(trees.iterdir()) == []
        assert self.tmux.session_names() == []
        assert not git.branch_exists(self.clone, "SBX-1-add-a-multiply-function-to-calc")

    def refusals(self) -> list[str]:
        return [e.detail or "" for e in ledger.recent(self.conn) if e.kind == ledger.SPAWN_REFUSED]


TICKET = Request(profile="feature", ticket="SBX-1", repo="sandbox", new_worktree=True)
BRANCH = "SBX-1-add-a-multiply-function-to-calc"
