from __future__ import annotations

import dataclasses
from typing import Any

from anvil.github.facts import Check, Comment, PullFacts, Review, Thread

HEAD = "a" * 40
OLD = "b" * 40
URL = "https://github.com/o/r/pull/7"
STATUS_ID = "SC_head_pass"
SPEC_BODY = "Closes #3\n\n## Spec\nAsked: x\nEvidence: y\nDecision: z\nRisks: none\nTests: 4"


def review_status(state: str = "SUCCESS", status_id: str = STATUS_ID) -> Check:
    return Check(id=status_id, name="anvil/claude-review", kind="status", state=state,
                 required=False, creator="owner")


def ci(state: str = "SUCCESS", *, required: bool = True, name: str = "tests") -> Check:
    return Check(id=f"CR_{name}", name=name, kind="check", state=state, required=required,
                 run_id=99)


def thread(*, resolved: bool = False, path: str = "calc.py", line: int = 3,
           body: str = "please fix", author: str = "owner") -> Thread:
    return Thread(id=f"T_{path}_{line}_{resolved}", resolved=resolved, outdated=False, path=path,
                  line=line, comments=(Comment(f"C_{path}_{line}", author, body),))


def review(state: str, author: str = "alice", commit: str = HEAD, body: str = "",
           review_id: str = "") -> Review:
    return Review(review_id or f"R_{author}_{state}_{commit[:3]}", state, author, commit, body,
                  "2026-12-17T10:00:00Z")


def pull(**changes: Any) -> PullFacts:
    base = PullFacts(url=URL, repo="o/r", number=7, state="OPEN", draft=False,
                     title="[SBX-3] Add divide", body=SPEC_BODY, head_ref="SBX-3-divide",
                     base_ref="main", head_sha=HEAD, author="owner", mergeable="MERGEABLE",
                     merge_state="CLEAN", files=(("calc.py", 4, 0),), file_count=1,
                     checks=(ci(), review_status()))
    return dataclasses.replace(base, **changes)
