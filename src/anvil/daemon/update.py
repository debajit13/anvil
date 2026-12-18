from __future__ import annotations

import os
import shlex
import shutil
import sqlite3
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Protocol

from anvil.core import clock, db, paths, proc
from anvil.runtime.tmux import TmuxLike

CANARY_S = 30.0
CANARY_POLL = 2.0
BUILD_TIMEOUT = 900.0
GIT_TIMEOUT = 120.0
KEEP_RELEASES = 3


class UpdateError(Exception):
    pass


class Restarter(Protocol):
    def restart(self, release: Path) -> None: ...


@dataclass(frozen=True)
class Probe:
    heartbeats_since: Callable[[datetime], tuple[set[str], set[str]]]
    board_up: Callable[[], bool]
    expected_loops: Callable[[], set[str]]


@dataclass
class Steps:
    run: Callable[..., proc.Result] = proc.run
    sleep: Callable[[float], None] = time.sleep
    monotonic: Callable[[], float] = time.monotonic
    say: Callable[[str], None] = print


@dataclass
class Report:
    old: str | None
    new: str
    outcome: str
    detail: list[str] = field(default_factory=list[str])


def current_sha() -> str | None:
    target = paths.current_release()
    return target.resolve().name if target.is_symlink() else None


def swap(release: Path) -> None:
    link = paths.current_release()
    link.parent.mkdir(parents=True, exist_ok=True)
    temporary = link.with_name(f".current-{os.getpid()}")
    if temporary.is_symlink() or temporary.exists():
        temporary.unlink()
    temporary.symlink_to(release, target_is_directory=True)
    temporary.replace(link)


def _ok(result: proc.Result, what: str) -> proc.Result:
    if not result.ok:
        tail = (result.stderr or result.stdout).strip().splitlines()[-5:]
        raise UpdateError(f"{what} failed: " + " / ".join(tail))
    return result


def resolve(source: str, ref: str, steps: Steps) -> str:
    remotes = steps.run(["git", "-C", source, "remote"], timeout=GIT_TIMEOUT)
    if "origin" in remotes.stdout.split():
        _ok(steps.run(["git", "-C", source, "fetch", "--quiet", "origin"], timeout=GIT_TIMEOUT),
            "git fetch")
    for name in (f"origin/{ref}", ref):
        found = steps.run(["git", "-C", source, "rev-parse", "--verify", "--quiet",
                           f"{name}^{{commit}}"], timeout=GIT_TIMEOUT)
        if found.ok and found.stdout.strip():
            return found.stdout.strip()
    raise UpdateError(f"no branch {ref} in {source}")


def build(source: str, sha: str, steps: Steps, *, tests: bool, ui: bool) -> Path:
    release = paths.releases_dir() / sha
    if (paths.release_bin(release) / "anvild").exists():
        steps.say(f"release {sha[:12]} already built")
        return release
    if release.exists():
        shutil.rmtree(release)
    release.parent.mkdir(parents=True, exist_ok=True)
    steps.say(f"building {sha[:12]} in {release}")
    _ok(steps.run(["git", "clone", "--quiet", "--no-checkout", source, str(release)],
                  timeout=GIT_TIMEOUT), "git clone")
    _ok(steps.run(["git", "-C", str(release), "checkout", "--quiet", "--detach", sha],
                  timeout=GIT_TIMEOUT), "git checkout")
    _ok(steps.run(["uv", "sync", "--frozen", "--quiet"], timeout=BUILD_TIMEOUT, cwd=release),
        "uv sync")
    if tests:
        steps.say("running the offline tests")
        _ok(steps.run(["uv", "run", "--frozen", "pytest", "-q", "-x"], timeout=BUILD_TIMEOUT,
                      cwd=release), "the tests")
    if ui and (release / "ui" / "package.json").exists():
        steps.say("building the board")
        _ok(steps.run(["npm", "ci", "--silent"], timeout=BUILD_TIMEOUT, cwd=release / "ui"),
            "npm ci")
        _ok(steps.run(["npm", "run", "build", "--silent"], timeout=BUILD_TIMEOUT,
                      cwd=release / "ui"), "the board build")
    return release


def backup_db(target: Path) -> Path | None:
    source = paths.db_path()
    if not source.exists():
        return None
    copy = target / f"anvil-{clock.stamp().replace(':', '')}.db"
    copy.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(source) as live, sqlite3.connect(copy) as saved:
        live.backup(saved)
    return copy


def restore_db(copy: Path) -> None:
    with sqlite3.connect(copy) as saved, sqlite3.connect(paths.db_path()) as live:
        saved.backup(live)


def migrations_in(release: Path) -> int:
    folder = release / "src" / "anvil" / "core" / "migrations"
    return len(list(folder.glob("[0-9][0-9][0-9][0-9]_*.sql")))


def applied_now() -> int:
    if not paths.db_path().exists():
        return 0
    with sqlite3.connect(paths.db_path()) as conn:
        return len(db.applied_versions(conn))


def canary(probe: Probe, since: datetime, steps: Steps, seconds: float = CANARY_S) -> list[str]:
    deadline = steps.monotonic() + seconds
    wanted = probe.expected_loops()
    problems: list[str] = []
    while steps.monotonic() < deadline:
        beating, failing = probe.heartbeats_since(since)
        problems = []
        if failing:
            problems.append(f"failing loops: {', '.join(sorted(failing))}")
        missing = wanted - beating
        if missing:
            problems.append(f"loops not beating yet: {', '.join(sorted(missing))}")
        if not probe.board_up():
            problems.append("the board does not answer")
        if failing:
            return problems
        steps.sleep(CANARY_POLL)
    return problems


def prune(keep: Sequence[Path]) -> None:
    folder = paths.releases_dir()
    if not folder.exists():
        return
    releases = sorted((p for p in folder.iterdir() if p.is_dir()),
                      key=lambda p: p.stat().st_mtime, reverse=True)
    kept = {k.resolve() for k in keep}
    for old in releases[KEEP_RELEASES:]:
        if old.resolve() not in kept:
            shutil.rmtree(old, ignore_errors=True)


def update(*, source: str, ref: str, restarter: Restarter, probe: Probe, steps: Steps,
           tests: bool = True, ui: bool = True, canary_s: float = CANARY_S,
           sha: str | None = None) -> Report:
    old = current_sha()
    new = sha or resolve(source, ref, steps)
    if new == old:
        return Report(old, new, "current", [f"already on {new[:12]}"])
    release = build(source, new, steps, tests=tests, ui=ui)
    previous = paths.releases_dir() / old if old else None
    copy = backup_db(paths.app_dir() / "backups")
    before = applied_now()
    started = clock.utc_now()
    try:
        swap(release)
        steps.say(f"switched to {new[:12]}; restarting anvild")
        restarter.restart(release)
        problems = canary(probe, started, steps, canary_s)
    except KeyboardInterrupt:
        problems = ["interrupted before the canary finished"]
    if not problems:
        prune([release, *([previous] if previous else [])])
        return Report(old, new, "updated", [f"canary passed for {canary_s:.0f}s"])
    return _roll_back(Report(old, new, "rolled_back", problems), previous=previous,
                      restarter=restarter, copy=copy, before=before, steps=steps)


def _roll_back(report: Report, *, previous: Path | None, restarter: Restarter,
               copy: Path | None, before: int, steps: Steps) -> Report:
    if previous is None or not previous.exists():
        report.outcome = "broken"
        report.detail.append("no previous release to go back to; fix forward")
        return report
    steps.say("the canary failed; going back to " + previous.name[:12])
    swap(previous)
    if applied_now() > before and copy is not None:
        restore_db(copy)
        report.detail.append(f"the new release migrated the database past what "
                             f"{previous.name[:12]} reads; restored the copy taken just before "
                             f"the update ({copy.name}); events from the canary are lost")
    restarter.restart(previous)
    return report


@dataclass(frozen=True)
class ServiceRestarter:
    stop: Callable[[], None]
    start: Callable[[], None]

    def restart(self, release: Path) -> None:
        self.stop()
        self.start()


@dataclass(frozen=True)
class TmuxRestarter:
    session: str
    sessions: TmuxLike

    def restart(self, release: Path) -> None:
        self.sessions.kill_session(self.session)
        passed = {paths.HOME_ENV: str(paths.anvil_home())}
        config = os.environ.get(paths.CONFIG_ENV)
        if config:
            passed[paths.CONFIG_ENV] = config
        prefix = " ".join(f"{key}={shlex.quote(value)}" for key, value in passed.items())
        binary = shlex.quote(str(paths.release_bin(release) / "anvild"))
        log = shlex.quote(str(paths.anvil_home() / "logs" / "anvild-console.log"))
        command = f"{prefix} {binary} run 2>&1 | tee -a {log}"
        _ok(self.sessions.new_session(self.session, command, 200, 50), "starting anvild")


def db_probe(board_up: Callable[[], bool]) -> Probe:
    def known() -> set[str]:
        if not paths.db_path().exists():
            return set()
        with sqlite3.connect(paths.db_path()) as conn:
            return {r[0] for r in conn.execute("SELECT loop FROM heartbeats")}

    def since(moment: datetime) -> tuple[set[str], set[str]]:
        stamp = clock.stamp(moment)
        with sqlite3.connect(paths.db_path()) as conn:
            rows = conn.execute("SELECT loop, ok FROM heartbeats WHERE at >= ?", (stamp,))
            found = rows.fetchall()
        return {r[0] for r in found if r[1]}, {r[0] for r in found if not r[1]}

    return Probe(since, board_up, known)
