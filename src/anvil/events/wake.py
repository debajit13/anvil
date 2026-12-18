from __future__ import annotations

import re
from dataclasses import dataclass
from fnmatch import fnmatchcase
from typing import Literal

Verdict = Literal["wake", "digest", "log"]
VERDICTS: tuple[Verdict, ...] = ("wake", "digest", "log")
DEFAULT: Verdict = "wake"


@dataclass(frozen=True)
class Rule:
    verdict: Verdict
    kind: str = "*"
    source: str = "*"
    text: re.Pattern[str] | None = None

    def matches(self, source: str, kind: str, text: str) -> bool:
        return (fnmatchcase(kind, self.kind) and fnmatchcase(source, self.source)
                and (self.text is None or self.text.search(text) is not None))


RULES: tuple[Rule, ...] = (
    Rule("log", kind="seat.dispatched"),
    Rule("log", kind="seat.state"),
    Rule("log", kind="seat.reaped"),
    Rule("log", kind="seat.resumed"),
    Rule("log", kind="seat.continued"),
    Rule("log", kind="seat.wait_met"),
    Rule("log", kind="daemon.*"),
    Rule("log", kind="loop.recovered"),
    Rule("log", kind="ledger.*"),
    Rule("digest", kind="ask.delivered"),
    Rule("log", kind="ask.filed"),
    Rule("digest", kind="pool.eased"),
    Rule("log", kind="pr.head"),
    Rule("log", kind="pr.ci"),
    Rule("log", kind="pr.note"),
    Rule("log", kind="pr.rebuild"),
    Rule("log", kind="pr.comment"),
    Rule("log", kind="review.posted"),
    Rule("log", kind="review.started"),
    Rule("log", kind="merge.refused"),
    Rule("digest", kind="seat.waiting.reminder"),
    Rule("digest", kind="seat.unsent"),
    Rule("log", kind="seat.gone", text=re.compile(r"^\S+ \[merged\]")),
    Rule("log", kind="pr.review", text=re.compile(r"^commented by \S+ on \S+: \(no text\)$")),
    Rule("wake", kind="coord.context"),
    Rule("wake", kind="seat.turn"),
    Rule("wake", kind="seat.question"),
    Rule("wake", kind="seat.waiting"),
    Rule("wake", kind="seat.gone"),
    Rule("wake", kind="seat.broken"),
    Rule("wake", kind="seat.api_error"),
    Rule("wake", kind="seat.limit"),
    Rule("wake", kind="issue.comment"),
    Rule("wake", kind="loop.failing"),
    Rule("wake", kind="pr.merged"),
    Rule("wake", kind="ask.answered"),
    Rule("wake", kind="pool.changed"),
    Rule("wake", kind="account.logged_out"),
    Rule("wake", kind="account.unreadable"),
    Rule("wake", kind="seat.unreapable"),
    Rule("wake", kind="pr.closed"),
    Rule("wake", kind="pr.review"),
    Rule("wake", kind="pr.stuck"),
    Rule("wake", kind="merge.failed"),
    Rule("wake", kind="review.error"),
    Rule("wake", kind="review.round_cap"),
)


def verdict_for(source: str, kind: str, text: str,
                rules: tuple[Rule, ...] = RULES) -> Verdict:
    for rule in rules:
        if rule.matches(source, kind, text):
            return rule.verdict
    return DEFAULT
