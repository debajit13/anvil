from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from anvil.briefs import phrases
from anvil.briefs.document import BriefDocument
from anvil.briefs.rules import Finding, errors

Verdict = Literal["SPAWNABLE", "READ"]


@dataclass(frozen=True)
class BriefVerdict:
    verdict: Verdict
    reasons: tuple[str, ...]

    @property
    def summary(self) -> str:
        why = "; ".join(self.reasons)
        return f"{self.verdict} ({why})" if why else self.verdict


def risk_areas(document: BriefDocument) -> list[str]:
    return [area for area, pattern in phrases.RISK_AREAS.items() if pattern.search(document.body)]


def decide(document: BriefDocument, findings: list[Finding]) -> BriefVerdict:
    reasons = [f"touches {area}" for area in risk_areas(document)]
    reasons += [f"lint error: {f.rule}" for f in errors(findings)]
    return BriefVerdict("READ" if reasons else "SPAWNABLE", tuple(reasons))
