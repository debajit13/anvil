# The board

`anvil list` (add `--json` for every field) shows one row per worker: label, state, live status
(idle, busy, waiting, gone), messages, model, ticket, note.

States a worker sets itself: `working`, `pushed` (with `branch=`), `pr-open` (with `pr_url=`),
`blocked` (with `note=`), `done`. Anvil sets `dispatched` at spawn and `done` when a worker ends
with TASK_COMPLETE and had not pushed.

| To | Run |
|---|---|
| Message a worker (typed when it is free, held otherwise) | `anvil send <label> "…"` |
| Answer an open question dialog | `anvil send <label> --force "…"` |
| See what other workers change in a repo | `anvil neighbours <repo>` |
| Stop a worker, keeping its worktree and job | `anvil kill <label>` |
| Start a new attempt on a stopped or lost job | `anvil spawn --resume <label>` |
| Resume workers whose terminals died | `anvil reconcile --apply` |
| Clear a finished worker (refuses unpushed or uncommitted work) | `anvil reap <label>` |

Never `--force` a reap and never `kill` a busy worker unless the owner said so.
