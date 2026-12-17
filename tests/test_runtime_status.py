from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from anvil.core import clock
from anvil.runtime import pane, status
from anvil.runtime.hooks import HookEvent
from anvil.runtime.records import Record

FIXTURES = Path(__file__).resolve().parent / "fixtures"
T0 = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)


def pane_view(name: str) -> pane.PaneView:
    return pane.parse((FIXTURES / "panes" / f"{name}.txt").read_text())


def hook_fixture(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / "hooks" / f"{name}.json").read_text())


def event(kind: str, seconds: float, payload: dict[str, Any] | None = None) -> HookEvent:
    at = clock.stamp(T0 + timedelta(seconds=seconds))
    return HookEvent(int(seconds * 1000), "s", kind, payload or {}, at)


def record(state: str, seconds: float) -> Record:
    return Record(pid=1, session_id="s", status=state, status_at=T0 + timedelta(seconds=seconds),
                  tmux="s:@0.%0")


def test_a_gone_tmux_session_is_gone() -> None:
    verdict = status.idle_verdict(False, [event("Stop", 1)], None, None)
    assert (verdict.status, verdict.source) == ("gone", "pane")


def test_stop_with_a_drawn_box_is_idle_from_hooks() -> None:
    events = [event("UserPromptSubmit", 0), event("Stop", 5, hook_fixture("stop-sentinel"))]
    verdict = status.idle_verdict(True, events, record("idle", 5), pane_view("idle-after-turn"))
    assert (verdict.status, verdict.source, verdict.has_draft) == ("idle", "hook", False)


def test_stop_before_the_box_is_drawn_is_not_idle() -> None:
    events = [event("Stop", 5)]
    verdict = status.idle_verdict(True, events, None, pane_view("waiting-ask-user-question"))
    assert verdict.status != "idle"


def test_a_tool_call_is_busy() -> None:
    events = [event("UserPromptSubmit", 0), event("PreToolUse", 1, {"tool_name": "Bash"})]
    verdict = status.idle_verdict(True, events, record("busy", 0), pane_view("busy-tool"))
    assert (verdict.status, verdict.source) == ("busy", "hook")


def test_stop_with_background_tasks_running_is_busy() -> None:
    payload = {"background_tasks": [{"id": "a1", "type": "subagent", "status": "running"}]}
    verdict = status.idle_verdict(True, [event("Stop", 3, payload)], None, pane_view("idle"))
    assert verdict.status == "busy"


def test_stop_with_only_finished_background_tasks_is_idle() -> None:
    payload = {"background_tasks": [{"id": "a1", "status": "completed"}]}
    verdict = status.idle_verdict(True, [event("Stop", 3, payload)], None, pane_view("idle"))
    assert verdict.status == "idle"


def test_ask_user_question_waits_with_the_question_as_snippet() -> None:
    ask = hook_fixture("pre-tool-use-ask-user-question")
    events = [event("UserPromptSubmit", 0), event("PreToolUse", 2, ask)]
    verdict = status.idle_verdict(True, events, record("waiting", 2),
                                  pane_view("waiting-ask-user-question"))
    assert verdict.status == "waiting"
    assert verdict.source == "hook"
    assert verdict.prompt_snippet == "Should the spike file be red or blue?"


def test_a_permission_notification_waits() -> None:
    notice = hook_fixture("notification-permission-prompt")
    verdict = status.idle_verdict(True, [event("Notification", 6, notice)], None,
                                  pane_view("waiting-ask-user-question"))
    assert verdict.status == "waiting"
    assert "red or blue" in verdict.prompt_snippet


def test_a_newer_idle_record_beats_an_older_waiting_hook() -> None:
    events = [event("PreToolUse", 2, hook_fixture("pre-tool-use-ask-user-question"))]
    verdict = status.idle_verdict(True, events, record("idle", 9), pane_view("idle"))
    assert (verdict.status, verdict.source) == ("idle", "record")


def test_an_older_record_does_not_beat_a_newer_hook() -> None:
    events = [event("UserPromptSubmit", 9)]
    verdict = status.idle_verdict(True, events, record("idle", 2), pane_view("busy-thinking"))
    assert (verdict.status, verdict.source) == ("busy", "hook")


def test_session_end_is_gone() -> None:
    verdict = status.idle_verdict(True, [event("SessionEnd", 4)], None, pane_view("idle"))
    assert verdict.status == "gone"


def test_session_start_without_a_box_is_booting() -> None:
    verdict = status.idle_verdict(True, [event("SessionStart", 0)], None,
                                  pane_view("trust-dialog"))
    assert verdict.status == "booting"


def test_record_alone_answers_when_no_hook_arrived() -> None:
    verdict = status.idle_verdict(True, [], record("busy", 1), pane_view("busy-tool"))
    assert (verdict.status, verdict.source) == ("busy", "record")


def test_pane_alone_answers_last() -> None:
    assert status.idle_verdict(True, [], None, pane_view("idle")).source == "pane"
    assert status.idle_verdict(True, [], None, pane_view("idle")).status == "idle"
    assert status.idle_verdict(True, [], None, pane_view("busy-tool")).status == "busy"
    waiting = status.idle_verdict(True, [], None, pane_view("waiting-ask-user-question"))
    assert waiting.status == "waiting"


def test_a_busy_footer_overrides_an_idle_hook() -> None:
    verdict = status.idle_verdict(True, [event("Stop", 1)], None, pane_view("busy-tool"))
    assert (verdict.status, verdict.source) == ("busy", "pane")


def test_a_draft_is_reported_with_any_status() -> None:
    verdict = status.idle_verdict(True, [event("Stop", 1)], None, pane_view("draft"))
    assert verdict.status == "idle"
    assert verdict.has_draft


def test_an_idle_notification_counts_as_idle() -> None:
    notice = hook_fixture("notification-idle-prompt")
    verdict = status.idle_verdict(True, [event("Stop", 1), event("Notification", 61, notice)],
                                  None, pane_view("idle"))
    assert verdict.status == "idle"


def test_last_stop_message_reads_the_sentinel() -> None:
    events = [event("Stop", 1, {"last_assistant_message": "work\nTASK_COMPLETE"})]
    assert status.last_stop_message(events) == "work\nTASK_COMPLETE"
    assert status.last_stop_message([event("UserPromptSubmit", 1)]) is None


def test_a_task_notification_prompt_is_not_a_delivery() -> None:
    wake = hook_fixture("user-prompt-submit-task-notification")
    assert status.is_self_wake(event("UserPromptSubmit", 1, wake))
    assert not status.is_self_wake(event("UserPromptSubmit", 1, {"prompt": "hello"}))
