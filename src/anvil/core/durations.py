from __future__ import annotations

import re
from datetime import timedelta

DURATION = re.compile(r"^\s*(?P<amount>\d+(?:\.\d+)?)\s*(?P<unit>s|m|h|d)?\s*$")
UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse(text: str) -> timedelta:
    found = DURATION.match(text)
    if not found:
        raise ValueError(f"{text!r} is not a duration (like 90s, 10m, 1h, 2d)")
    return timedelta(seconds=float(found["amount"]) * UNITS[found["unit"] or "s"])
