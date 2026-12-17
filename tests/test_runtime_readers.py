from __future__ import annotations

import io as stdio
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

import pytest

from anvil.core import db, paths
from anvil.fleet import seats
from anvil.runtime import hook, hooks, records, statusline, transcript

FIXTURES = Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def home(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path / "home"))
    conn = db.open_db()
    db.migrate(conn)
    conn.close()
    return tmp_path / "home"


def test_the_fixture_transcript_counts_messages_by_id() -> None:
    lines = (FIXTURES / "transcripts" / "one-turn-two-tools.jsonl").read_text().splitlines()
    summary = transcript.summarize(lines)
    assert summary.assistant_count == 2
    assert summary.last_text == "TASK_COMPLETE"
    assert summary.declared_done
    assert summary.human_prompts[0].startswith("Use the Bash tool")


def test_the_sentinel_must_stand_on_its_own_line() -> None:
    assert transcript.has_sentinel("done\nTASK_COMPLETE\n")
    assert not transcript.has_sentinel("I will print TASK_COMPLETE later")


def test_sidechain_and_task_notification_records_are_ignored() -> None:
    lines = [
        json.dumps({"type": "assistant", "isSidechain": True,
                    "message": {"id": "m1", "content": [{"type": "text", "text": "sub"}]}}),
        json.dumps({"type": "user", "origin": {"kind": "task-notification"},
                    "message": {"content": "<task-notification>x"}}),
        json.dumps({"type": "user", "message": {"content": "typed"}}),
        "not json",
    ]
    summary = transcript.summarize(lines)
    assert summary.assistant_count == 0
    assert summary.human_prompts == ("typed",)


def test_the_reader_reparses_only_when_the_file_changes(tmp_path: Path) -> None:
    path = tmp_path / "t.jsonl"
    reader = transcript.TranscriptReader(path)
    assert reader.summary().assistant_count == 0
    record: dict[str, object] = {"type": "assistant", "message": {"id": "a", "content": []}}
    path.write_text(json.dumps(record) + "\n")
    assert reader.summary().assistant_count == 1
    first = reader.summary()
    assert reader.summary() is first


def test_project_key_matches_the_observed_layout(tmp_path: Path) -> None:
    target = tmp_path / "launch"
    target.mkdir()
    key = transcript.project_key(target)
    assert key.startswith("-")
    assert "/" not in key
    assert key.endswith("-launch")


def test_a_record_is_found_by_session_and_dead_pids_are_ignored(tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    for name in ("idle", "busy"):
        shutil.copy(FIXTURES / "records" / f"{name}.json", sessions / f"{name}.json")
    wanted = json.loads((FIXTURES / "records" / "busy.json").read_text())["sessionId"]
    found = records.find(wanted, tmp_path, alive=lambda _pid: True)
    assert found is not None
    assert found.status in ("busy", "idle")
    assert records.find(wanted, tmp_path, alive=lambda _pid: False) is None
    assert records.find("no-such-session", tmp_path, alive=lambda _pid: True) is None


def test_a_broken_record_is_skipped(tmp_path: Path) -> None:
    (tmp_path / "sessions").mkdir()
    (tmp_path / "sessions" / "1.json").write_text("{not json")
    assert records.find("x", tmp_path, alive=lambda _pid: True) is None


def test_the_hook_writes_one_trimmed_row(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    payload = json.loads((FIXTURES / "hooks" / "post-tool-use-bash.json").read_text())
    payload["tool_response"] = {"stdout": "x" * 50_000}
    monkeypatch.setattr(sys, "stdin", stdio.StringIO(json.dumps(payload)))
    assert hook.main(["PostToolUse"]) == 0
    conn = db.open_db()
    events = hooks.events_for(conn, payload["session_id"])
    assert [e.event for e in events] == ["PostToolUse"]
    assert "tool_response" not in events[0].payload


def test_the_hook_never_fails_into_claude_code(home: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "stdin", stdio.StringIO("[1, 2]"))
    assert hook.main(["Stop"]) == 0
    assert "not a JSON object" in (home / "logs" / "hook-errors.log").read_text()


def test_a_huge_tool_input_is_truncated() -> None:
    trimmed = hook.trim({"tool_input": {"content": "y" * 40_000}, "session_id": "s"})
    assert trimmed["tool_input"] == {"_truncated": len(json.dumps({"content": "y" * 40_000}))}


def test_statusline_stores_a_reading_and_prints_a_line(home: Path,
                                                       monkeypatch: pytest.MonkeyPatch,
                                                       capsys: pytest.CaptureFixture[str]) -> None:
    payload = {"session_id": "s1", "rate_limits": {
        "five_hour": {"used_percentage": 21, "resets_at": 1797499800},
        "seven_day": {"used_percentage": 14, "resets_at": 1797616800}},
        "context_window": {"used_percentage": 22, "total_input_tokens": 61674},
        "cost": {"total_cost_usd": 0.009}}
    monkeypatch.setattr(sys, "stdin", stdio.StringIO(json.dumps(payload)))
    assert statusline.main() == 0
    assert capsys.readouterr().out.strip() == "anvil · ctx 22% · 5h 21% · 7d 14%"
    row = db.open_db().execute("SELECT * FROM seat_readings WHERE session_id = 's1'").fetchone()
    assert (row["five_hour_pct"], row["seven_day_pct"], row["context_tokens"]) == (21, 14, 61674)
    assert row["five_hour_resets"] == "2026-12-17T09:30:00Z"


def test_settings_document_registers_every_event_and_turns_remote_control_off() -> None:
    document = hooks.settings_document("/venv/bin/python")
    assert set(document["hooks"]) == set(hooks.EVENTS)
    assert document["hooks"]["PreToolUse"][0]["matcher"] == "*"
    command = document["hooks"]["Stop"][0]["hooks"][0]["command"]
    assert command == "/venv/bin/python -I -m anvil.runtime.hook Stop"
    assert document["remoteControlAtStartup"] is False
    assert document["statusLine"]["command"].endswith("-m anvil.runtime.statusline")


def test_the_hook_process_starts_within_budget(home: Path) -> None:
    payload = (FIXTURES / "hooks" / "stop-sentinel.json").read_bytes()
    env = {**os.environ, paths.HOME_ENV: str(home)}
    timings: list[float] = []
    for _ in range(7):
        started = time.perf_counter()
        subprocess.run([sys.executable, "-I", "-m", hook.__name__, "Stop"], input=payload,
                       env=env, check=True, capture_output=True)
        timings.append((time.perf_counter() - started) * 1000)
    assert statistics.median(timings) < 50


def _assistant(text: str, **extra: object) -> str:
    record = {"type": "assistant", "uuid": f"r-{text[:4]}",
              "message": {"id": f"m-{text[:4]}", "content": [{"type": "text", "text": text}]},
              **extra}
    return json.dumps(record)


def test_the_newest_turn_on_an_api_error_is_a_stop() -> None:
    lines = [_assistant("working on it"),
             _assistant("API Error: 529 Overloaded", isApiErrorMessage=True)]
    stop = transcript.summarize(lines).api_stop
    assert stop is not None
    assert (stop.kind, stop.record, stop.text) == ("error", "r-API ", "API Error: 529 Overloaded")


def test_a_usage_limit_refusal_is_a_limit_stop() -> None:
    lines = [_assistant("limit reached", isApiErrorMessage=True,
                        quotaLimits={"status": "rejected", "resetsAt": 1})]
    stop = transcript.summarize(lines).api_stop
    assert stop is not None
    assert stop.kind == "limit"


def test_a_later_good_turn_ends_the_stop() -> None:
    lines = [_assistant("API Error", isApiErrorMessage=True), _assistant("back again")]
    assert transcript.summarize(lines).api_stop is None


def _pre_tool(command: str, session: str = "s-guard") -> str:
    return json.dumps({"session_id": session, "hook_event_name": "PreToolUse",
                       "tool_name": "Bash", "tool_input": {"command": command}, "cwd": "/"})


def test_the_hook_refuses_a_merge_with_the_deny_document(
        home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "stdin", stdio.StringIO(_pre_tool("gh pr merge 5 --squash")))
    assert hook.main(["PreToolUse"]) == 0
    answer = json.loads(capsys.readouterr().out)["hookSpecificOutput"]
    assert answer["permissionDecision"] == "deny"
    assert answer["permissionDecisionReason"].startswith("Anvil: Workers never merge")
    assert [e.event for e in hooks.events_for(db.open_db(), "s-guard")] == ["PreToolUse"]


def test_the_hook_uses_the_seat_branch_for_force_pushes(
        home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    seats.create(db.open_db(), uuid="s-guard", label="w1", workdir="/", model="m", effort="",
                 brief_path="/b", brief_sha="s", placement={"branch": "SBX-1-x", "base": "dev"})
    monkeypatch.setattr(sys, "stdin",
                        stdio.StringIO(_pre_tool("git push --force origin SBX-1-x")))
    hook.main(["PreToolUse"])
    assert capsys.readouterr().out == ""
    monkeypatch.setattr(sys, "stdin", stdio.StringIO(_pre_tool("git push origin dev")))
    hook.main(["PreToolUse"])
    assert "default branch `dev`" in capsys.readouterr().out


def test_the_hook_stays_quiet_for_ordinary_commands(
        home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setattr(sys, "stdin", stdio.StringIO(_pre_tool("python -m pytest -q")))
    assert hook.main(["PreToolUse"]) == 0
    assert capsys.readouterr().out == ""


def test_a_refusing_hook_process_stays_within_budget(home: Path) -> None:
    payload = _pre_tool("gh pr merge 5").encode()
    child_vars = {**os.environ, paths.HOME_ENV: str(home)}
    timings: list[float] = []
    for _ in range(7):
        started = time.perf_counter()
        done = subprocess.run([sys.executable, "-I", "-m", hook.__name__, "PreToolUse"],
                              input=payload, env=child_vars, check=True, capture_output=True)
        timings.append((time.perf_counter() - started) * 1000)
        assert b'"deny"' in done.stdout
    assert statistics.median(timings) < 50
