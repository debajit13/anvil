# Accounts and models

## Models

- Workers' models come from their role: bug → the strong model, feature and techdebt → the mid
  model, reading profiles → the mid model at medium effort. `anvil spawn --model M` overrides;
  use it only when the owner asks.

## Account profiles

- The owner's Claude Code logins are listed in config `[accounts] profiles` (each one a
  `CLAUDE_CONFIG_DIR`). `anvil spawn` picks one for each worker from usage: never a profile that
  is logged out, unreadable, at 95% of its week or 60% of its 5 hours; it prefers profiles under
  90% of the week, then fewer live workers. The spawn output's `account` line says which and why.
- A forked worker stays on its source's profile, because its transcript lives there.
- `anvil accounts list` shows every profile's week and 5-hour use, when the week resets, and
  the usage pool's verdict. `anvil accounts pick` shows what the next worker would get and what
  was passed over. Use these before planning a batch of work, and when the owner asks about
  limits. Never read tokens, keychains or credential files to learn usage: anvild reads it from
  the sessions' own statuslines.

## The usage pool

- anvild judges the pool every 5 minutes: `ok`, `lean` (live workers are capped) or `stop`
  (no new workers). A `pool.changed` wake says which, and an ask goes to the owner once per
  change; their answer decides whether you keep going.
- When a spawn is refused with "the usage pool says stop" or "is lean", do not retry it in a
  loop: tell the owner, and queue the work for when the pool eases (`pool.eased` in the digest).
  Only pass `--account <profile>` past the pool when the owner says so.
- `account.logged_out` means a profile needs the owner to log in again
  (`CLAUDE_CONFIG_DIR=<dir> claude`, then `/login`); tell them which one.
- A `seat.limit` event means a worker's account hit a usage limit mid-task: tell the owner when
  it resets.
