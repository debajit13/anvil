from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
import traceback
from collections.abc import Callable

from anvil.core import config as configuration
from anvil.core import jsonish, paths
from anvil.core.jsonish import Obj
from anvil.runtime import guard

MAX_PAYLOAD = 16_000
DROPPED_KEYS = ("tool_response", "scratchpad_dir")
BUSY_TIMEOUT_S = 2.0
GIT_TIMEOUT_S = 2.0


def stamp_now() -> str:
    now = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now % 1 * 1000):03d}Z"


def trim(payload: Obj) -> Obj:
    kept = {k: v for k, v in payload.items() if k not in DROPPED_KEYS}
    if len(json.dumps(kept)) > MAX_PAYLOAD and "tool_input" in kept:
        kept["tool_input"] = {"_truncated": len(json.dumps(kept["tool_input"]))}
    return kept


def record(event: str, raw: str) -> Obj:
    payload = jsonish.loads_obj(raw) if raw.strip() else {}
    if payload is None:
        raise ValueError("hook payload is not a JSON object")
    body = trim(payload)
    conn = sqlite3.connect(paths.db_path(), timeout=BUSY_TIMEOUT_S)
    try:
        conn.execute("INSERT INTO hook_events (session_id, event, payload, at) "
                     "VALUES (?, ?, ?, ?)",
                     (jsonish.text(body, "session_id"), event, json.dumps(body), stamp_now()))
        conn.commit()
    finally:
        conn.close()
    return payload


def seat_branches(session_id: str) -> tuple[str | None, str | None]:
    own, base, _ = seat_facts(session_id)
    return own, base


def seat_facts(session_id: str) -> tuple[str | None, str | None, str | None]:
    conn = sqlite3.connect(paths.db_path(), timeout=BUSY_TIMEOUT_S)
    try:
        row = conn.execute("SELECT branch, base, pr_url FROM seats WHERE uuid = ?",
                           (session_id,)).fetchone()
    finally:
        conn.close()
    return (row[0], row[1], row[2]) if row else (None, None, None)


def fleet_open_prs() -> tuple[int, int]:
    conn = sqlite3.connect(paths.db_path(), timeout=BUSY_TIMEOUT_S)
    try:
        row = conn.execute("SELECT COUNT(DISTINCT pr_url) FROM seats WHERE pr_url IS NOT NULL "
                           "AND state IN ('pr-open', 'in-review') "
                           "AND live_status IS NOT 'gone'").fetchone()
    finally:
        conn.close()
    try:
        limit = configuration.load().config.wip.open_prs
    except configuration.ConfigError:
        limit = 0
    return int(row[0] if row else 0), limit


def current_branch_in(default_dir: str) -> Callable[[str | None], str | None]:
    def current(directory: str | None) -> str | None:
        where = directory or default_dir or None
        try:
            done = subprocess.run(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=where,
                                  capture_output=True, text=True, timeout=GIT_TIMEOUT_S,
                                  check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        name = done.stdout.strip()
        return name if done.returncode == 0 and name and name != "HEAD" else None

    return current


def guard_decision(payload: Obj) -> guard.Decision:
    if jsonish.text(payload, "tool_name") != "Bash":
        return guard.ALLOW
    command = jsonish.text(jsonish.obj(payload, "tool_input"), "command")
    if not guard.MIGHT_MATTER.search(command):
        return guard.ALLOW
    own, base, pr_url = seat_facts(jsonish.text(payload, "session_id"))
    facts = guard.Facts(own_branch=own, base=base,
                        current_branch=current_branch_in(jsonish.text(payload, "cwd")),
                        own_pr=pr_url, open_prs=fleet_open_prs)
    return guard.decide(command, facts)


def deny_document(reason: str) -> str:
    return json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                              "permissionDecision": "deny",
                                              "permissionDecisionReason": f"Anvil: {reason}"}})


def report_failure(event: str) -> None:
    try:
        directory = paths.logs_dir()
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / "hook-errors.log").open("a") as log:
            log.write(f"{stamp_now()} {event}\n{traceback.format_exc()}\n")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    event = args[0] if args else "unknown"
    try:
        payload = record(event, sys.stdin.read())
    except Exception:
        report_failure(event)
        return 0
    if event != "PreToolUse":
        return 0
    try:
        decision = guard_decision(payload)
    except Exception:
        report_failure(f"{event} guard")
        return 0
    if not decision.allow:
        sys.stdout.write(deny_document(decision.reason) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
