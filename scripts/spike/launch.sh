#!/bin/sh
set -eu
uuid="$1"
model="${2:-claude-haiku-5-5}"
mkdir -p /tmp/anvil-dev/launch
cd /tmp/anvil-dev/launch
[ "${SPIKE_KEEP_MARKERS:-0}" = 1 ] || unset CLAUDE_CODE_CHILD_SESSION CLAUDE_CODE_SKIP_PROMPT_HISTORY CLAUDECODE CLAUDE_CODE_ENTRYPOINT CLAUDE_CONFIG_DIR
export CLAUDE_CODE_AUTO_COMPACT_WINDOW=300000
export CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION="${SPIKE_SUGGEST:-false}"
export BROWSER=none
export ANVIL_SEAT="$uuid"
if [ "${SPIKE_RESUME:-0}" = 1 ]; then id_flag=--resume; else id_flag=--session-id; fi
exec claude "$id_flag" "$uuid" --model "$model" --effort low \
  --dangerously-skip-permissions --settings "${SPIKE_SETTINGS:-/tmp/anvil-dev/spike/settings.json}"
