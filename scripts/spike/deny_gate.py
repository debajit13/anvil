import json
import sys

payload = json.load(sys.stdin)
command = str(payload.get("tool_input", {}).get("command", ""))
if "forbidden-marker" in command:
    print(json.dumps({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "anvil gate: this command is refused for workers",
    }}))
    if len(sys.argv) > 1 and sys.argv[1] == "exit2":
        print("anvil gate (exit 2): refused", file=sys.stderr)
        raise SystemExit(2)
raise SystemExit(0)
