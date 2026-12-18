from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from anvil.asks import store as asks
from anvil.core import clock, db, paths
from anvil.core.config import AccountsConfig, Config, WorkersConfig
from anvil.daemon import accounts as loop
from anvil.fleet import accounts, seats
from anvil.fleet.spawn import Request, SpawnRefused
from anvil.runtime.base import BootError, Session
from anvil.runtime.claude_tmux import TmuxClaudeRuntime
from anvil.runtime.launch import LaunchSpec
from anvil.web import views
from tests.fleetworld import TASK, World

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
TWO = AccountsConfig(profiles=["default", "work"], dirs={"work": "/profiles/work"})


@dataclass
class ProbeRuntime:
    started: list[LaunchSpec] = field(default_factory=list[LaunchSpec])
    stopped: list[str] = field(default_factory=list[str])
    pane: str = ""
    boot_tail: str | None = None

    def start(self, spec: LaunchSpec) -> Session:
        self.started.append(spec)
        if self.boot_tail is not None:
            raise BootError(spec.uuid, "no prompt", self.boot_tail)
        return Session(uuid=spec.uuid, attach=[])

    def stop(self, uuid: str) -> None:
        self.stopped.append(uuid)

    def pane_text(self, uuid: str) -> str:
        return self.pane


@pytest.fixture
def conn(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> sqlite3.Connection:
    monkeypatch.setenv("ANVIL_HOME", str(tmp_path / "home"))
    opened = db.open_db()
    db.migrate(opened)
    return opened


def deps(conn: sqlite3.Connection, runtime: ProbeRuntime,
         config: AccountsConfig = TWO) -> loop.Deps:
    return loop.Deps(conn, Config(accounts=config), runtime)


def seat_reading(conn: sqlite3.Connection, session: str, weekly: float, *, minutes_ago: float = 1,
                 five: float = 10.0) -> None:
    at = clock.stamp(NOW - timedelta(minutes=minutes_ago))
    with db.transaction(conn):
        conn.execute("INSERT OR REPLACE INTO seat_readings (session_id, at, five_hour_pct, "
                     "five_hour_resets, seven_day_pct, seven_day_resets) "
                     "VALUES (?, ?, ?, ?, ?, ?)",
                     (session, at, five, clock.stamp(NOW + timedelta(hours=3)), weekly,
                      clock.stamp(NOW + timedelta(hours=48))))


def kinds(conn: sqlite3.Connection) -> list[str]:
    return [r["kind"] for r in conn.execute("SELECT kind FROM events ORDER BY id")]


def add_seat(conn: sqlite3.Connection, uuid: str, account: str | None) -> None:
    seats.create(conn, uuid=uuid, label=uuid, workdir="/w", model="m", effort="",
                 brief_path="/b", brief_sha="s", account=account)


def test_a_live_seat_reading_is_filed_under_its_profile(conn: sqlite3.Connection) -> None:
    add_seat(conn, "s-work", "work")
    seat_reading(conn, "s-work", 40)
    runtime = ProbeRuntime()
    report = loop.tick(deps(conn, runtime), NOW)
    assert report.read == ["work"]
    latest = accounts.latest(conn, "work")
    assert latest is not None
    assert (latest.seven_day_pct, latest.source) == (40, "seat")
    assert [s.config_dir for s in runtime.started] == [None]


def test_a_profile_without_a_session_is_read_by_an_idle_probe(conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime()
    add_seat(conn, "s-default", None)
    seat_reading(conn, "s-default", 30)
    loop.tick(deps(conn, runtime), NOW)
    assert [s.config_dir for s in runtime.started] == ["/profiles/work"]
    probe = runtime.started[0].uuid
    seat_reading(conn, probe, 55)
    loop.tick(deps(conn, runtime), NOW + timedelta(seconds=20))
    latest = accounts.latest(conn, "work")
    assert latest is not None
    assert (latest.seven_day_pct, latest.source) == (55, "probe")
    assert runtime.stopped == [probe]
    assert conn.execute("SELECT COUNT(*) FROM account_probes").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM seat_readings WHERE session_id = ?",
                        (probe,)).fetchone()[0] == 0


def test_a_fresh_reading_needs_no_probe(conn: sqlite3.Connection) -> None:
    for name in ("default", "work"):
        accounts.record(conn, accounts.Reading(name, clock.stamp(NOW - timedelta(minutes=5)),
                                               "ok", "probe", 10, None, 20, None))
    runtime = ProbeRuntime()
    loop.tick(deps(conn, runtime), NOW)
    assert runtime.started == []


def test_a_probe_showing_the_login_screen_marks_the_profile_logged_out(
        conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime(pane="Select login method:\n 1. Claude account")
    one = AccountsConfig(profiles=["work"], dirs={"work": "/profiles/work"}, probe_timeout=30)
    loop.tick(deps(conn, runtime, one), NOW)
    loop.tick(deps(conn, runtime, one), NOW + timedelta(seconds=31))
    latest = accounts.latest(conn, "work")
    assert latest is not None
    assert latest.state == "logged_out"
    assert "account.logged_out" in kinds(conn)
    picked = accounts.pick(accounts.standings(conn, one, NOW), "worker", one)
    assert picked.profile is None


def test_one_slow_probe_is_tried_again_before_the_profile_is_called_unreadable(
        conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime(pane="❯")
    one = AccountsConfig(profiles=["work"], dirs={"work": "/profiles/work"}, probe_timeout=30)
    accounts.record(conn, accounts.Reading("work", clock.stamp(NOW - timedelta(minutes=16)),
                                           "ok", "probe", 10, None, 20, None))
    loop.tick(deps(conn, runtime, one), NOW)
    loop.tick(deps(conn, runtime, one), NOW + timedelta(seconds=31))
    latest = accounts.latest(conn, "work")
    assert latest is not None
    assert latest.state == "ok"
    assert "account.unreadable" not in kinds(conn)
    assert [spec.uuid for spec in runtime.started][:1] == runtime.stopped
    assert len(runtime.started) == 2
    loop.tick(deps(conn, runtime, one), NOW + timedelta(seconds=62))
    latest = accounts.latest(conn, "work")
    assert latest is not None
    assert latest.state == "unreadable"
    assert kinds(conn).count("account.unreadable") == 1


def test_a_probe_rereads_its_statusline_until_usage_has_loaded(conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime()
    loop.tick(deps(conn, runtime), NOW)
    settings = json.loads(runtime.started[0].settings_path.read_text())
    assert settings["statusLine"]["refreshInterval"] == 5
    assert runtime.started[0].settings_path != paths.hooks_settings()


def test_a_missed_probe_never_overrides_a_fresher_reading(conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime(pane="❯")
    one = AccountsConfig(profiles=["work"], dirs={"work": "/profiles/work"}, probe_timeout=30)
    loop.tick(deps(conn, runtime, one), NOW)
    accounts.record(conn, accounts.Reading("work", clock.stamp(NOW + timedelta(seconds=5)),
                                           "ok", "seat", 10, None, 20, None))
    loop.tick(deps(conn, runtime, one), NOW + timedelta(seconds=31))
    latest = accounts.latest(conn, "work")
    assert latest is not None
    assert latest.state == "ok"
    assert runtime.stopped == [runtime.started[0].uuid]
    assert len(runtime.started) == 1


def test_a_retried_probe_that_reads_keeps_the_profile_usable(conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime(pane="❯")
    one = AccountsConfig(profiles=["work"], dirs={"work": "/profiles/work"}, probe_timeout=30)
    loop.tick(deps(conn, runtime, one), NOW)
    loop.tick(deps(conn, runtime, one), NOW + timedelta(seconds=31))
    seat_reading(conn, runtime.started[1].uuid, 20.0)
    loop.tick(deps(conn, runtime, one), NOW + timedelta(seconds=40))
    assert [r.state for r in accounts.readings_since(conn, NOW - timedelta(days=1))] == ["ok"]


def test_a_probe_that_fails_to_boot_is_unreadable(conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime(boot_tail="something went wrong")
    one = AccountsConfig(profiles=["work"], dirs={"work": "/profiles/work"})
    loop.tick(deps(conn, runtime, one), NOW)
    latest = accounts.latest(conn, "work")
    assert latest is not None
    assert latest.state == "unreadable"


def test_the_pool_files_one_ask_per_verdict_change(conn: sqlite3.Connection) -> None:
    one = AccountsConfig(profiles=["default"], probe=False)
    add_seat(conn, "s1", None)
    runtime = ProbeRuntime()
    for minutes, weekly in ((120, 40.0), (60, 45.0), (0, 50.0)):
        accounts.record(conn, accounts.Reading("default", clock.stamp(NOW - timedelta(
            minutes=minutes)), "ok", "seat", 10, None, weekly, clock.stamp(NOW + timedelta(
                hours=45))))
    assert loop.tick(deps(conn, runtime, one), NOW).pool == "stop"
    assert loop.tick(deps(conn, runtime, one), NOW + timedelta(minutes=5)).pool == "stop"
    open_asks = [a for a in asks.listed(conn) if a.key == loop.POOL_ASK_KEY]
    assert len(open_asks) == 1
    assert kinds(conn).count("pool.changed") == 1


@pytest.fixture
def world(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    made = World(tmp_path, monkeypatch)
    made.config = replace(made.config, accounts=TWO, workers=WorkersConfig(max_live=8))
    return made


class RecordingRuntime(TmuxClaudeRuntime):
    specs: list[LaunchSpec]

    def start(self, spec: LaunchSpec) -> Session:
        self.specs.append(spec)
        return super().start(spec)


def recording(world: World) -> RecordingRuntime:
    found = RecordingRuntime(tmux=world.tmux, conn=world.conn, launch_dir=world.runtime.launch_dir,
                             clock=world.runtime.clock, boot_timeout=10)
    found.specs = []
    return found


def test_five_spawns_go_to_the_profile_under_its_weekly_line(world: World) -> None:
    accounts.record(world.conn, accounts.Reading("default", clock.stamp(), "ok", "seat", 10, None,
                                                 92, None))
    accounts.record(world.conn, accounts.Reading("work", clock.stamp(), "ok", "seat", 10, None,
                                                 40, None))
    runtime = recording(world)
    made = [world.spawn(Request(label=f"w{n}", task=TASK, cwd=world.tmp), runtime=runtime)
            for n in range(5)]
    assert [m.seat.account for m in made] == ["work"] * 5
    assert {s.config_dir for s in runtime.specs} == {"/profiles/work"}
    assert made[0].account_why.startswith("work: week 40%")


def test_a_named_account_wins_and_an_unknown_one_is_refused(world: World) -> None:
    made = world.spawn(Request(label="w1", task=TASK, cwd=world.tmp, account="default"))
    assert made.seat.account == "default"
    with pytest.raises(SpawnRefused, match="no account profile named nope"):
        world.spawn(Request(label="w2", task=TASK, cwd=world.tmp, account="nope"))


def test_a_fork_keeps_its_source_profile(world: World) -> None:
    world.spawn(Request(label="w1", task=TASK, cwd=world.tmp, account="work"))
    fork = world.spawn(Request(label="w1-fork", fork="w1", task="Try the other way."))
    assert (fork.seat.account, fork.seat.config_dir) == ("work", "/profiles/work")


def test_a_stopped_pool_refuses_new_workers_unless_an_account_is_named(world: World) -> None:
    accounts.save_pool(world.conn, accounts.Pool("stop", 1.0, 2.0, 0, 0, "burning fast"))
    with pytest.raises(SpawnRefused, match="usage pool says stop"):
        world.spawn(Request(label="w1", task=TASK, cwd=world.tmp))
    assert world.spawn(Request(label="w1", task=TASK, cwd=world.tmp, account="work")).seat


def test_a_lean_pool_caps_live_workers(world: World) -> None:
    accounts.save_pool(world.conn, accounts.Pool("lean", 1.0, 1.3, 1, 1, "a little fast"))
    world.spawn(Request(label="w1", task=TASK, cwd=world.tmp))
    with pytest.raises(SpawnRefused, match="the cap is 1"):
        world.spawn(Request(label="w2", task=TASK, cwd=world.tmp))


def test_the_board_shows_each_account_and_the_pool(world: World) -> None:
    accounts.record(world.conn, accounts.Reading("work", clock.stamp(), "ok", "seat", 61, None,
                                                 40, "2026-12-20T00:00:00Z"))
    accounts.save_pool(world.conn, accounts.Pool("ok", 1.0, 0.5, None, 0, "calm"))
    board = views.board(world.conn, world.config)
    cards = {a["name"]: a for a in board["accounts"]}
    assert cards["work"]["seven_day"] == pytest.approx(0.4)
    assert cards["work"]["verdict"] == "resting"
    assert cards["default"]["verdict"] == "unread"
    assert board["pool"]["verdict"] == "ok"


FIXTURES = Path(__file__).parent / "fixtures" / "panes"


@pytest.mark.parametrize("pane", ["onboarding-theme.txt", "login-method.txt"])
def test_a_profile_that_was_never_set_up_is_logged_out(conn: sqlite3.Connection,
                                                       pane: str) -> None:
    runtime = ProbeRuntime(boot_tail=(FIXTURES / pane).read_text())
    one = AccountsConfig(profiles=["work"], dirs={"work": "/profiles/work"})
    loop.tick(deps(conn, runtime, one), NOW)
    latest = accounts.latest(conn, "work")
    assert latest is not None
    assert latest.state == "logged_out"


def test_an_idle_prompt_is_not_mistaken_for_a_login(conn: sqlite3.Connection) -> None:
    assert not loop.LOGGED_OUT.search((FIXTURES / "idle.txt").read_text())


def test_the_probe_reports_to_this_anvil_home(conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime()
    loop.tick(deps(conn, runtime, AccountsConfig(profiles=["default"])), NOW)
    assert runtime.started[0].env["ANVIL_HOME"].endswith("/home")


def test_a_profile_still_logged_out_is_not_announced_again(conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime(boot_tail="Select login method:")
    one = AccountsConfig(profiles=["work"], dirs={"work": "/profiles/work"})
    loop.tick(deps(conn, runtime, one), NOW)
    loop.tick(deps(conn, runtime, one), NOW + timedelta(minutes=20))
    assert len(runtime.started) == 2
    assert kinds(conn).count("account.logged_out") == 1


def test_stopping_the_daemon_stops_a_running_probe(conn: sqlite3.Connection) -> None:
    runtime = ProbeRuntime()
    loop.tick(deps(conn, runtime), NOW)
    started = sorted(s.uuid for s in runtime.started)
    assert loop.abandon_probes(deps(conn, runtime)) == started
    assert sorted(runtime.stopped) == started
    assert conn.execute("SELECT COUNT(*) FROM account_probes").fetchone()[0] == 0
