from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

SENTINEL = "TASK_COMPLETE"
CONVENTION_LINES = 4
NOTE_LINES = 12
NOTE_BYTES = 1536
REVIEW_ROUNDS = 3

NO_MERGE_LINE = "You never merge a pull request: Anvil merges when its policy is met."

SENTINEL_BLOCK = f"""## Finishing
When the task is fully done, end your final message with `{SENTINEL}` on a line of its own.
Never write that word on its own line before then: Anvil reads it as your report that you are
finished. If you stop for any other reason, do not write it."""

BOARD_BLOCK = """## The board
Anvil keeps a board of every worker. Keep your row current with `anvil set self key=value …`:
- `anvil set self state=working` when you start.
- `anvil set self state=pushed branch=<branch>` after you push a branch.
- `anvil set self state=pr-open pr_url=<pull request URL>` after you open a pull request; every
  pull request you open needs its `pr_url` on the board.
- `anvil set self worktree=<path>` for each extra worktree you create.
- `anvil set self state=blocked note="<what you need>"` before you stop on a question.
- `anvil set self state=done` when the task is finished and nothing is left to push.
`anvil set self` refuses a state it cannot accept and says why; fix the call, do not work round
it."""

HARNESS_BLOCK = """## Working rules
- Never run `sleep` to wait; run long commands in the background and carry on.
- Run only the tests you touched, and with at most 2 workers (e.g. `--maxWorkers=2`, `-n 2`).
- Do not open a browser.
- Remove files only with guarded paths, e.g. `rm -rf "${DIR:?}/build"`, never a bare variable.
- Never print environment variables or credentials, and never run commands that would."""

REVIEW_BLOCK = f"""## Review
After your pull request opens, Anvil's Claude review comments on it. Its `blocker` and `should`
comments are threads to fix: fix each one, reply on the thread with what you changed, and
resolve it. `nit` comments are optional. Push again and the next round runs by itself (at most
{REVIEW_ROUNDS} rounds). Never ask for the review, dismiss it, or set its status yourself."""

COMPACT_BLOCK = """## If your context is compacted
Keep: the path of this dispatch (read it again), the ticket key, your branch and worktree, what
is done and what is left, and the last test results. Drop: file contents you can read again."""

MERGE_BLOCK = """## Authority
You never merge a pull request, never close one you did not open, never force-push a branch you
did not create, and never edit this dispatch or Anvil's own files."""


@dataclass(frozen=True)
class Dispatch:
    brief: str
    workdir: Path
    reading: bool = False
    key: str | None = None
    issue_number: int | None = None
    branch: str | None = None
    base: str | None = None
    behind: int | None = None
    neighbours: Sequence[str] = field(default_factory=tuple[str, ...])
    conventions: Sequence[str] = field(default_factory=tuple[str, ...])
    notes: str = ""
    pr_authorized: bool = False
    pr_body_path: Path | None = None
    ui_paths: Sequence[str] = field(default_factory=tuple[str, ...])


def working_dir_line(workdir: Path) -> str:
    return f"Work in `{workdir}`: run `cd {workdir}` before anything else."


def neighbours_block(lines: Sequence[str]) -> str:
    if not lines:
        return ""
    head = ("## Neighbours\nOther workers in this repository right now. Stay out of the files "
            "they change; if you must touch one, say so in your final message.")
    return "\n".join([head, *lines])


def repo_block(conventions: Sequence[str], notes: str) -> str:
    parts: list[str] = []
    if conventions:
        parts.append("## Repository conventions\n" + "\n".join(
            f"- {c}" for c in conventions[:CONVENTION_LINES]))
    trimmed = trim_notes(notes)
    if trimmed:
        parts.append("## Repository notes\n" + trimmed)
    return "\n\n".join(parts)


def trim_notes(notes: str) -> str:
    lines = [line.rstrip() for line in notes.strip().splitlines()][:NOTE_LINES]
    text = "\n".join(lines)
    if len(text.encode()) > NOTE_BYTES:
        text = text.encode()[:NOTE_BYTES].decode(errors="ignore").rsplit("\n", 1)[0]
    return text


def freshness_block(base: str | None, behind: int | None) -> str:
    if not base:
        return ""
    state = (f"{behind} commit{'s' if behind != 1 else ''} behind `origin/{base}`"
             if behind is not None else f"started from `origin/{base}`")
    return (f"## Base freshness\nYour branch is {state} at dispatch. Before you change files, "
            f"and again before you push, run `git fetch origin {base}` and "
            f"`git rebase origin/{base}`; resolve conflicts in your own changes only.")


def pr_block(dispatch: Dispatch) -> str:
    shape = _pr_shape(dispatch)
    if not dispatch.pr_authorized:
        target = dispatch.pr_body_path or Path("PR.md")
        return ("## Pull request\nYou are not authorized to open a pull request. Stop at "
                f"`pushed`: write the title and body you would use to `{target}` ({shape}), run "
                "`anvil set self state=pushed branch=<branch>`, and finish.")
    return (f"## Pull request\nYou may open one pull request with `gh pr create`: {shape}. Then "
            "run `anvil set self state=pr-open pr_url=<url>`.")


def _pr_shape(dispatch: Dispatch) -> str:
    key = dispatch.key or "KEY"
    closes = f"`Closes #{dispatch.issue_number}`" if dispatch.issue_number else "the issue link"
    picture = ""
    if dispatch.ui_paths:
        shown = ", ".join(f"`{p}`" for p in dispatch.ui_paths)
        picture = f"; when you change UI ({shown}), a picture of it in the body"
    return (f"title `[{key}] Verb …`; body with {closes} and a `## Spec` block — Asked, "
            f"Evidence, Decision, Risks, Tests{picture}")


def compose_dispatch(dispatch: Dispatch) -> str:
    code = not dispatch.reading
    blocks = [
        working_dir_line(dispatch.workdir),
        dispatch.brief.strip(),
        SENTINEL_BLOCK,
        BOARD_BLOCK,
        HARNESS_BLOCK,
        neighbours_block(dispatch.neighbours) if code else "",
        repo_block(dispatch.conventions, dispatch.notes),
        freshness_block(dispatch.base, dispatch.behind) if code else "",
        REVIEW_BLOCK if code and dispatch.pr_authorized else "",
        pr_block(dispatch) if code else "",
        COMPACT_BLOCK,
        MERGE_BLOCK,
    ]
    return "\n\n".join(block for block in blocks if block) + "\n"


def ensure_no_merge_line(brief: str, has_no_merge: bool) -> str:
    return brief if has_no_merge else brief.rstrip() + "\n\n" + NO_MERGE_LINE + "\n"


def ensure_wip_line(brief: str, has_wip: bool, files: int, lines: int) -> str:
    if has_wip:
        return brief
    return (brief.rstrip() + f"\n\nKeep to one open PR, under {files} files and {lines:,} "
            "lines.\n")


def dispatch_pointer(brief_path: Path) -> str:
    return (f"Your task is in {brief_path}. Read the whole file now and follow it; it is your "
            "dispatch.")
