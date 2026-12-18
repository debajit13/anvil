# Restarting the coordinator

Restart fresh when a `coord.context` line says your context passed the restart line (config
`coordinator.restart_tokens`, 180K by default), when the owner asks, or when you notice you are
repeating yourself. Finish the batch in hand first; do not start new work. Nothing is lost: the board, jobs and events live in Anvil.

1. Write your notes to a file, for example `notes.md`, with these sections:
   - `## In flight`: what each worker is doing and what you expect from it next.
   - `## Decisions`: what the owner decided this session, in their words where it matters.
   - `## Waiting on the owner`: questions you put to them and have no answer for.
   - `## Next`: what the next coordinator should do first. **Required.**
2. Run `anvil coord restart --notes notes.md`.

That writes `STATE.md` (the live board, jobs, holds and recent events, then your notes; at most
8 KB) and starts a new coordinator. The new one stops you once its own wait is running, so end
your turn after the command returns.
