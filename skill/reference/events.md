# Events

The background `anvil events wait --role coordinator` prints `BATCH_ID=<id>` and then one line per
event: `HH:MM:SS <kind> <key>: <text>`. A batch printed again (not acked) says so on its first
line. With `--replay`, lines a previous coordinator already acked in the last two minutes are
printed first, marked `REPLAY`: check they were handled, then start the plain wait.

Lines the supervisor keeps for the record (`log`) are never printed. `anvil events list --since 1h`
shows everything, `anvil events tail` follows it.

## What each kind asks of you
| Kind | Do |
|---|---|
| `seat.turn` … `finished` | The worker ended with TASK_COMPLETE. State `pushed`: tell the owner the branch in one line. State `done`: check its last words against the brief; tell the owner the result. |
| `seat.turn` … `ended its turn` | The worker stopped without finishing: it has a question or is stuck. Answer with `anvil send <label> "…"` when the ticket, the brief or the owner's words decide it; otherwise put the question to the owner. |
| `seat.question` | The worker opened a question dialog. If the brief or the owner decides it: `anvil send <label> --force "<answer>"` (closes the dialog and types the answer). Otherwise relay the question and options to the owner. |
| `seat.waiting` | A prompt or dialog is open in the worker. Tell the owner; they can `anvil attach <label>`. |
| `seat.gone` | Its terminal went away. Working: `anvil reconcile --apply` resumes it. Finished: `anvil reap <label>`. |
| `seat.broken` | No transcript movement for 20 minutes. Send one short "status?" message; if it is broken again at the next wake, tell the owner. |
| `seat.api_error` | It failed on an API error twice. Tell the owner. |
| `seat.limit` | It hit a usage limit. Tell the owner when it resets; nothing else to do. |
| `issue.comment` | Someone commented on the ticket. If it changes the work, pass it to the worker with `anvil send`; tell the owner only if it needs them. |
| `loop.failing` | A supervisor loop keeps failing. Tell the owner to run `anvil daemon status`. |
| `seat.unsent`, reminders | For the record. |

Then: `anvil events ack <BATCH_ID>`, one `anvil handoff journal` line, the background wait again,
and end the turn.

## Digest lines

Low-priority events (reminders, delivered answers, an eased usage pool) do not wake you one by
one. anvild's digest gate reads them every 10 minutes and wakes you with one line only when
something needs action: `digest: NEEDS YOU — … · FOR THE COORDINATOR — … · for the record — …`.
Tell the owner the NEEDS YOU part; act on FOR THE COORDINATOR; the record needs nothing. If the
gate fails, the same events reach you raw instead, so nothing is lost. `anvil digest status`
shows what it did.
