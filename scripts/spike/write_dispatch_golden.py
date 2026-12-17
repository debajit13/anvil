from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from tests.test_briefs_protocols import CASES, GOLDEN  # noqa: E402

from anvil.briefs.protocols import compose_dispatch  # noqa: E402

GOLDEN.mkdir(parents=True, exist_ok=True)
for name, dispatch in CASES.items():
    (GOLDEN / f"{name}.md").write_text(compose_dispatch(dispatch))
    print(f"wrote {GOLDEN / name}.md")
