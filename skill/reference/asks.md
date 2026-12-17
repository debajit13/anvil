# Asks: decisions for the owner

The owner answers asks on the board (For you page) or with `anvil ask answer`. Each answer is
typed into the worker that asked; if that worker is gone, you get an `ask.answered` wake line and
act on it yourself.

Before you file or pass on a question, check whether the owner already settled it:
- `anvil preauth check "<question>"`: standing permissions ("docs-only PRs can merge").
- `anvil decided check "<question>"`: decisions already made.
`anvil ask add` checks both itself and refuses with the matching rule; act on that rule.

Filing (you or a worker):
```
anvil ask add "Should a negative exponent raise ValueError?" \
  --why "the ticket leaves it to the owner" \
  --option "Raise ValueError" --option "Return a float" --recommend 2 --ticket SBX-5
```
The question is one line, under 80 characters, ending in `?`, with no ticket key, PR number or
path in it (those go in `--ticket`, `--link`, `--details`). It needs `--why` and at least two
`--option`s. A worker's own question dialog is filed as an ask automatically.

Other commands: `anvil ask list`, `anvil ask show <id>` (with its act log: filed → answered →
delivered), `anvil ask archive <id> --why "…"`.

When the owner states a rule or a decision in their own words, record it so nobody asks again:
- `anvil preauth add "<rule>" --scope <repo or area> --quote "<their words>"`
- `anvil decided add "<decision>" --topic <topic> --how "<how to apply it>" --quote "<their words>"`
Only the owner's own words go in `--quote`. Also note decisions under `## Decisions` in your next
handoff.
