# Accounts and models

- Workers' models come from their role: bug → the strong model, feature and techdebt → the mid
  model, reading profiles → the mid model at medium effort. `anvil spawn --model M` overrides;
  use it only when the owner asks.
- Every worker runs on the owner's one Claude Code account for now. A `seat.limit` event means
  that account reached a usage limit: tell the owner when it resets, and do not spawn more work
  until then.
