from __future__ import annotations

import argparse
import json
import sqlite3
import statistics
from collections import Counter
from datetime import timedelta
from pathlib import Path

from anvil.core import clock, db, durations, paths
from anvil.core import config as configuration
from anvil.fleet import accounts, cost
from anvil.runtime.transcript import Usage, project_key, usage_of


def is_turn_start(record: dict[str, object]) -> bool:
    if record.get("type") != "user" or record.get("isSidechain"):
        return False
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        return True
    if isinstance(content, list):
        return any(isinstance(b, dict) and b.get("type") != "tool_result" for b in content)
    return False


def turns_of(path: Path, since: str) -> list[Usage]:
    turns: list[Usage] = []
    current: Usage | None = None
    last_context = Usage()
    for line in path.read_text(errors="replace").splitlines():
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or str(record.get("timestamp", "")) < since:
            continue
        if is_turn_start(record):
            if current is not None:
                turns.append(Usage(0, 0, last_context.context, current.output))
            current = Usage()
        elif record.get("type") == "assistant" and current is not None:
            usage = usage_of(record.get("message", {}).get("usage", {}))
            current = current.plus(Usage(0, 0, 0, usage.output))
            if usage.context:
                last_context = usage
    if current is not None:
        turns.append(Usage(0, 0, last_context.context, current.output))
    return turns


def coordinator_transcripts(conn: sqlite3.Connection, config: configuration.Config,
                            since: str) -> list[Path]:
    key = project_key(paths.coordinator_dir())
    found: list[Path] = []
    for row in conn.execute("SELECT uuid, account FROM coordinators WHERE retired_at IS NULL "
                            "OR retired_at >= ?", (since,)):
        profile = accounts.profile_named(config.accounts, row["account"] or accounts.DEFAULT) \
            if (row["account"] or accounts.DEFAULT) in config.accounts.profiles else None
        base = Path(profile.config_dir) if profile and profile.config_dir \
            else Path.home() / ".claude"
        candidate = base / "projects" / key / f"{row['uuid']}.jsonl"
        if candidate.exists():
            found.append(candidate)
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="a day of Anvil, measured")
    parser.add_argument("--since", default="24h")
    args = parser.parse_args()
    window: timedelta = durations.parse(args.since)
    since_at = clock.utc_now() - window
    since = clock.stamp(since_at)
    config = configuration.load().config
    conn = db.open_db()
    db.migrate(conn)
    turns: list[Usage] = []
    for path in coordinator_transcripts(conn, config, since):
        turns += turns_of(path, since)
    verdicts = Counter(r["verdict"] for r in conn.execute(
        "SELECT verdict FROM events WHERE ts >= ?", (since,)))
    digest_runs = Counter(r["outcome"] for r in conn.execute(
        "SELECT outcome FROM digest_runs WHERE at >= ?", (since,)))
    spend = cost.spend_since(conn, since_at)
    conn.close()
    print(f"since {since}")
    print(f"coordinator turns     {len(turns)}")
    if turns:
        contexts = [t.cache_read for t in turns]
        outputs = [t.output for t in turns]
        print(f"context per turn      median {statistics.median(contexts):,.0f}, "
              f"max {max(contexts):,} tokens")
        print(f"output per turn       median {statistics.median(outputs):,.0f} tokens")
    print("events by verdict     " + ", ".join(f"{v} {n}" for v, n in sorted(verdicts.items())))
    print("digest runs           " + (", ".join(f"{o} {n}" for o, n in sorted(
        digest_runs.items())) or "none"))
    per_pr = f"${spend.per_merged_pr:.2f}" if spend.per_merged_pr else "—"
    print(f"spend                 ${spend.total:.2f} (workers ${spend.workers:.2f}, coordinator "
          f"${spend.coordinator:.2f}, reviews ${spend.reviews:.2f}, digest ${spend.digest:.2f})")
    print(f"worker cost per PR    {per_pr} over {spend.merged_prs} merged PRs")


if __name__ == "__main__":
    main()
