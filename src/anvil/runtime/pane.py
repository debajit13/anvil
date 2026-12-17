from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

Dialog = Literal["question", "trust"]

OSC = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
SGR = re.compile(r"\x1b\[([0-9;:]*)m")
OTHER_CSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-ln-z]")
PROMPT_MARK = "❯"
RULE_CHAR = "─"
MIN_RULE = 10
MAX_FOOTER_LINES = 5
BUSY_MARKERS = ("esc to interrupt",)
QUESTION_MARKERS = ("enter to select", "to navigate")
TRUST_MARKERS = ("Accessing workspace:", "trust this folder")
SAVING_OFF = "Transcript saving is off"
DIM_ON = 2
DIM_OFF = (0, 22)


@dataclass(frozen=True)
class PaneView:
    lines: tuple[str, ...]
    box_drawn: bool
    box_text: str
    box_all_dim: bool
    busy: bool
    dialog: Dialog | None
    dialog_text: str
    transcript_saving_off: bool

    @property
    def has_draft(self) -> bool:
        return self.box_drawn and bool(self.box_text.strip()) and not self.box_all_dim


def strip(raw: str) -> str:
    return OTHER_CSI.sub("", SGR.sub("", OSC.sub("", raw)))


def segments(raw: str) -> list[tuple[str, bool]]:
    text = OTHER_CSI.sub("", OSC.sub("", raw))
    found: list[tuple[str, bool]] = []
    dim = False
    position = 0
    for match in SGR.finditer(text):
        if match.start() > position:
            found.append((text[position:match.start()], dim))
        dim = _apply_sgr(dim, match.group(1))
        position = match.end()
    if position < len(text):
        found.append((text[position:], dim))
    return found


def _apply_sgr(dim: bool, params: str) -> bool:
    codes = [int(p) for p in re.split(r"[;:]", params) if p.isdigit()] or [0]
    for code in codes:
        if code == DIM_ON:
            dim = True
        elif code in DIM_OFF:
            dim = False
    return dim


def is_rule(plain: str) -> bool:
    body = plain.strip()
    return len(body) >= MIN_RULE and set(body) == {RULE_CHAR}


def same_text(left: str, right: str) -> bool:
    return _squash(left) == _squash(right)


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def parse(capture: str) -> PaneView:
    raw_lines = capture.splitlines()
    while raw_lines and not strip(raw_lines[-1]).strip():
        raw_lines.pop()
    plain = [strip(line) for line in raw_lines]
    joined = "\n".join(plain)
    box = _find_box(plain)
    footer = plain[box[1] + 1:] if box else plain[-3:]
    busy = any(marker in line for line in footer for marker in BUSY_MARKERS)
    dialog, dialog_text = (None, "") if box else _find_dialog(plain)
    text, all_dim = _box_text(raw_lines, box) if box else ("", False)
    return PaneView(lines=tuple(plain), box_drawn=box is not None, box_text=text,
                    box_all_dim=all_dim, busy=busy, dialog=dialog, dialog_text=dialog_text,
                    transcript_saving_off=SAVING_OFF in joined)


def _find_box(plain: list[str]) -> tuple[int, int] | None:
    rules = [i for i, line in enumerate(plain) if is_rule(line)]
    if len(rules) < 2:
        return None
    top, bottom = rules[-2], rules[-1]
    footer = [line for line in plain[bottom + 1:] if line.strip()]
    if bottom - top < 2 or len(footer) > MAX_FOOTER_LINES:
        return None
    if not plain[top + 1].lstrip().startswith(PROMPT_MARK):
        return None
    return top, bottom


def _box_text(raw: list[str], box: tuple[int, int]) -> tuple[str, bool]:
    top, bottom = box
    parts: list[tuple[str, bool]] = []
    for index, line in enumerate(raw[top + 1:bottom]):
        line_segments = segments(line)
        if index == 0:
            line_segments = _drop_prompt_mark(line_segments)
        parts.extend(line_segments)
        parts.append((" ", False))
    text = " ".join("".join(s for s, _ in parts).split())
    visible = [dim for s, dim in parts if s.strip()]
    return text, bool(visible) and all(visible)


def _drop_prompt_mark(line_segments: list[tuple[str, bool]]) -> list[tuple[str, bool]]:
    kept: list[tuple[str, bool]] = []
    dropped = False
    for text, dim in line_segments:
        shown = text
        if not dropped and PROMPT_MARK in text:
            shown = text.split(PROMPT_MARK, 1)[1]
            dropped = True
        kept.append((shown, dim))
    return kept


def _find_dialog(plain: list[str]) -> tuple[Dialog | None, str]:
    tail = plain[-30:]
    if not tail:
        return None, ""
    joined = "\n".join(tail)
    if all(marker in joined for marker in TRUST_MARKERS):
        return "trust", _after_last_rule(tail)
    if any(marker in tail[-1] for marker in QUESTION_MARKERS):
        return "question", _after_last_rule(tail)
    return None, ""


def _after_last_rule(lines: list[str]) -> str:
    rules = [i for i, line in enumerate(lines) if is_rule(line)]
    start = rules[-1] + 1 if rules else 0
    return "\n".join(line.strip() for line in lines[start:] if line.strip())
