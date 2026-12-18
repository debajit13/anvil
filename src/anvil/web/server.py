from __future__ import annotations

import json
import mimetypes
import socketserver
import sqlite3
import threading
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast
from urllib.parse import parse_qs, unquote, urlsplit

from anvil.core import db
from anvil.core.config import Config
from anvil.fleet import seats
from anvil.web import auth, commands, views

BIND = "127.0.0.1"
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
       "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
       "form-action 'self'")
MAX_BODY = 64 * 1024
KEEPALIVE_EVERY = 15.0
SHUTDOWN_POLL = 0.1
TERMINAL_LINES = 400
APP_SHELL = frozenset({
    "/manifest.webmanifest", "/sw.js", "/offline.html", "/favicon.svg",
    "/icons/icon-192.png", "/icons/icon-512.png", "/icons/maskable-512.png",
    "/icons/apple-touch-icon.png"})
SIGNED_OUT = """<!doctype html><meta charset="utf-8"><title>Anvil</title>
<body style="font:16px system-ui;margin:3rem;max-width:32rem">
<h1>Anvil board</h1><p>This browser is not signed in to the board. In a terminal run
<code>anvil web open</code>; it opens a one-time link that signs this browser in.</p>"""


@dataclass(frozen=True)
class Site:
    config: Config
    port: int
    dist: Path
    connect: Callable[[], sqlite3.Connection]
    controls: Callable[[sqlite3.Connection], commands.Controls]
    gh: Any
    stopping: threading.Event


def _json(value: Any) -> bytes:
    return json.dumps(value, separators=(",", ":"), default=str).encode()


class Handler(BaseHTTPRequestHandler):
    site: Site
    server_version = "anvild"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        return

    @contextmanager
    def _conn(self) -> Generator[sqlite3.Connection]:
        conn = self.site.connect()
        try:
            yield conn
        finally:
            conn.close()

    def _send(self, status: int, body: bytes, kind: str,
              headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _problem(self, status: int, title: str, detail: str) -> None:
        body = _json({"type": "about:blank", "title": title, "status": status, "detail": detail})
        self._send(status, body, "application/problem+json")

    def _port(self) -> int:
        return cast(tuple[str, int], self.server.server_address)[1]

    def _signed_in(self) -> bool:
        return auth.valid_token(auth.cookie_value(self.headers.get("Cookie")))

    def _guard(self) -> bool:
        if not auth.host_ok(self.headers.get("Host"), self._port()):
            self._problem(421, "wrong host", "the board answers only on 127.0.0.1")
            return False
        return True

    def do_GET(self) -> None:
        if not self._guard():
            return
        parts = urlsplit(self.path)
        if parts.path == "/open":
            self._open(parse_qs(parts.query).get("code", [""])[0])
            return
        if parts.path in APP_SHELL:
            self._static(parts.path)
            return
        if not self._signed_in():
            if parts.path.startswith("/api/"):
                self._problem(401, "not signed in", "run `anvil web open`")
            else:
                self._send(401, SIGNED_OUT.encode(), "text/html; charset=utf-8")
            return
        routes: dict[str, Callable[[], None]] = {
            "/api/board": self._board, "/api/stream": self._stream}
        route = routes.get(parts.path)
        if route is not None:
            route()
        elif parts.path.startswith("/api/seats/") and parts.path.endswith("/terminal"):
            self._terminal(unquote(parts.path.split("/")[3]))
        elif parts.path.startswith("/api/"):
            self._problem(404, "not found", parts.path)
        else:
            self._static(parts.path)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_POST(self) -> None:
        if not self._guard():
            return
        if not auth.origin_ok(self.headers.get("Origin"), self._port()):
            self._problem(403, "wrong origin", "commands come only from the board's own page")
            return
        if not self._signed_in():
            self._problem(401, "not signed in", "run `anvil web open`")
            return
        if urlsplit(self.path).path != "/api/commands":
            self._problem(404, "not found", self.path)
            return
        self._command()

    def _open(self, code: str) -> None:
        with self._conn() as conn:
            if not code or not auth.redeem(conn, code):
                self._problem(403, "link used or expired", "run `anvil web open` again")
                return
        self._send(303, b"", "text/plain", {"Location": "/",
                                            "Set-Cookie": auth.cookie_header(auth.token())})

    def _board(self) -> None:
        with self._conn() as conn:
            self._send(200, _json(views.board(conn, self.site.config)), "application/json")

    def _terminal(self, name: str) -> None:
        with self._conn() as conn:
            try:
                seat = seats.require(conn, name)
            except seats.SeatError as problem:
                self._problem(404, "no such worker", str(problem))
                return
            runtime = self.site.controls(conn)
            text = runtime.pane_text(seat.uuid)
            attach = " ".join(runtime.attach_command(seat.uuid, True))
        lines = text.rstrip("\n").splitlines()[-TERMINAL_LINES:]
        self._send(200, _json({"label": seat.label, "text": "\n".join(lines),
                               "attach": attach}), "application/json")

    def _stream(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", CSP)
        self.end_headers()
        seen = -1
        quiet_since = time.monotonic()
        poll = self.site.config.web.stream_poll
        try:
            while not self.site.stopping.is_set():
                with self._conn() as conn:
                    now_version = views.version(conn)
                    if now_version != seen:
                        payload = {"type": "patch", "board": views.board(conn, self.site.config)}
                        self.wfile.write(b"data: " + _json(payload) + b"\n\n")
                        self.wfile.flush()
                        seen = now_version
                        quiet_since = time.monotonic()
                if time.monotonic() - quiet_since > KEEPALIVE_EVERY:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    quiet_since = time.monotonic()
                self.site.stopping.wait(poll)
        except (BrokenPipeError, ConnectionResetError):
            return

    def _command(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            self._problem(413, "too large", f"at most {MAX_BODY} bytes")
            return
        try:
            loaded: Any = json.loads(self.rfile.read(length) or b"{}")
        except json.JSONDecodeError:
            self._problem(400, "bad json", "the body must be JSON")
            return
        if not isinstance(loaded, dict):
            self._problem(400, "bad body", "send {name, args}")
            return
        body = cast(dict[str, Any], loaded)
        name = body.get("name")
        raw_args = body.get("args")
        args = cast(dict[str, Any], raw_args) if isinstance(raw_args, dict) else {}
        with self._conn() as conn:
            deps = commands.Deps(conn, self.site.controls(conn), self.site.config, self.site.gh)
            reply = commands.run(deps, str(name or ""), args,
                                 self.headers.get("Idempotency-Key"))
        kind = "application/json" if reply.status < 400 else "application/problem+json"
        self._send(reply.status, _json(dict(reply.body)), kind)

    def _static(self, path: str) -> None:
        root = self.site.dist.resolve()
        wanted = (root / path.lstrip("/")).resolve()
        if not wanted.is_relative_to(root):
            self._problem(404, "not found", path)
            return
        if not wanted.is_file():
            wanted = root / "index.html"
        if not wanted.is_file():
            self._send(503, b"the board is not built: run `npm run build` in ui/",
                       "text/plain; charset=utf-8")
            return
        kind = mimetypes.guess_type(wanted.name)[0] or "application/octet-stream"
        if kind.startswith("text/") or kind in ("application/javascript", "image/svg+xml"):
            kind += "; charset=utf-8"
        cache = {"Cache-Control": "public, max-age=31536000, immutable"} \
            if "/assets/" in path else {}
        self._send(200, wanted.read_bytes(), kind, cache)


class _Httpd(ThreadingHTTPServer):
    def server_bind(self) -> None:
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)


class BoardServer:
    def __init__(self, site: Site) -> None:
        handler = type("BoundHandler", (Handler,), {"site": site})
        self.site = site
        self.httpd = _Httpd((BIND, site.port), handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, args=(SHUTDOWN_POLL,),
                                       name="anvil-web", daemon=True)

    @property
    def port(self) -> int:
        return int(self.httpd.server_address[1])

    def start(self) -> BoardServer:
        auth.token()
        self.thread.start()
        return self

    def stop(self) -> None:
        self.site.stopping.set()
        self.httpd.shutdown()
        self.httpd.server_close()


def connect_default() -> sqlite3.Connection:
    return db.open_db()
