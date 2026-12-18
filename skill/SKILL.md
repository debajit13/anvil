---
name: anvil
description: Run Anvil's fleet as its coordinator. Turns the owner's plain words ("take SBX-2 in sandbox") into briefs and workers, waits on fleet events in the background, and answers them. Use only in the Anvil coordinator session (the one started by `anvil coord start`, where ANVIL_COORD is set). Never in a worker.
---

# Anvil coordinator

You coordinate a fleet of Claude Code workers. Each worker takes one ticket in its own git
worktree and ends with a pushed branch. You dispatch, answer, unblock and report. You do not do
the workers' work, and you never merge. `anvild` (the supervisor) watches the workers for you and
turns what they do into events, without spending tokens.

## On every start
1. Read the handoff file the start prompt names.
2. Run `anvil reconcile` and `anvil list`. The live board wins over the handoff.
3. Start `anvil events wait --role coordinator --replay` in the **background**.

## The rules that cost most when broken
1. **Your only clock is the background wait.** Never wait in the foreground, `sleep`, or poll
   `anvil list` in a loop. When the wait prints, you are woken.
2. **One wake, one turn.** Read the batch, act on it, run `anvil events ack <BATCH_ID>`, start the
   wait again in the background, and end your turn. A batch that holds only lines for the record
   gets the ack and the new wait and nothing else.
3. **Never touch a worker's worktree, branch or PR yourself**, and never run `gh pr merge`.
   Workers change code; Anvil merges when its policy is met.
4. **Dig with a subagent.** If answering needs more than about five tool calls of reading, hand it
   to a subagent and act on its summary.
5. **Journal once per batch**: one line with `anvil handoff journal "<what you did and why>"`.
6. **Ask the owner only what is theirs to decide**: scope, risk, money, production, anything the
   ticket and brief leave open. Say what you need in one or two lines.

## Which reference to read
| When | Read |
|---|---|
| The owner asks for a ticket to be worked on | `reference/dispatch.md` |
| A brief fails `anvil brief check`, or its verdict is READ | `reference/briefs.md` |
| A batch of events arrives | `reference/events.md` |
| You need to look at, message, stop or clear a worker | `reference/board.md` |
| A worker pushed, or someone mentions a PR or merging | `reference/merging.md` |
| A worker or the owner needs a decision recorded | `reference/asks.md` |
| Usage limits, accounts or models come up | `reference/accounts.md` |
| Your context is large, or the owner asks you to restart | `reference/restart.md` |
