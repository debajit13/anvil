from __future__ import annotations

import dataclasses
import http.client
import json
import sqlite3
import threading
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from anvil.asks import store as asks
from anvil.cli import web_cmd
from anvil.core import config as configuration
from anvil.core import db, paths, switches
from anvil.fleet import seats
from anvil.prs import store as pulls
from anvil.review import store as reviews
from anvil.web import auth, server, views
from tests import pullfacts
from tests.fakes.gh import FakeGh
from tests.fakes.runtime import FakeRuntime

ASK = asks.Draft(title="Should divide by zero raise ValueError?", why="the ticket leaves it open",
                 options=("Raise ValueError", "Return None"), recommended=1)


@dataclass
class Board:
    port: int
    runtime: FakeRuntime
    db_path: Path
    dist: Path

    def conn(self) -> sqlite3.Connection:
        return db.open_db(self.db_path)

    def request(self, method: str, path: str, *, body: Any = None,
                headers: dict[str, str] | None = None,
                signed_in: bool = True) -> tuple[int, dict[str, str], bytes]:
        link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        sent = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        if signed_in:
            sent.setdefault("Cookie", f"{auth.COOKIE}={auth.token()}")
        payload = json.dumps(body).encode() if body is not None else None
        if payload is not None:
            sent["Content-Type"] = "application/json"
        link.request(method, path, body=payload, headers=sent)
        answer = link.getresponse()
        data = answer.read()
        link.close()
        return answer.status, {k.lower(): v for k, v in answer.getheaders()}, data

    def command(self, name: str, args: dict[str, Any], key: str = "k1",
                origin: str | None = None) -> tuple[int, dict[str, Any]]:
        status, _, data = self.request(
            "POST", "/api/commands", body={"name": name, "args": args},
            headers={"Origin": origin or f"http://127.0.0.1:{self.port}",
                     "Idempotency-Key": key})
        return status, json.loads(data)


@pytest.fixture
def board(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Board]:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    setup = db.open_db()
    db.migrate(setup)
    setup.close()
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>board</title>")
    (dist / "assets" / "app.js").write_text("console.log(1)")
    runtime = FakeRuntime()
    site = server.Site(config=configuration.Config(), port=0, dist=dist,
                       connect=db.open_db, controls=lambda _conn: runtime, gh=FakeGh(),
                       stopping=threading.Event())
    running = server.BoardServer(site).start()
    yield Board(running.port, runtime, paths.db_path(), dist)
    running.stop()


def make_seat(conn: sqlite3.Connection, label: str = "w1") -> seats.Seat:
    return seats.create(conn, uuid=f"uuid-{label}", label=label, workdir="/", model="opus",
                        effort="", brief_path="/b", brief_sha="s", placement={})


def test_without_the_cookie_the_board_says_how_to_sign_in(board: Board) -> None:
    status, _, data = board.request("GET", "/", signed_in=False)
    assert status == 401
    assert b"anvil web open" in data
    status, headers, _ = board.request("GET", "/api/board", signed_in=False)
    assert status == 401
    assert headers["content-type"] == "application/problem+json"


def test_a_one_time_link_sets_the_cookie_once(board: Board) -> None:
    conn = board.conn()
    code = auth.new_link(conn)
    conn.close()
    status, headers, _ = board.request("GET", f"/open?code={code}", signed_in=False)
    assert status == 303
    assert headers["set-cookie"].startswith(f"{auth.COOKIE}={auth.token()};")
    assert "HttpOnly" in headers["set-cookie"]
    again, _, _ = board.request("GET", f"/open?code={code}", signed_in=False)
    assert again == 403


def test_a_foreign_host_is_refused(board: Board) -> None:
    status, _, _ = board.request("GET", "/api/board", headers={"Host": "evil.example:80"})
    assert status == 421


def test_pages_carry_a_strict_csp(board: Board) -> None:
    status, headers, data = board.request("GET", "/workers/w1")
    assert status == 200
    assert b"<title>board</title>" in data
    assert "default-src 'self'" in headers["content-security-policy"]
    _, asset_headers, _ = board.request("GET", "/assets/app.js")
    assert "immutable" in asset_headers["cache-control"]


def test_a_path_outside_the_build_is_not_served(board: Board) -> None:
    status, _, data = board.request("GET", "/../../etc/passwd")
    assert status == 404
    assert b"root:" not in data


def test_the_board_json_carries_seats_asks_and_badges(board: Board) -> None:
    conn = board.conn()
    seat = make_seat(conn)
    asks.file(conn, dataclasses.replace(ASK, seat=seat.uuid))
    conn.close()
    status, _, data = board.request("GET", "/api/board")
    assert status == 200
    shown = json.loads(data)
    assert [s["label"] for s in shown["seats"]] == ["w1"]
    assert shown["seats"][0]["chip"] == "needs_you"
    assert shown["asks"][0]["seat_label"] == "w1"
    assert shown["badges"]["asks"] == 1
    assert shown["merge_on"] is True


def test_a_command_from_another_origin_is_refused(board: Board) -> None:
    status, body = board.command("merge.off", {}, origin="http://evil.example")
    assert status == 403
    assert body["title"] == "wrong origin"


def test_a_command_needs_an_idempotency_key(board: Board) -> None:
    status, _, _ = board.request("POST", "/api/commands", body={"name": "merge.off"},
                                 headers={"Origin": f"http://127.0.0.1:{board.port}"})
    assert status == 428


def test_answering_from_the_board_reaches_the_worker_once(board: Board) -> None:
    conn = board.conn()
    seat = make_seat(conn)
    filed = asks.file(conn, dataclasses.replace(ASK, seat=seat.uuid))
    conn.close()
    status, body = board.command("ask.answer", {"id": filed.id, "option": 1}, key="answer-1")
    assert status == 200
    assert body["message"] == "Answer sent to w1"
    again, same = board.command("ask.answer", {"id": filed.id, "option": 1}, key="answer-1")
    assert (again, same) == (status, body)
    assert len(board.runtime.typed) == 1
    conn = board.conn()
    assert asks.get(conn, filed.id).status == "answered"
    conn.close()


def test_a_second_answer_is_a_conflict_problem(board: Board) -> None:
    conn = board.conn()
    filed = asks.file(conn, ASK)
    conn.close()
    board.command("ask.answer", {"id": filed.id, "option": 2}, key="a")
    status, body = board.command("ask.answer", {"id": filed.id, "option": 1}, key="b")
    assert status == 409
    assert body["status"] == 409
    assert "not open" in body["detail"]


def test_pause_interrupts_and_resume_tells_the_worker_to_carry_on(board: Board) -> None:
    conn = board.conn()
    seat = make_seat(conn)
    conn.close()
    assert board.command("seat.pause", {"seat": "w1"}, key="p")[0] == 200
    assert board.runtime.interrupted == [seat.uuid]
    conn = board.conn()
    assert seats.get(conn, seat.uuid).paused == 1
    conn.close()
    assert board.command("seat.resume", {"seat": "w1"}, key="r")[0] == 200
    assert "Carry on" in board.runtime.typed[-1][1]


def test_merge_off_and_stop_all(board: Board) -> None:
    conn = board.conn()
    make_seat(conn, "w1")
    make_seat(conn, "w2")
    conn.close()
    status, body = board.command("stop.all", {}, key="stop")
    assert status == 200
    assert body["message"] == "Stopped 2 workers"
    assert sorted(board.runtime.stopped) == ["uuid-w1", "uuid-w2"]
    conn = board.conn()
    assert not switches.is_on(conn, switches.MERGE)
    conn.close()


def test_an_unknown_command_is_a_problem(board: Board) -> None:
    status, body = board.command("seat.explode", {}, key="x")
    assert status == 404
    assert body["title"] == "unknown command"


def test_the_terminal_shows_the_pane_and_the_attach_command(board: Board) -> None:
    conn = board.conn()
    seat = make_seat(conn)
    conn.close()
    board.runtime.worker(seat.uuid).pane = "line one\nline two\n"
    status, _, data = board.request("GET", "/api/seats/w1/terminal")
    assert status == 200
    shown = json.loads(data)
    assert shown["text"] == "line one\nline two"
    assert shown["attach"] == "tmux attach -t uuid-w1 -r"


def test_the_stream_sends_the_board_first(board: Board) -> None:
    link = http.client.HTTPConnection("127.0.0.1", board.port, timeout=5)
    link.request("GET", "/api/stream", headers={
        "Host": f"127.0.0.1:{board.port}", "Cookie": f"{auth.COOKIE}={auth.token()}"})
    answer = link.getresponse()
    assert answer.getheader("Content-Type") == "text/event-stream"
    first = answer.fp.readline()
    link.close()
    assert first.startswith(b"data: ")
    assert json.loads(first[6:])["type"] == "patch"


def test_writes_bump_the_board_version_but_heartbeats_of_live_at_do_not(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    conn = db.open_db()
    db.migrate(conn)
    start = views.version(conn)
    seat = make_seat(conn)
    after_seat = views.version(conn)
    assert after_seat > start
    conn.execute("UPDATE seats SET live_at = 'x' WHERE uuid = ?", (seat.uuid,))
    assert views.version(conn) == after_seat
    asks.file(conn, ASK)
    assert views.version(conn) > after_seat
    conn.close()


QUEUED = reviews.ReviewRow(id=1, url=pullfacts.URL, head_sha=pullfacts.HEAD, round=1, model=None,
                           verdict="queued", summary=None, findings=None, review_id=None,
                           status_id=None, tokens=None, cost=None, attempts=0, pid=None,
                           error=None, started_at=None, ended_at=None,
                           created_at="2026-12-17T10:00:00.000Z")


def pull_view(**changes: Any) -> views.PullView:
    facts = pullfacts.pull(**changes.pop("facts", {}))
    return views.PullView(facts, changes.get("review"), tuple(changes.get("unmet", ())),
                          changes.get("held"))


@pytest.mark.parametrize(("view", "turn"), [
    (pull_view(), "anvil"),
    (pull_view(held="owner"), "you"),
    (pull_view(unmet=("no approval from a human",)), "you"),
    (pull_view(facts={"checks": (pullfacts.ci("PENDING"),)}), "ci"),
    (pull_view(unmet=("unresolved review threads: 1",)), "worker"),
    (pull_view(unmet=("required check tests is FAILURE",), review=QUEUED), "worker"),
    (pull_view(review=QUEUED), "anvil"),
    (pull_view(facts={"state": "MERGED"}), "done"),
])
def test_whose_turn(view: views.PullView, turn: str) -> None:
    assert views.whose_turn(view) == turn


def test_the_board_lists_tracked_pull_requests(tmp_path: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    conn = db.open_db()
    db.migrate(conn)
    facts = pullfacts.pull()
    pulls.save_facts(conn, facts, by_pass=True)
    reviews.queue(conn, facts.url, facts.head_sha)
    shown = views.board(conn, configuration.Config())
    assert [p["number"] for p in shown["pulls"]] == [7]
    assert shown["pulls"][0]["review"]["verdict"] == "queued"
    conn.close()


def test_a_board_nobody_opened_yet_is_still_known_as_this_homes(
        board: Board) -> None:
    assert web_cmd.board_is_ours(board.port)


def test_the_app_shell_installs_without_the_cookie_and_nothing_else_does(board: Board) -> None:
    dist = board.dist
    (dist / "manifest.webmanifest").write_text("{}")
    status, headers, _ = board.request("GET", "/manifest.webmanifest", signed_in=False)
    assert (status, headers["content-type"]) == (200, "application/manifest+json")
    for path in ("/", "/assets/app.js", "/api/board", "/icons/../index.html"):
        assert board.request("GET", path, signed_in=False)[0] == 401


def test_every_public_shell_file_ships_with_the_board() -> None:
    public = Path(__file__).resolve().parents[1] / "ui" / "public"
    assert [p for p in sorted(server.APP_SHELL) if not (public / p.lstrip("/")).is_file()] == []
