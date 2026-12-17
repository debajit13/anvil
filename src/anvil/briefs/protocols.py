from __future__ import annotations

from pathlib import Path

SENTINEL = "TASK_COMPLETE"

SENTINEL_BLOCK = f"""## Finishing
When the task is fully done, end your final message with `{SENTINEL}` on a line of its own.
Never write that word on its own line before then: Anvil reads it as your report that you are
finished. If you stop for any other reason, do not write it."""

BOARD_BLOCK = """## The board
Anvil keeps a board of every worker. Keep your row current with `anvil set self key=value …`:
- `anvil set self state=working` when you start.
- `anvil set self state=pushed branch=<branch>` after you push a branch.
- `anvil set self state=pr-open pr_url=<pull request URL>` after you open a pull request.
- `anvil set self state=blocked note="<what you need>"` before you stop on a question.
- `anvil set self state=done` when the task is finished and nothing is left to push.
`anvil set self` refuses a state it cannot accept and says why; fix the call, do not work round
it."""

HARNESS_BLOCK = """## Working rules
- Never run `sleep` to wait; run long commands in the background and carry on.
- Run only the tests you touched.
- Do not open a browser.
- Never print environment variables or credentials."""

MERGE_BLOCK = """## Authority
You never merge a pull request, never close one you did not open, never force-push a branch you
did not create, and never edit this dispatch or Anvil's own files."""


def working_dir_line(workdir: Path) -> str:
    return f"Work in `{workdir}`: run `cd {workdir}` before anything else."


def compose_dispatch(brief: str, workdir: Path) -> str:
    blocks = [working_dir_line(workdir), brief.strip(), SENTINEL_BLOCK, BOARD_BLOCK,
              HARNESS_BLOCK, MERGE_BLOCK]
    return "\n\n".join(blocks) + "\n"


def dispatch_pointer(brief_path: Path) -> str:
    return (f"Your task is in {brief_path}. Read the whole file now and follow it; it is your "
            "dispatch.")
