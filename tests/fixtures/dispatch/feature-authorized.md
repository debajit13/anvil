Work in `/w/sandbox-SBX-1`: run `cd /w/sandbox-SBX-1` before anything else.

# [SBX-1] Add multiply

## Acceptance
- [ ] multiply works

You never merge.

## Finishing
When the task is fully done, end your final message with `TASK_COMPLETE` on a line of its own.
Never write that word on its own line before then: Anvil reads it as your report that you are
finished. If you stop for any other reason, do not write it.

## The board
Anvil keeps a board of every worker. Keep your row current with `anvil set self key=value …`:
- `anvil set self state=working` when you start.
- `anvil set self state=pushed branch=<branch>` after you push a branch.
- `anvil set self state=pr-open pr_url=<pull request URL>` after you open a pull request; every
  pull request you open needs its `pr_url` on the board.
- `anvil set self worktree=<path>` for each extra worktree you create.
- `anvil set self state=blocked note="<what you need>"` before you stop on a question.
- `anvil set self state=done` when the task is finished and nothing is left to push.
`anvil set self` refuses a state it cannot accept and says why; fix the call, do not work round
it.

## Working rules
- Never run `sleep` to wait; run long commands in the background and carry on.
- Run only the tests you touched, and with at most 2 workers (e.g. `--maxWorkers=2`, `-n 2`).
- Do not open a browser.
- Remove files only with guarded paths, e.g. `rm -rf "${DIR:?}/build"`, never a bare variable.
- Never print environment variables or credentials, and never run commands that would.

## Neighbours
Other workers in this repository right now. Stay out of the files they change; if you must touch one, say so in your final message.
- w2 on `SBX-2-x`: changes `calc.py`

## Repository conventions
- Python 3.12, pytest
- Commit messages start with the ticket key

## Repository notes
Run tests with `python -m pytest`.

## Base freshness
Your branch is 0 commits behind `origin/main` at dispatch. Before you change files, and again before you push, run `git fetch origin main` and `git rebase origin/main`; resolve conflicts in your own changes only.

## Review
After your pull request opens, Anvil's Claude review comments on it. Its `blocker` and `should`
comments are threads to fix: fix each one, reply on the thread with what you changed, and
resolve it. `nit` comments are optional. Push again and the next round runs by itself (at most
3 rounds). Never ask for the review, dismiss it, or set its status yourself.

## Pull request
You may open one pull request with `gh pr create`: title `[SBX-1] Verb …`; body with `Closes #1` and a `## Spec` block — Asked, Evidence, Decision, Risks, Tests. When you change UI (`ui/`), add a picture of it to the body. Then run `anvil set self state=pr-open pr_url=<url>`.

## If your context is compacted
Keep: the path of this dispatch (read it again), the ticket key, your branch and worktree, what
is done and what is left, and the last test results. Drop: file contents you can read again.

## Authority
You never merge a pull request, never close one you did not open, never force-push a branch you
did not create, and never edit this dispatch or Anvil's own files.
