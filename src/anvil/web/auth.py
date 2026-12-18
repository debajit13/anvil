from __future__ import annotations

import hmac
import secrets
import sqlite3
from datetime import timedelta

from anvil.core import clock, db, io, paths

COOKIE = "anvil_board"
LINK_LIFETIME = timedelta(minutes=10)
TOKEN_FILE = "token"


def token() -> str:
    path = paths.web_dir() / TOKEN_FILE
    try:
        existing = path.read_text().strip()
    except OSError:
        existing = ""
    if existing:
        return existing
    made = secrets.token_urlsafe(32)
    io.atomic_write(path, made + "\n", mode=0o600)
    return made


def valid_token(given: str | None) -> bool:
    return bool(given) and hmac.compare_digest(given or "", token())


def new_link(conn: sqlite3.Connection) -> str:
    code = secrets.token_urlsafe(18)
    with db.transaction(conn):
        conn.execute("INSERT INTO web_links (code, expires_at) VALUES (?, ?)",
                     (code, clock.stamp(clock.utc_now() + LINK_LIFETIME)))
    return code


def redeem(conn: sqlite3.Connection, code: str) -> bool:
    now = clock.stamp()
    with db.transaction(conn):
        cursor = conn.execute("UPDATE web_links SET used_at = ? WHERE code = ? "
                              "AND used_at IS NULL AND expires_at > ?", (now, code, now))
    return cursor.rowcount == 1


def allowed_hosts(port: int) -> frozenset[str]:
    return frozenset({f"127.0.0.1:{port}", f"localhost:{port}"})


def host_ok(host: str | None, port: int) -> bool:
    return (host or "").lower() in allowed_hosts(port)


def origin_ok(origin: str | None, port: int) -> bool:
    if not origin:
        return False
    return origin.lower() in {f"http://{h}" for h in allowed_hosts(port)}


def cookie_header(value: str) -> str:
    return f"{COOKIE}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age=31536000"


def cookie_value(header: str | None) -> str | None:
    for part in (header or "").split(";"):
        name, _, value = part.strip().partition("=")
        if name == COOKIE:
            return value
    return None
