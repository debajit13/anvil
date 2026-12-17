import json
import sys
import time
from pathlib import Path

raw = sys.stdin.read()
out = Path("/tmp/anvil-dev/spike/statusline")
out.mkdir(parents=True, exist_ok=True)
(out / f"{time.time():.3f}.json").write_text(raw)
try:
    limits = json.loads(raw).get("rate_limits")
except ValueError:
    limits = None
print(f"spike-statusline rate_limits={'yes' if limits else 'no'}")
