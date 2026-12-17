# Anvil state: a first start

No coordinator has run before, so there is no handoff yet.

## Board

No workers. `anvil list` is the live board.

## Jobs and pull requests

No active jobs.

## Holds

- None.

# The coordinator's notes

## Next
- Wait for the owner's first request. Tickets come from GitHub issues: a key like `SBX-2` maps
  to a repository through config `[issues.prefixes]`; repositories are in config `[repos]`.
