import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
EVENTS = ["SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse", "Notification",
          "Stop", "SubagentStop", "SessionEnd", "PreCompact"]
TOOL_EVENTS = {"PreToolUse", "PostToolUse"}


def entry(event: str) -> dict[str, object]:
    hook = {"type": "command",
            "command": f"/usr/bin/python3 -I {HERE / 'hook_capture.py'} {event}"}
    block: dict[str, object] = {"hooks": [hook]}
    if event in TOOL_EVENTS:
        block["matcher"] = "*"
    return block


def main() -> None:
    settings = {"hooks": {event: [entry(event)] for event in EVENTS}}
    target = Path("/tmp/anvil-dev/spike/settings.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(settings, indent=2))
    print(target)


if __name__ == "__main__":
    main()
