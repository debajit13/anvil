# Briefs

A brief is the worker's whole world: the ticket quoted, what to verify first, what it builds on,
what was searched, the acceptance lines, the process and the delivery steps. `anvil spawn` adds
the fleet's own blocks (board protocol, neighbours, conventions, no-merge rule) around it.

## Lint errors and how to fix them
| Rule | Fix in the brief file |
|---|---|
| `no-merge` / `merge-contradiction` | Remove any line that lets the worker merge. |
| `acceptance` | Add `## Acceptance` with `- [ ]` lines a reviewer can check. |
| `reproduction` (bugs) | Add `## Reproduction` with the steps or the failing command. |
| `verify-first` | Add `## VERIFY FIRST` with paths or commands to read before changing anything. |
| `builds-on` | Add `## Builds on` naming the modules, files or tickets this extends. |
| `reuse-search` | Add `## Searched` saying what was searched and what was found. |
| `stop-condition` | Say when to STOP and report (a question for the owner, a wrong brief). |
| `wip-limits` | Keep the "one open PR, under N files and N lines" line. |
| `evidence-date` | Date the evidence (`2026-12-17`) or remove the stale claim. |
| `reading-writes-code` | A reading profile must not ask for commits, pushes or PRs. |

Warnings never block a spawn; read them and decide.

## Verdict
- **SPAWNABLE**: no lint errors and no risk areas.
- **READ**: a risk area or a lint error. You read it before spawning; risk areas go to the owner.
