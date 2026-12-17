from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from typing import Any, Literal, cast

Severity = Literal["blocker", "should", "nit"]
SEVERITIES: tuple[Severity, ...] = ("blocker", "should", "nit")
FENCE = re.compile(r"```(?:json)?\s*(\{.*\})\s*```", re.S)


class ParseError(Exception):
    pass


@dataclass(frozen=True)
class Finding:
    severity: Severity
    path: str
    line: int | None
    claim: str
    fix: str = ""

    @property
    def blocks(self) -> bool:
        return self.severity in ("blocker", "should")

    def where(self) -> str:
        return f"{self.path}:{self.line}" if self.line else self.path


@dataclass(frozen=True)
class Acceptance:
    line: str
    met: bool
    evidence: str = ""


@dataclass(frozen=True)
class Answer:
    verdict: Literal["pass", "changes"]
    summary: str
    findings: tuple[Finding, ...]
    acceptance: tuple[Acceptance, ...]
    claimed: str

    def findings_json(self) -> str:
        return json.dumps([asdict(f) for f in self.findings])


def _object(text: str) -> dict[str, Any]:
    stripped = text.strip()
    candidates = [stripped]
    fenced = FENCE.search(stripped)
    if fenced:
        candidates.insert(0, fenced.group(1))
    first, last = stripped.find("{"), stripped.rfind("}")
    if 0 <= first < last:
        candidates.append(stripped[first:last + 1])
    for candidate in candidates:
        try:
            value: Any = json.loads(candidate)
        except ValueError:
            continue
        if isinstance(value, dict):
            return cast(dict[str, Any], value)
    raise ParseError("the review answer is not a JSON object")


def _finding(item: object) -> Finding:
    if not isinstance(item, dict):
        raise ParseError("a finding is not an object")
    raw = cast(dict[str, Any], item)
    severity = raw.get("severity")
    if severity not in SEVERITIES:
        raise ParseError(f"a finding has severity {severity!r}")
    path, claim = raw.get("path"), raw.get("claim")
    if not isinstance(path, str) or not path or not isinstance(claim, str) or not claim:
        raise ParseError("a finding needs a path and a claim")
    line = raw.get("line")
    fix = raw.get("fix")
    return Finding(severity, path, line if isinstance(line, int) and line > 0 else None, claim,
                   fix if isinstance(fix, str) else "")


def _acceptance(item: object) -> Acceptance:
    raw = cast(dict[str, Any], item) if isinstance(item, dict) else {}
    if not isinstance(raw.get("line"), str) or not isinstance(raw.get("met"), bool):
        raise ParseError("an acceptance entry needs a line and met: true|false")
    evidence = raw.get("evidence")
    return Acceptance(raw["line"], raw["met"], evidence if isinstance(evidence, str) else "")


def parse(text: str) -> Answer:
    data = _object(text)
    claimed = data.get("verdict")
    if claimed not in ("pass", "changes"):
        raise ParseError(f"verdict is {claimed!r}, not pass or changes")
    summary = data.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        raise ParseError("the summary is missing")
    raw_findings = data.get("findings", [])
    raw_acceptance = data.get("acceptance", [])
    if not isinstance(raw_findings, list) or not isinstance(raw_acceptance, list):
        raise ParseError("findings and acceptance must be lists")
    findings = tuple(_finding(f) for f in cast(list[object], raw_findings))
    acceptance = tuple(_acceptance(a) for a in cast(list[object], raw_acceptance))
    return Answer(verdict_of(findings, acceptance), summary.strip(), findings, acceptance,
                  claimed)


def verdict_of(findings: tuple[Finding, ...],
               acceptance: tuple[Acceptance, ...]) -> Literal["pass", "changes"]:
    if any(f.blocks for f in findings) or any(not a.met for a in acceptance):
        return "changes"
    return "pass"
