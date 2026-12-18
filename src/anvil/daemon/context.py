from __future__ import annotations

import sqlite3

from anvil.core.config import Config
from anvil.events import store as events
from anvil.fleet import cost

SOURCE = "context"
KIND = "coord.context"


def check(conn: sqlite3.Connection, config: Config) -> bool:
    found = cost.coordinator_context(conn)
    limit = config.coordinator.restart_tokens
    if found is None or found[1] < limit:
        return False
    uuid, tokens, _at = found
    told = conn.execute("SELECT 1 FROM events WHERE kind = ? AND key = ? LIMIT 1",
                        (KIND, uuid)).fetchone()
    if told is not None:
        return False
    events.add(conn, SOURCE, KIND, uuid,
               f"Your context is at {tokens:,} tokens (restart at {limit:,}). Finish this "
               "batch, write your notes and run `anvil coord restart --notes <file>`: the "
               "next coordinator starts fresh from the handoff and the same board.")
    return True
