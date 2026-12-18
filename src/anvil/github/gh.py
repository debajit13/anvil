from __future__ import annotations

import re
import time
from collections.abc import Callable
from typing import Protocol

from anvil.core import proc

GH = "gh"
GH_TIMEOUT = 60.0
RATE_LIMITED = re.compile(r"rate limit|secondary rate|abuse detection|HTTP 429", re.I)
BACKOFF = (5.0, 30.0)


class GhRunner(Protocol):
    def run(self, args: list[str], stdin: str | None = None) -> proc.Result: ...


def rate_limited(result: proc.Result) -> bool:
    return not result.ok and bool(RATE_LIMITED.search(result.stderr or result.stdout))


class Gh:
    def __init__(self, sleep: Callable[[float], None] = time.sleep) -> None:
        self._sleep = sleep

    def run(self, args: list[str], stdin: str | None = None) -> proc.Result:
        result = proc.run([GH, *args], timeout=GH_TIMEOUT, stdin=stdin)
        for pause in BACKOFF:
            if not rate_limited(result):
                break
            self._sleep(pause)
            result = proc.run([GH, *args], timeout=GH_TIMEOUT, stdin=stdin)
        return result
