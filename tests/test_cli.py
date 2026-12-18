from __future__ import annotations

from pathlib import Path

import pytest

from anvil.cli.fleet_cmd import LIST_COLUMNS, render_table
from anvil.cli.main import main
from anvil.core import db, paths
from anvil.fleet import seats


@pytest.fixture(autouse=True)
def scratch_home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    monkeypatch.setenv(paths.CONFIG_ENV, str(tmp_path / "config.toml"))
    return tmp_path


def test_help_lists_the_command_groups(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as done:
        main(["--help"])
    assert done.value.code == 0
    out = capsys.readouterr().out
    assert "config" in out
    assert "db" in out


def test_no_command_prints_help_and_fails(capsys: pytest.CaptureFixture[str]) -> None:
    assert main([]) == 2
    assert "usage: anvil" in capsys.readouterr().out


def test_config_show_prints_sources(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "not found, defaults apply" in out
    assert "max_live = 4  # default" in out


def test_config_show_reports_a_bad_file(scratch_home: Path,
                                        capsys: pytest.CaptureFixture[str]) -> None:
    (scratch_home / "config.toml").write_text("[workers]\nmax_live = 'x'\n")
    assert main(["config", "show"]) == 1
    assert "workers.max_live" in capsys.readouterr().err


def test_db_migrate_then_status(scratch_home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["db", "migrate", "--status"]) == 0
    assert "pending" in capsys.readouterr().out
    assert main(["db", "migrate"]) == 0
    assert "applied 0001 meta" in capsys.readouterr().out
    assert main(["db", "migrate"]) == 0
    assert "up to date" in capsys.readouterr().out
    assert (scratch_home / "home" / "anvil.db").exists()


def test_list_on_an_empty_board(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["list"]) == 0
    assert capsys.readouterr().out.strip() == "no seats"


def test_set_self_outside_a_worker_is_refused(monkeypatch: pytest.MonkeyPatch,
                                              capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("ANVIL_SEAT", raising=False)
    monkeypatch.delenv("TMUX_PANE", raising=False)
    assert main(["set", "self", "state=done"]) == 1
    assert "only inside a worker" in capsys.readouterr().err


def test_set_needs_key_value_pairs(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["set", "self", "done"]) == 2
    assert "key=value" in capsys.readouterr().err


def test_send_to_an_unknown_seat(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["send", "ghost", "hello"]) == 1
    assert "no seat named 'ghost'" in capsys.readouterr().err


BRIEFS = Path(__file__).parent / "fixtures" / "briefs"


def test_help_lists_the_phase_two_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["--help"])
    out = capsys.readouterr().out
    for command in ("brief", "reap", "reconcile", "neighbours"):
        assert command in out


def test_brief_check_passes_a_good_brief(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["brief", "check", str(BRIEFS / "feature-good.md")]) == 0
    assert "verdict: SPAWNABLE" in capsys.readouterr().out


def test_brief_check_fails_a_merge_grant_as_json(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["brief", "check", str(BRIEFS / "grants-merge.md"), "--json"]) == 1
    out = capsys.readouterr().out
    assert '"verdict": "READ"' in out
    assert "merge-contradiction" in out


def test_brief_check_reports_a_missing_file(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["brief", "check", "/nonexistent/brief.md"]) == 1
    assert "cannot read" in capsys.readouterr().err


def test_a_refused_spawn_explains_and_leaves_no_seat(
        monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("ANVIL__RUNTIME__TMUX_SOCKET", "anvil-cli-test")
    assert main(["spawn", "w1", "--task", "Just do it.", "--cwd", "/tmp"]) == 1
    assert "refused at brief" in capsys.readouterr().err
    assert main(["list", "--all"]) == 0
    assert "no seats" in capsys.readouterr().out


def test_reap_of_an_unknown_seat(monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("ANVIL__RUNTIME__TMUX_SOCKET", "anvil-cli-test")
    assert main(["reap", "nobody"]) == 1
    assert "nobody" in capsys.readouterr().err


def test_reconcile_on_an_empty_board(monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setenv("ANVIL__RUNTIME__TMUX_SOCKET", "anvil-cli-test-empty")
    assert main(["reconcile"]) == 0
    assert "no workers" in capsys.readouterr().out


def test_the_board_table_has_a_header_for_every_column() -> None:
    conn = db.open_db()
    db.migrate(conn)
    seats.create(conn, uuid="u1", label="w1", workdir="/", model="m", effort="",
                 brief_path="/b", brief_sha="s", placement={"ticket": "SBX-1"})
    lines = render_table([seats.require(conn, "w1")]).splitlines()
    assert lines[0].split() == list(LIST_COLUMNS.values())
    assert lines[1].split()[0] == "w1"
    assert lines[1].split()[-2:] == ["SBX-1", "-"]


def test_events_add_list_wait_and_ack(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["events", "add", "seat.turn", "u1:1", "w1 finished: ok"]) == 0
    assert main(["events", "add", "seat.state", "u1:2", "w1: working → pushed"]) == 0
    capsys.readouterr()
    assert main(["events", "list"]) == 0
    listed = capsys.readouterr().out
    assert "seat.turn u1:1: w1 finished: ok" in listed
    assert listed.startswith("wake   pending ")
    assert "\nlog    pending " in listed
    assert main(["events", "wait", "--timeout", "0"]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[0].startswith("BATCH_ID=")
    assert printed[1:] == [line for line in printed[1:] if "seat.turn" in line]
    batch = printed[0].removeprefix("BATCH_ID=")
    assert main(["events", "ack", batch]) == 0
    assert main(["events", "wait", "--timeout", "0"]) == 1
    assert main(["events", "ack", "b0-none"]) == 1


def test_events_list_rejects_a_bad_duration(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["events", "list", "--since", "soon"]) == 2
    assert "like 90s" in capsys.readouterr().err


def test_handoff_journal_write_and_check(scratch_home: Path,
                                         capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["handoff", "journal", "spawned sbx-2"]) == 0
    assert main(["handoff", "check"]) == 1
    notes = scratch_home / "notes.md"
    notes.write_text("## In flight\n- none\n\n## Next\n- wait\n")
    assert main(["handoff", "write", "--notes", str(notes)]) == 0
    assert main(["handoff", "check"]) == 0
    assert "handoff ok" in capsys.readouterr().out


def test_daemon_status_with_nothing_running(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["daemon", "status"]) == 1
    out = capsys.readouterr().out
    assert "anvild: not running" in out
    assert "no loop has run yet" in out
