from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from anvil.briefs import phrases
from anvil.briefs.document import BriefDocument

Severity = Literal["error", "warning", "info"]
Scope = Literal["all", "code", "bug", "reading"]
EVIDENCE_DAYS = 30
SEVERITY_ORDER: dict[str, int] = {"error": 0, "warning": 1, "info": 2}


@dataclass(frozen=True)
class Finding:
    rule: str
    severity: Severity
    message: str


@dataclass(frozen=True)
class Context:
    now: datetime


Check = Callable[[BriefDocument, Context], str | None]


@dataclass(frozen=True)
class Rule:
    name: str
    severity: Severity
    scope: Scope
    check: Check

    def applies(self, document: BriefDocument) -> bool:
        if self.scope == "all":
            return True
        if self.scope == "code":
            return document.is_code
        if self.scope == "bug":
            return document.profile == "bug"
        return document.is_reading


def _merge_grants(text: str) -> list[str]:
    cleaned = phrases.without_conflicts(text)
    return [s.strip() for s in phrases.sentences(cleaned)
            if not phrases.negated(s) and any(p.search(s) for p in phrases.MERGE_GRANTS)]


def check_no_merge(document: BriefDocument, _context: Context) -> str | None:
    cleaned = phrases.without_conflicts(document.body)
    says_no = any(phrases.negated(s) and phrases.MERGE_WORD.search(s)
                  for s in phrases.sentences(cleaned))
    return None if says_no else "say that the worker does not merge (e.g. \"You never merge.\")"


def check_merge_contradiction(document: BriefDocument, _context: Context) -> str | None:
    grants = _merge_grants(document.body)
    return f"grants a merge: \"{grants[0]}\"" if grants else None


def check_acceptance(document: BriefDocument, _context: Context) -> str | None:
    section = document.section(*phrases.ACCEPTANCE_SECTIONS)
    if section is None:
        return "add an Acceptance (or Deliverables/Scope) section with a list of checks"
    return None if section.items else f"the {section.title} section has no list item"


def check_reproduction(document: BriefDocument, _context: Context) -> str | None:
    section = document.section(*phrases.REPRODUCTION_SECTIONS)
    if section is None:
        return "a bug brief needs a Reproduction section"
    if not section.items and not phrases.COMMAND.search(section.body):
        return "the Reproduction section needs a step or a command"
    if not phrases.ON_BASE.search(section.body):
        return "reproduce on origin/<base> first"
    if not phrases.STOP_WORD.search(section.body):
        return "say to STOP and report when it does not reproduce"
    return None


def check_evidence_date(document: BriefDocument, context: Context) -> str | None:
    if check_reproduction(document, context) is None:
        return None
    oldest = context.now - timedelta(days=EVIDENCE_DAYS)
    for found in phrases.ISO_DATE.finditer(document.body):
        try:
            seen = datetime(int(found["y"]), int(found["m"]), int(found["d"]), tzinfo=UTC)
        except ValueError:
            continue
        if oldest <= seen <= context.now:
            return None
    return (f"name evidence dated within {EVIDENCE_DAYS} days (YYYY-MM-DD), "
            "or make the brief reproduction-first")


def check_builds_on(document: BriefDocument, _context: Context) -> str | None:
    section = document.section(*phrases.BUILDS_ON_SECTIONS)
    if section is None or not section.has_content:
        return "add a Builds on section: the ADR, ticket, PR, path or module, or why it is new"
    if not phrases.BUILDS_ON_EVIDENCE.search(section.body):
        return "Builds on should name a path, module, ADR, ticket or PR, or say why it is new"
    return None


def check_reuse_search(document: BriefDocument, _context: Context) -> str | None:
    section = document.section(*phrases.SEARCHED_SECTIONS)
    if section is None or not section.has_content:
        return "add a Searched section: what was searched for existing code and tickets"
    return None


def check_verify_first(document: BriefDocument, _context: Context) -> str | None:
    section = document.section(*phrases.VERIFY_FIRST_SECTIONS)
    if section is None:
        return "add a VERIFY FIRST section with a command or file:line to check"
    if phrases.COMMAND.search(section.body) or phrases.FILE_LINE.search(section.body):
        return None
    return "VERIFY FIRST needs a command or a file:line"


def check_stop_condition(document: BriefDocument, _context: Context) -> str | None:
    if any(pattern.search(document.body) for pattern in phrases.STOP_CONDITION):
        return None
    return "say when to STOP and report"


def check_wip_limits(document: BriefDocument, _context: Context) -> str | None:
    if phrases.ONE_PR.search(document.body) and phrases.SIZE_CAP.search(document.body):
        return None
    return "state one open PR and a size cap (files or lines)"


def check_reading_writes_code(document: BriefDocument, _context: Context) -> str | None:
    asks = [s.strip() for s in phrases.sentences(document.body)
            if not phrases.negated(s) and any(p.search(s) for p in phrases.CODE_WORK)]
    return f"a reading brief asks for code work: \"{asks[0]}\"" if asks else None


RULES: tuple[Rule, ...] = (
    Rule("no-merge", "error", "all", check_no_merge),
    Rule("merge-contradiction", "error", "all", check_merge_contradiction),
    Rule("acceptance", "error", "all", check_acceptance),
    Rule("reproduction", "error", "bug", check_reproduction),
    Rule("evidence-date", "error", "bug", check_evidence_date),
    Rule("builds-on", "error", "code", check_builds_on),
    Rule("reuse-search", "error", "code", check_reuse_search),
    Rule("verify-first", "warning", "code", check_verify_first),
    Rule("stop-condition", "info", "all", check_stop_condition),
    Rule("wip-limits", "info", "code", check_wip_limits),
    Rule("reading-writes-code", "error", "reading", check_reading_writes_code),
)


def lint(document: BriefDocument, *, now: datetime | None = None) -> list[Finding]:
    context = Context(now=now or datetime.now(UTC))
    findings = [Finding(rule.name, rule.severity, message) for rule in RULES
                if rule.applies(document) and (message := rule.check(document, context))]
    return sorted(findings, key=lambda f: SEVERITY_ORDER[f.severity])


def errors(findings: list[Finding]) -> list[Finding]:
    return [f for f in findings if f.severity == "error"]
