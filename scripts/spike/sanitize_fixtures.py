import getpass
import json
import re
import socket
from pathlib import Path

SPIKE = Path("/tmp/anvil-dev/spike")
FIXTURES = Path(__file__).resolve().parents[2] / "tests" / "fixtures"
HOME = str(Path.home())
USER = getpass.getuser()
HOST = socket.gethostname().split(".")[0]
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
SCRATCH = re.compile(r"/private/tmp/claude-\d+/[^\"\s]*")
RECORD_DROP = ("bridgeSessionId", "messagingSocketPath", "name", "nameSource", "nameSince")
PAYLOAD_DROP = ("scratchpad_dir",)


def scrub_text(text: str, ids: dict[str, str]) -> str:
    def placeholder(match: re.Match[str]) -> str:
        found = match.group(0)
        ids.setdefault(found, f"00000000-0000-4000-8000-{len(ids) + 1:012d}")
        return ids[found]

    text = UUID.sub(placeholder, text)
    text = SCRATCH.sub("/private/tmp/claude-501/scratch", text)
    return text.replace(HOME, "/Users/owner")


def scrub(value: dict[str, object], drop: tuple[str, ...], ids: dict[str, str]) -> object:
    kept = {k: v for k, v in value.items() if k not in drop}
    return json.loads(scrub_text(json.dumps(kept), ids))


def hook_fixtures(ids: dict[str, str]) -> list[str]:
    lines = (SPIKE / "hooks" / "events.jsonl").read_text().splitlines()
    rows = [json.loads(line) for line in lines]
    wanted = {
        "session-start-startup": lambda r: r["argv_event"] == "SessionStart"
        and r["payload"].get("source") == "startup",
        "session-start-resume": lambda r: r["argv_event"] == "SessionStart"
        and r["payload"].get("source") == "resume",
        "user-prompt-submit-typed": lambda r: r["argv_event"] == "UserPromptSubmit"
        and not str(r["payload"].get("prompt", "")).startswith("<task-notification>"),
        "user-prompt-submit-task-notification": lambda r: r["argv_event"] == "UserPromptSubmit"
        and str(r["payload"].get("prompt", "")).startswith("<task-notification>"),
        "pre-tool-use-bash": lambda r: r["argv_event"] == "PreToolUse"
        and r["payload"].get("tool_name") == "Bash",
        "post-tool-use-bash": lambda r: r["argv_event"] == "PostToolUse"
        and r["payload"].get("tool_name") == "Bash",
        "pre-tool-use-ask-user-question": lambda r: r["argv_event"] == "PreToolUse"
        and r["payload"].get("tool_name") == "AskUserQuestion",
        "notification-permission-prompt": lambda r: r["argv_event"] == "Notification"
        and r["payload"].get("notification_type") == "permission_prompt",
        "notification-idle-prompt": lambda r: r["argv_event"] == "Notification"
        and r["payload"].get("notification_type") == "idle_prompt",
        "stop-sentinel": lambda r: r["argv_event"] == "Stop"
        and r["payload"].get("last_assistant_message") == "TASK_COMPLETE",
        "subagent-stop": lambda r: r["argv_event"] == "SubagentStop",
        "session-end": lambda r: r["argv_event"] == "SessionEnd",
    }
    written: list[str] = []
    for name, matches in wanted.items():
        row = next((r for r in rows if matches(r)), None)
        if row is None:
            continue
        payload = scrub(row["payload"], PAYLOAD_DROP, ids)
        (FIXTURES / "hooks" / f"{name}.json").write_text(json.dumps(payload, indent=2) + "\n")
        written.append(name)
    return written


def record_fixtures(ids: dict[str, str]) -> list[str]:
    written: list[str] = []
    for source in sorted((SPIKE / "out").glob("record-*.json")):
        record = json.loads(source.read_text())
        name = source.stem.removeprefix("record-")
        target = FIXTURES / "records" / f"{name}.json"
        target.write_text(json.dumps(scrub(record, RECORD_DROP, ids), indent=2) + "\n")
        written.append(name)
    return written


def main() -> None:
    ids: dict[str, str] = {}
    print("hooks:", ", ".join(hook_fixtures(ids)))
    print("records:", ", ".join(record_fixtures(ids)))


def pane_fixtures() -> list[str]:
    written: list[str] = []
    for pane in sorted((FIXTURES / "panes").glob("*.txt")):
        text = pane.read_text()
        text = re.sub(rf"{re.escape(USER)}@{re.escape(HOST)}", "owner@host", text, flags=re.I)
        text = re.sub(r"session_01[0-9A-Za-z]+", "session_00000000000000000000000000", text)
        text = UUID.sub("00000000-0000-4000-8000-000000000000", text)
        text = text.replace(HOME, "/Users/owner").replace(USER, "owner")
        pane.write_text(text)
        written.append(pane.stem)
    return written


if __name__ == "__main__":
    main()
    print("panes:", ", ".join(pane_fixtures()))
