from __future__ import annotations

import json
import sqlite3
import sys
import time
import traceback

from anvil.core import jsonish, paths
from anvil.core.jsonish import Obj

MAX_PAYLOAD = 16_000
DROPPED_KEYS = ("tool_response", "scratchpad_dir")
BUSY_TIMEOUT_S = 2.0


def stamp_now() -> str:
    now = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + f".{int(now % 1 * 1000):03d}Z"


def trim(payload: Obj) -> Obj:
    kept = {k: v for k, v in payload.items() if k not in DROPPED_KEYS}
    if len(json.dumps(kept)) > MAX_PAYLOAD and "tool_input" in kept:
        kept["tool_input"] = {"_truncated": len(json.dumps(kept["tool_input"]))}
    return kept


def record(event: str, raw: str) -> None:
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
        record(event, sys.stdin.read())
    except Exception:
        report_failure(event)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
