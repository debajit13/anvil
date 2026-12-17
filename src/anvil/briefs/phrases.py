from __future__ import annotations

import re

NOCASE = re.IGNORECASE

SENTENCE_BREAK = re.compile(r"(?<=[.!?;])\s+|\n+")
NEGATION = re.compile(r"\b(?:not|never|no|nothing|don't|doesn't|won't|cannot|can't|without)\b"
                      r"|\bdo not\b|\bmust not\b", NOCASE)
MERGE_CONFLICT = re.compile(r"\bmerge[\s-]+conflicts?\b", NOCASE)

MERGE_WORD = re.compile(r"\bmerg(?:e|es|ing)\b", NOCASE)
MERGE_GRANTS = (
    re.compile(r"\bgh\s+pr\s+merge\b", NOCASE),
    re.compile(r"\bmerge\s+(?:the|this|your|it|that)\b", NOCASE),
    re.compile(r"\b(?:you may|you can|feel free to|go ahead and|please)\s+merge\b", NOCASE),
    re.compile(r"\bself-?merge\b", NOCASE),
    re.compile(r"\bauto-?merge\s+(?:it|the|this)\b", NOCASE),
)

ACCEPTANCE_SECTIONS = ("acceptance", "deliverables", "scope", "done when")
REPRODUCTION_SECTIONS = ("reproduc", "steps to reproduce", "repro")
BUILDS_ON_SECTIONS = ("builds on",)
SEARCHED_SECTIONS = ("searched", "reuse search")
VERIFY_FIRST_SECTIONS = ("verify first",)

COMMAND = re.compile(r"`[^`\n]+`")
FILE_LINE = re.compile(r"[\w./-]+\.\w+:\d+")
ON_BASE = re.compile(r"\borigin/[\w./-]+", NOCASE)
STOP_WORD = re.compile(r"\bstop\b", NOCASE)
STOP_CONDITION = (
    re.compile(r"\bSTOP\b"),
    re.compile(r"\bstop\s+(?:and|to)\s+(?:report|ask|wait)\b", NOCASE),
    re.compile(r"\bstop\s+when\b", NOCASE),
)
ISO_DATE = re.compile(r"\b(?P<y>20\d\d)-(?P<m>[01]\d)-(?P<d>[0-3]\d)\b")
BUILDS_ON_EVIDENCE = re.compile(r"`|/|#\d|\badr\b|\bpr\b|\bmodule\b|\bticket\b|\bissue\b"
                                r"|\bnew because\b|\bbecause\b", NOCASE)

ONE_PR = re.compile(r"\b(?:one|a single|1)\s+(?:open\s+)?(?:pr|pull request)\b", NOCASE)
SIZE_CAP = re.compile(r"\b\d[\d,]*\s+(?:files|lines)\b", NOCASE)

CODE_WORK = (
    re.compile(r"\bimplement\b", NOCASE),
    re.compile(r"\bcommit\b", NOCASE),
    re.compile(r"\bpush\b", NOCASE),
    re.compile(r"\bopen\s+(?:a|the)\s+(?:pr|pull request)\b", NOCASE),
    re.compile(r"\bgh\s+pr\s+create\b", NOCASE),
    re.compile(r"\b(?:write|change|edit|modify)\s+(?:the\s+)?code\b", NOCASE),
)

RISK_AREAS: dict[str, re.Pattern[str]] = {
    "database migration": re.compile(r"\bmigrations?\b|\bschema change\b|\balter table\b", NOCASE),
    "money": re.compile(r"\b(?:payments?|billing|invoices?|refunds?|prices?|money)\b", NOCASE),
    "permissions": re.compile(r"\b(?:permissions?|authori[sz]ation|access control|roles?)\b",
                              NOCASE),
    "concurrency": re.compile(r"\b(?:concurren\w*|race conditions?|locking|deadlocks?)\b", NOCASE),
    "data deletion": re.compile(r"\b(?:delete|drop|purge|wipe)\s+(?:\w+\s+){0,2}"
                                r"(?:data|rows|records|tables?|users?)\b", NOCASE),
    "security": re.compile(r"\b(?:security|secrets?|credentials?|tokens?|encryption)\b", NOCASE),
    "production": re.compile(r"\bproduction\b|\bprod deploy\w*\b", NOCASE),
}


def sentences(text: str) -> list[str]:
    return [part for part in SENTENCE_BREAK.split(text) if part.strip()]


def negated(sentence: str) -> bool:
    return bool(NEGATION.search(sentence))


def without_conflicts(text: str) -> str:
    return MERGE_CONFLICT.sub("", text)
