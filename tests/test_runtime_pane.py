from __future__ import annotations

from pathlib import Path

import pytest

from anvil.runtime import pane

PANES = Path(__file__).resolve().parent / "fixtures" / "panes"


def view(name: str) -> pane.PaneView:
    return pane.parse((PANES / f"{name}.txt").read_text())


def test_idle_has_an_empty_box_and_no_busy_marker() -> None:
    seen = view("idle")
    assert seen.box_drawn
    assert seen.box_text == ""
    assert not seen.has_draft
    assert not seen.busy
    assert seen.dialog is None


def test_idle_after_a_turn_is_still_idle() -> None:
    seen = view("idle-after-turn")
    assert seen.box_drawn
    assert not seen.busy
    assert not seen.has_draft


@pytest.mark.parametrize("name", ["busy-thinking", "busy-tool"])
def test_a_running_turn_draws_an_empty_box_but_is_busy(name: str) -> None:
    seen = view(name)
    assert seen.box_drawn
    assert seen.box_text == ""
    assert seen.busy


def test_a_typed_draft_is_a_draft() -> None:
    seen = view("draft")
    assert seen.has_draft
    assert seen.box_text == "this is a draft the owner is typing"


def test_a_dim_placeholder_is_not_a_draft() -> None:
    seen = view("idle-dim-placeholder")
    assert seen.box_drawn
    assert not seen.has_draft
    assert seen.box_text.startswith("Try ")
    assert seen.box_all_dim


def test_wrapped_unsubmitted_text_is_read_whole() -> None:
    seen = view("unsubmitted-text")
    assert seen.has_draft
    assert seen.box_text.startswith("Reply with exactly: long-combined-ok.")
    assert seen.box_text.endswith("filler")
    assert len(seen.box_text.split()) > 80


def test_an_open_question_is_a_dialog_without_a_box() -> None:
    seen = view("waiting-ask-user-question")
    assert not seen.box_drawn
    assert seen.dialog == "question"
    assert "Should the spike file be red or blue?" in seen.dialog_text


def test_the_trust_dialog_is_recognised() -> None:
    seen = view("trust-dialog")
    assert seen.dialog == "trust"
    assert not seen.box_drawn


def test_transcript_saving_off_is_flagged() -> None:
    assert view("transcript-saving-off").transcript_saving_off
    assert not view("idle").transcript_saving_off


def test_strip_removes_sgr_and_osc8() -> None:
    raw = "\x1b[38;5;248m⏺ \x1b]8;id=x;file:///tmp/a\x1b\\/tmp/a\x1b]8;;\x1b\\ done\x1b[39m"
    assert pane.strip(raw) == "⏺ /tmp/a done"


def test_dim_segments_are_tracked_across_resets() -> None:
    segments = pane.segments("a\x1b[2mdim\x1b[0mlit\x1b[2mx\x1b[22my")
    assert segments == [("a", False), ("dim", True), ("lit", False), ("x", True), ("y", False)]


def test_an_empty_capture_has_no_box() -> None:
    seen = pane.parse("")
    assert not seen.box_drawn
    assert not seen.busy
    assert seen.dialog is None


def test_many_lines_after_the_last_rule_mean_no_box() -> None:
    rule = "─" * 40
    text = "\n".join([rule, "❯ ", rule, *[f"line {i}" for i in range(8)]])
    assert not pane.parse(text).box_drawn


def test_normalised_text_ignores_wrapping() -> None:
    assert pane.same_text("a b  c\nd", "a b c d")
    assert not pane.same_text("a b", "a c")
