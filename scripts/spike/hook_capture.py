import json
import sys
import time
from pathlib import Path

OUT = Path("/tmp/anvil-dev/spike/hooks")


def main() -> int:
    event = sys.argv[1] if len(sys.argv) > 1 else "unknown"
    raw = sys.stdin.read()
    try:
        payload = json.loads(raw)
    except ValueError:
        payload = {"unparsed": raw[:2000]}
    OUT.mkdir(parents=True, exist_ok=True)
    line = {"at": time.time(), "argv_event": event, "payload": payload}
    with (OUT / "events.jsonl").open("a") as handle:
        handle.write(json.dumps(line) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
