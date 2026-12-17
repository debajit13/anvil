from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from anvil.core import clock, jsonish
from anvil.core.jsonish import Obj
from anvil.runtime.hooks import HookEvent
from anvil.runtime.pane import PaneView
from anvil.runtime.records import Record

Status = Literal["idle", "busy", "waiting", "shell", "booting", "gone"]
Source = Literal["hook", "record", "pane"]
Leaning = Literal["idle", "busy", "waiting", "booting", "gone"]

SELF_WAKE_PREFIX = "<task-notification>"
QUESTION_TOOL = "AskUserQuestion"
BUSY_EVENTS = frozenset({"UserPromptSubmit", "PreToolUse", "PostToolUse", "SubagentStop"})
RUNNING_TASK_STATES = frozenset({"running", "pending", "queued"})
RECORD_LEANINGS: dict[str, Leaning] = {"idle": "idle", "busy": "busy", "waiting": "waiting"}
NOTIFICATION_LEANINGS: dict[str, Leaning] = {"permission_prompt": "waiting",
                                             "idle_prompt": "idle"}
SNIPPET_CHARS = 200


@dataclass(frozen=True)
class Verdict:
    status: Status
    has_draft: bool
    source: Source
    prompt_snippet: str = ""


@dataclass(frozen=True)
class Reading:
    leaning: Leaning
    at: datetime | None
    snippet: str = ""


def is_self_wake(event: HookEvent) -> bool:
    return event.event == "UserPromptSubmit" and event.prompt.startswith(SELF_WAKE_PREFIX)


def last_stop_message(events: list[HookEvent]) -> str | None:
    for event in reversed(events):
        if event.event == "Stop":
            return jsonish.text(event.payload, "last_assistant_message")
    return None


def question_text(payload: Obj) -> str:
    questions = jsonish.items(jsonish.obj(payload, "tool_input"), "questions")
    first = jsonish.as_obj(questions[0]) if questions else {}
    return jsonish.text(first, "question")[:SNIPPET_CHARS]


def _running_tasks(payload: Obj) -> bool:
    return any(jsonish.text(jsonish.as_obj(task), "status", "running") in RUNNING_TASK_STATES
               for task in jsonish.items(payload, "background_tasks"))


def _is_question(event: HookEvent) -> bool:
    return event.event == "PreToolUse" and event.tool_name == QUESTION_TOOL


def _leaning(event: HookEvent) -> Leaning | None:
    kind = event.event
    if kind == "SessionEnd":
        return "gone"
    if kind == "Stop":
        return "busy" if _running_tasks(event.payload) else "idle"
    if kind == "Notification":
        return NOTIFICATION_LEANINGS.get(event.notification_type)
    if _is_question(event):
        return "waiting"
    if kind in BUSY_EVENTS:
        return "busy"
    return "booting" if kind == "SessionStart" else None


def hook_reading(events: list[HookEvent]) -> Reading | None:
    question = next((question_text(e.payload) for e in reversed(events) if _is_question(e)), "")
    for event in reversed(events):
        leaning = _leaning(event)
        if leaning is not None:
            snippet = question if leaning == "waiting" else ""
            return Reading(leaning, clock.parse(event.at), snippet)
    return None


def record_reading(record: Record | None) -> Reading | None:
    leaning = RECORD_LEANINGS.get(record.status) if record else None
    return Reading(leaning, record.status_at) if record and leaning else None


def _newer(record: Reading, hook: Reading) -> bool:
    return bool(record.at and hook.at and record.at > hook.at)


def idle_verdict(tmux_alive: bool, events: list[HookEvent], record: Record | None,
                 view: PaneView | None) -> Verdict:
    if not tmux_alive:
        return Verdict("gone", False, "pane")
    hook = hook_reading(events)
    from_record = record_reading(record)
    if hook and not (from_record and _newer(from_record, hook)):
        return _settle(hook, "hook", view)
    if from_record:
        return _settle(from_record, "record", view)
    return _from_pane(view)


def _settle(chosen: Reading, source: Source, view: PaneView | None) -> Verdict:
    draft = bool(view and view.has_draft)
    if chosen.leaning in ("gone", "waiting"):
        snippet = chosen.snippet or _pane_snippet(view)
        return Verdict(chosen.leaning, draft and chosen.leaning != "gone", source,
                       snippet if chosen.leaning == "waiting" else "")
    if chosen.leaning == "busy" or (view and view.busy):
        return Verdict("busy", draft, source if chosen.leaning == "busy" else "pane")
    if view and view.dialog == "question":
        return Verdict("waiting", draft, "pane", _pane_snippet(view))
    if view and view.box_drawn:
        return Verdict("idle", draft, source)
    return Verdict("booting" if chosen.leaning == "booting" else "busy", draft, source)


def _pane_snippet(view: PaneView | None) -> str:
    return (view.dialog_text if view else "")[:SNIPPET_CHARS]


def _from_pane(view: PaneView | None) -> Verdict:
    if view is None:
        return Verdict("booting", False, "pane")
    status: Status = "booting"
    if view.dialog == "question":
        status = "waiting"
    elif view.busy:
        status = "busy"
    elif view.box_drawn:
        status = "idle"
    snippet = _pane_snippet(view) if status == "waiting" else ""
    return Verdict(status, view.has_draft, "pane", snippet)
