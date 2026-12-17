from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass, field
from importlib import resources

from anvil.github.facts import PullFacts

CHARS_PER_TOKEN = 4
GENERATED = ("*.lock", "*lock.json", "*.lock.yaml", "*.min.js", "*.min.css", "*.map", "*.svg",
             "*.snap", "*.pb.go", "*_pb2.py", "dist/*", "build/*", "vendor/*", "*.generated.*")
FILE_HEADER = re.compile(r"^diff --git a/(?P<a>\S+) b/(?P<b>\S+)$", re.M)


@dataclass(frozen=True)
class Previous:
    round: int
    findings: str
    replies: tuple[str, ...] = ()


@dataclass(frozen=True)
class Inputs:
    facts: PullFacts
    diff: str
    conventions: tuple[str, ...] = ()
    notes: str = ""
    previous: Previous | None = None
    extra_issue: str = ""


@dataclass(frozen=True)
class Built:
    text: str
    tokens: int
    trimmed: bool
    generated: tuple[str, ...] = field(default=())


def instructions() -> str:
    return resources.files("anvil.review").joinpath("prompt.md").read_text()


def estimate(text: str) -> int:
    return (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN


def is_generated(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(path, p) or fnmatch.fnmatchcase(name, p) for p in GENERATED)


def split_diff(diff: str) -> list[tuple[str, str]]:
    starts = [(m.start(), m["b"]) for m in FILE_HEADER.finditer(diff)]
    pieces: list[tuple[str, str]] = []
    for index, (start, path) in enumerate(starts):
        end = starts[index + 1][0] if index + 1 < len(starts) else len(diff)
        pieces.append((path, diff[start:end]))
    return pieces


def filter_diff(diff: str) -> tuple[str, tuple[str, ...]]:
    kept: list[str] = []
    generated: list[str] = []
    for path, piece in split_diff(diff):
        if is_generated(path):
            generated.append(path)
        else:
            kept.append(piece)
    return "".join(kept), tuple(generated)


def _issue_block(inputs: Inputs) -> str:
    issues = inputs.facts.issues
    if not issues and not inputs.extra_issue:
        return "## Linked issue\n(none linked: judge against the PR's Spec)\n"
    parts = [f"## Linked issue #{i.number}: {i.title}\n{i.body.strip()}\n" for i in issues]
    if inputs.extra_issue:
        parts.append(inputs.extra_issue)
    return "\n".join(parts)


def _previous_block(previous: Previous | None) -> str:
    if previous is None:
        return ""
    replies = "\n".join(f"- {r}" for r in previous.replies) or "(no replies)"
    return (f"## Round {previous.round} findings (check each was fixed)\n{previous.findings}\n\n"
            f"## The author's replies\n{replies}\n")


def build(inputs: Inputs, max_tokens: int) -> Built:
    facts = inputs.facts
    diff, generated = filter_diff(inputs.diff)
    head = [
        instructions().strip(), "",
        f"## Pull request {facts.url}", f"Title: {facts.title}",
        f"Base: {facts.base_ref}  Head: {facts.head_sha}", "",
        "## Body", facts.body.strip() or "(empty)", "",
        _issue_block(inputs),
        "## Repository conventions",
        "\n".join(f"- {c}" for c in inputs.conventions) or "(none given)",
        inputs.notes.strip(), "",
        _previous_block(inputs.previous),
    ]
    if generated:
        head.append("## Generated or lock files changed (not shown)\n"
                    + "\n".join(f"- {g}" for g in generated) + "\n")
    preamble = "\n".join(head)
    budget_chars = max(0, (max_tokens - estimate(preamble) - 50) * CHARS_PER_TOKEN)
    trimmed = len(diff) > budget_chars
    shown = diff[:budget_chars]
    if trimmed:
        shown += ("\n… diff trimmed to fit; read the rest with "
                  f"`git diff origin/{facts.base_ref}...{facts.head_sha}`\n")
    text = f"{preamble}\n## Diff (git diff origin/{facts.base_ref}...HEAD)\n```diff\n{shown}```\n"
    return Built(text, estimate(text), trimmed, generated)
