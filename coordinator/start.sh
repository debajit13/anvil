#!/bin/sh
set -eu

prompt="$(cat "$ANVIL_COORD_PROMPT")"
set -- --session-id "$ANVIL_COORD" --model "$ANVIL_COORD_MODEL" \
  --dangerously-skip-permissions --settings "$ANVIL_COORD_SETTINGS"
if [ -n "${ANVIL_COORD_EFFORT:-}" ]; then
  set -- "$@" --effort "$ANVIL_COORD_EFFORT"
fi
if [ "${ANVIL_COORD_REMOTE:-1}" = "1" ]; then
  set -- "$@" --remote-control anvil-coord
fi
exec "${ANVIL_CLAUDE_BIN:-claude}" "$@" "$prompt"
