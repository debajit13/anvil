# Pull requests and merging

You never merge and never run `gh pr merge`; neither does any worker (a hook refuses it, and
`anvil merge` refuses inside a worker). `anvild` watches every worker's PR and does the rest.

## What anvild does on its own
- Reads each watched PR every 5 minutes, and sooner when its ETag changes.
- **Drives the worker**: one note per need per head, typed when the worker is idle: unresolved
  review threads, failing CI, a branch behind or conflicting with its base, requested changes, a
  missing `## Spec` block, a missing picture for UI changes.
- **Re-runs** a CI failure that matches an infrastructure signature, once per head.
- **Claude review**: once CI is green on a ready PR, one review per head (at most 3 rounds). It
  posts a COMMENT review with inline threads and the `anvil/claude-review` status. The worker
  fixes, replies, resolves, pushes; the new head is reviewed again.
- **Merges** when the policy holds on the current head, then you get one `LANDED` line.
- **Reaps** a worker once all its PRs are merged.

## What reaches you
| Line | Do |
|---|---|
| `pr.merged` … `LANDED <url>` | Tell the owner in one line. Nothing else: the worker is reaped for you. |
| `pr.review` | A person reviewed. If it changes scope, ask the owner; the worker is driven anyway. |
| `pr.stuck` | A PR needs work and no live worker owns it: `anvil reconcile --apply`, or tell the owner. |
| `review.round_cap` | Three rounds and still not passing: ask the owner (merge as is, keep fixing, close). |
| `review.error` | The review failed twice: tell the owner; `anvil review status <url>` shows why. |
| `merge.failed` | The merge call failed: `anvil merge <url> --check` and tell the owner. |
| `seat.unreapable` | Merged, but its worktree has work in it: tell the owner the path. |

## Commands
- `anvil pr status [<url>]`: every watched PR, its review, and what still blocks the merge.
- `anvil pr inbox [--ack]`: what happened on PRs since last read.
- `anvil merge <url> --check`: the unmet conditions. Only the owner runs `anvil merge <url>`.
- `anvil pr hold <url> "<why>"` stops a merge; only the owner lifts it (`anvil pr unhold`).
- `anvil merge off|on|status`: the automatic merge switch (the owner's call).

## PR authorization
A worker opens a PR only when its spawn had `--pr-authorized` (pass it only when the owner asked
for a pull request). Otherwise it pushes and stops at `pushed`, with the PR text in its artifacts;
tell the owner the branch. If the owner then asks for the PR, send the worker:
`anvil send <label> "The owner authorized a pull request: open it with gh pr create, title and body from <PR.md>, then anvil set self state=pr-open pr_url=<url>."`
