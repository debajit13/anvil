from __future__ import annotations

import os
import re
import shutil
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Literal

from anvil.core import clock, db, paths, proc
from anvil.core.config import Config
from anvil.fleet import accounts
from anvil.runtime import launch
from anvil.runtime.tmux import TMUX

Level = Literal["ok", "warn", "fail"]
TESTED_CLAUDE = "2.1.351"
SKIP_HISTORY = "CLAUDE_CODE_SKIP_PROMPT_HISTORY"
NEEDED_SCOPES = ("repo",)
SCOPES_LINE = re.compile(r"Token scopes:\s*(.*)")
VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
MAX_TURNS_OK = "Input must be provided"
HEARTBEAT_STALE_S = 900.0
TIMEOUT = 20.0

Runner = Callable[..., proc.Result]


@dataclass(frozen=True)
class Check:
    name: str
    level: Level
    detail: str
    fix: str = ""


@dataclass(frozen=True)
class Context:
    config: Config
    run: Runner = proc.run
    which: Callable[[str], str | None] = shutil.which
    environ: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    board_up: Callable[[int], bool] = lambda _port: False
    board_ours: Callable[[int], bool] = lambda _port: False
    now: Callable[[], datetime] = clock.utc_now


def _tool(ctx: Context, name: str, fix: str) -> Check:
    found = ctx.which(name)
    if found is None:
        return Check(name, "fail", "not found on PATH", fix)
    return Check(name, "ok", found)


def check_tools(ctx: Context) -> list[Check]:
    return [_tool(ctx, TMUX, f"brew install {TMUX}"), _tool(ctx, "git", "brew install git"),
            _tool(ctx, "gh", "brew install gh")]


def check_gh(ctx: Context) -> list[Check]:
    if ctx.which("gh") is None:
        return []
    result = ctx.run(["gh", "auth", "status", "--hostname", "github.com"], timeout=TIMEOUT)
    if not result.ok:
        return [Check("gh signed in", "fail", "gh is not signed in to github.com",
                      "gh auth login")]
    text = result.stdout + result.stderr
    match = SCOPES_LINE.search(text)
    scopes = set(re.findall(r"'([^']+)'", match[1])) if match else set[str]()
    found = [Check("gh signed in", "ok", "signed in to github.com")]
    missing = [s for s in NEEDED_SCOPES if s not in scopes]
    if match is None:
        found.append(Check("gh scopes", "warn", "could not read the token's scopes"))
    elif missing:
        found.append(Check("gh scopes", "fail", f"missing {', '.join(missing)}",
                           f"gh auth refresh -s {','.join(missing)}"))
    else:
        extra = "" if "read:org" in scopes else " (add read:org for organisation repos)"
        found.append(Check("gh scopes", "ok", ", ".join(sorted(scopes)) + extra))
    return found


def _version(text: str) -> tuple[int, int, int] | None:
    match = VERSION.search(text)
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def check_claude(ctx: Context) -> list[Check]:
    binary = ctx.config.runtime.claude_bin
    if ctx.which(binary) is None:
        return [Check("claude", "fail", f"{binary} not found on PATH",
                      "brew install --cask claude-code")]
    result = ctx.run([binary, "--version"], timeout=TIMEOUT)
    seen, tested = _version(result.stdout), _version(TESTED_CLAUDE)
    if seen is None:
        return [Check("claude", "fail", "claude --version printed no version")]
    shown = ".".join(map(str, seen))
    found: list[Check] = []
    if seen == tested:
        found.append(Check("claude", "ok", f"{shown}, the version Anvil was checked against"))
    elif tested is not None and seen[:2] == tested[:2]:
        found.append(Check("claude", "ok", f"{shown} (checked against {TESTED_CLAUDE})"))
    else:
        found.append(Check("claude", "warn", f"{shown}; Anvil was checked against "
                           f"{TESTED_CLAUDE}", "anvil selftest  # run the live check"))
    probe = ctx.run([binary, "-p", "--max-turns", "1"], timeout=TIMEOUT, stdin="")
    said = probe.stdout + probe.stderr
    if MAX_TURNS_OK in said:
        found.append(Check("--max-turns", "ok", "still accepted"))
    elif "unknown option" in said:
        found.append(Check("--max-turns", "fail", "claude no longer accepts --max-turns; the "
                           "review's turn cap is gone"))
    else:
        found.append(Check("--max-turns", "warn", "could not tell whether it is accepted"))
    return found


def check_launch_env(ctx: Context) -> list[Check]:
    unset = SKIP_HISTORY in launch.UNSET_ALWAYS
    if not unset:
        return [Check("launch environment", "fail", f"{SKIP_HISTORY} is not unset at launch; "
                      "workers would write no transcript")]
    note = " (set here, unset for every worker)" if ctx.environ.get(SKIP_HISTORY) else ""
    return [Check("launch environment", "ok", f"{SKIP_HISTORY} unset at launch{note}")]


def _open_existing() -> sqlite3.Connection | None:
    target = paths.db_path()
    if not target.exists():
        return None
    conn = sqlite3.connect(f"file:{target}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def check_db(conn: sqlite3.Connection | None) -> list[Check]:
    if conn is None:
        return [Check("database", "fail", f"no database at {paths.db_path()}",
                      "anvil db migrate")]
    try:
        waiting = db.pending(conn, db.bundled_migrations())
    except db.MigrationError as newer:
        return [Check("database", "fail", str(newer), "anvil update  # this code is older")]
    if waiting:
        return [Check("database", "fail", f"{len(waiting)} migrations not applied",
                      "anvil db migrate")]
    return [Check("database", "ok", f"migrated ({len(db.bundled_migrations())} migrations)")]


def check_heartbeats(conn: sqlite3.Connection | None, ctx: Context) -> list[Check]:
    if conn is None:
        return []
    rows = conn.execute("SELECT loop, at, ok, error FROM heartbeats").fetchall()
    if not rows:
        return [Check("anvild", "fail", "no loop has ever run", "anvil daemon install")]
    now = ctx.now()
    stale = [r["loop"] for r in rows
             if (now - clock.parse(r["at"])).total_seconds() > HEARTBEAT_STALE_S]
    failing = [f"{r['loop']} ({r['error']})" for r in rows if not r["ok"]]
    if stale:
        return [Check("anvild", "fail", f"loops silent for over 15 min: {', '.join(stale)}",
                      "anvil daemon status; anvil daemon start")]
    if failing:
        return [Check("anvild", "warn", "failing: " + "; ".join(failing), "anvil daemon logs")]
    return [Check("anvild", "ok", f"{len(rows)} loops beating")]


def check_profiles(conn: sqlite3.Connection | None, ctx: Context) -> list[Check]:
    if conn is None:
        return []
    found: list[Check] = []
    for profile in accounts.profiles(ctx.config.accounts):
        reading = accounts.latest(conn, profile.name)
        where = profile.config_dir or "~/.claude"
        name = f"profile {profile.name}"
        if reading is None:
            found.append(Check(name, "warn", "not read yet (anvild reads it within minutes)"))
        elif reading.state == "logged_out":
            found.append(Check(name, "warn", "logged out; workers go to the other profiles",
                               f"CLAUDE_CONFIG_DIR={where} claude  # then /login"))
        elif reading.state == "unreadable":
            found.append(Check(name, "warn", "its usage could not be read",
                               "anvil accounts read"))
        else:
            found.append(Check(name, "ok", f"signed in; week {reading.seven_day_pct or 0:.0f}%"))
    read = [c for c in found if "not read yet" not in c.detail]
    if read and not any(c.level == "ok" for c in read):
        found.append(Check("profiles", "fail", "no profile can take a worker",
                           "anvil accounts list"))
    return found


def check_web(ctx: Context) -> list[Check]:
    built = (paths.ui_dist() / "index.html").exists()
    found = [Check("board build", "ok" if built else "fail",
                   str(paths.ui_dist()) if built else "the board UI is not built",
                   "" if built else "cd ui && npm ci && npm run build")]
    if not ctx.config.web.enabled:
        return [*found, Check("board", "ok", "turned off in config [web]")]
    port = ctx.config.web.port
    if ctx.board_ours(port):
        return [*found, Check("board", "ok", f"answering on 127.0.0.1:{port}")]
    if ctx.board_up(port):
        return [*found, Check("board", "fail", f"127.0.0.1:{port} is another Anvil home's board",
                              "set [web] port to a free port for this home")]
    return [*found, Check("board", "fail", f"nothing on 127.0.0.1:{port}",
                          "anvil daemon start")]


def check_skill() -> list[Check]:
    link = paths.coordinator_dir() / ".claude" / "skills" / "anvil"
    if link.is_symlink() and link.resolve().is_dir():
        return [Check("coordinator skill", "ok", str(link.resolve()))]
    return [Check("coordinator skill", "warn", "not linked yet (anvil coord start links it)",
                  "anvil coord skill")]


def check_hooks() -> list[Check]:
    target = paths.coordinator_settings()
    if target.exists():
        return [Check("hook settings", "ok", str(target))]
    return [Check("hook settings", "warn", "written the first time a session starts")]


def run_all(ctx: Context) -> list[Check]:
    conn = _open_existing()
    try:
        groups: Sequence[list[Check]] = (
            check_tools(ctx), check_gh(ctx), check_claude(ctx), check_launch_env(ctx),
            check_db(conn), check_heartbeats(conn, ctx), check_profiles(conn, ctx),
            check_web(ctx), check_skill(), check_hooks())
    finally:
        if conn is not None:
            conn.close()
    return [c for group in groups for c in group]


def worst(checks: Sequence[Check]) -> Level:
    levels = {c.level for c in checks}
    return "fail" if "fail" in levels else "warn" if "warn" in levels else "ok"


def show(checks: Sequence[Check]) -> str:
    marks = {"ok": "✓", "warn": "!", "fail": "✗"}
    lines: list[str] = []
    for check in checks:
        lines.append(f"{marks[check.level]} {check.name:<20} {check.detail}")
        if check.fix and check.level != "ok":
            lines.append(f"  {'':<20} fix: {check.fix}")
    return "\n".join(lines)


def home_note(home: Path) -> str:
    return f"Anvil home {home}"
