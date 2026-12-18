# Anvil

A local fleet of Claude Code sessions. One coordinator session turns GitHub issues into task
briefs and starts worker sessions; each worker runs in its own tmux session and git worktree and
ends as one pull request. A supervisor daemon, `anvild`, watches the fleet: it reads Claude Code's
hooks and session records, drives pull requests through review and CI, merges what a fixed policy
allows, and brings only real decisions to you.

Watching costs no model tokens. Two things `anvild` does use a model for: the review of each pull
request, and a short digest of low-priority events. Both have budgets in the configuration.

## Install

You need macOS or Linux with [uv](https://docs.astral.sh/uv/), git, tmux, npm,
[gh](https://cli.github.com/) (signed in) and Claude Code (signed in).

```bash
git clone https://github.com/debajit13/anvil && cd anvil
./install.sh --dry-run     # every step it would take, changing nothing
./install.sh               # asks before each change; --yes does not
```

It builds a release in `~/.anvil/app/releases`, links `anvil` and `anvild` into `~/.local/bin`,
writes a starter configuration, installs the `anvild` service and runs `anvil doctor`.

## First five minutes

1. Tell Anvil about a repository in `~/.config/anvil/config.toml`:

   ```toml
   [issues.prefixes]
   ME = "<owner>/<repo>"

   [repos.myrepo]
   path = "~/code/myrepo"
   github = "<owner>/<repo>"
   default_branch = "main"
   conventions = ["make test"]
   ```

2. Restart the supervisor so it reads that: `anvil daemon stop && anvil daemon start`.
3. Check everything: `anvil doctor`. Every line that is not green names its fix.
4. Prove a worker can start: `anvil selftest`.
5. Start the coordinator: `anvil coord start`, then `anvil coord attach`.
6. Tell it, in plain words: `take ME-12 in myrepo and open the PR`. Without "open the PR" the
   worker pushes its branch and stops until you ask for one.
7. Open the board: `anvil web open`.

## Every day

| You want to | Run |
|---|---|
| Talk to the coordinator | `anvil coord attach` |
| See the fleet, answer questions, watch pull requests | `anvil web open` |
| See the fleet in the terminal | `anvil list` |
| Watch one worker | `anvil attach <label>` |
| See open questions | `anvil ask list` |
| See why a pull request has not merged | `anvil merge <url> --check` |
| Turn automatic merging off or on | `anvil merge off`, `anvil merge on` |
| See usage and cost | `anvil accounts list`, `anvil cost` |
| Stop every worker, keeping their work | `anvil stop-all` |
| Update Anvil | `anvil update` |

To keep the board in the Dock, open it with `anvil web open` and install it: in Chrome, the install
icon in the address bar; in Safari, File › Add to Dock. Anvil must be running for it to show
anything; when it is not, the app says so.

`anvil update` builds the new release beside the old one, switches to it and watches it for 30
seconds. If a loop fails, the board does not answer or the update is interrupted, it goes back to
the old release.

## If something is wrong

- `anvil doctor` checks the tools, sign-ins, database, supervisor and board.
- `anvil daemon status` shows each supervisor loop; `anvil daemon logs` has the tracebacks.
- `anvil reconcile` compares the board with what is really running.
- `anvil events list --since 1h` shows what happened and what woke the coordinator.

Workers read your personal `~/.claude/CLAUDE.md`, as any Claude Code session does. To leave it out,
for example when you share your screen, set `owner_instructions = false` under `[workers]`. Your
own hooks still run.

State lives in `~/.anvil` (override with `ANVIL_HOME`), configuration in
`~/.config/anvil/config.toml` (override with `ANVIL_CONFIG`). `anvil config show` prints every
setting with the source of its value.

## Safety

Workers run Claude Code with all permissions. The boundary is each worker's own worktree plus
deterministic gates: a brief linter, work-in-progress limits, a merge policy that no flag widens,
and a `PreToolUse` hook that refuses merges, force-pushes and pushes to the default branch.
Workers never merge. These are guard rails, not a sandbox: use Anvil on repositories and issues
you trust.

The board listens on `127.0.0.1` only and needs a one-time sign-in link.

## Development

```bash
uv sync
uv run pytest          # live tests (real tmux, claude and gh) run with -m live
uv run ruff check
uv run pyright
cd ui && npm ci && npm test && npm run build
```

The code is layered: `core` → `runtime` → `fleet` / `briefs` / `github` → `merge` / `prs` /
`events` / `asks` / `handoff` / `review` → `daemon` / `web` / `cli`. A module imports only its
own layer or a lower one, and `tests/test_layers.py` enforces it. The runtime has no
dependencies outside the Python standard library.
