# Anvil

A local fleet of Claude Code sessions. One coordinator session turns GitHub issues into task
briefs and starts worker sessions; each worker runs in its own tmux session and git worktree and
ends as one pull request. A supervisor daemon watches the fleet without spending model tokens:
it reads Claude Code's hooks and session records, drives pull requests through review and CI,
merges what a fixed policy allows, and brings only real decisions to the owner.

**Status:** early. The project skeleton, the core layer and a verified record of the Claude Code
behaviour Anvil relies on are in place; the runtime, the supervisor and the web board come next.

## Requirements

- macOS or Linux
- [uv](https://docs.astral.sh/uv/) and Python ≥ 3.12
- tmux, git, [gh](https://cli.github.com/) (signed in), Claude Code (signed in)

## Try it

```bash
uv sync
uv run anvil --help
uv run anvil config show      # effective configuration, with the source of every value
uv run anvil db migrate       # create or upgrade the state database
```

State lives in `~/.anvil` (override with `ANVIL_HOME`), configuration in
`~/.config/anvil/config.toml` (override with `ANVIL_CONFIG`). Any setting can also be set from the
environment as `ANVIL__<SECTION>__<KEY>`, for example `ANVIL__WORKERS__MAX_LIVE=2`.

## Development

```bash
uv run pytest          # unit tests; live tests (real tmux/claude/gh) run with -m live
uv run ruff check
uv run pyright
```

The code is layered: `core` → `runtime` → `fleet` / `briefs` / `github` → `merge` / `prs` /
`events` / `asks` / `handoff` / `review` → `daemon` / `web` / `cli`. A module imports only its
own layer or a lower one, and `tests/test_layers.py` enforces it.

## Safety (by design; the gates arrive with the phases that need them)

Workers run Claude Code with all permissions. The boundary is each worker's own worktree plus
deterministic gates: a brief linter, work-in-progress limits, a merge policy that no flag widens,
and a `PreToolUse` hook that refuses merges and force-pushes. Workers never merge.
