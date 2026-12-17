from __future__ import annotations

from anvil.core import jsonish
from anvil.github.gh import GhRunner

STATES = frozenset({"OPEN", "CLOSED", "MERGED"})


class PullError(Exception):
    pass


def pr_state(gh: GhRunner, url: str) -> str:
    result = gh.run(["pr", "view", url, "--json", "state"])
    if not result.ok:
        raise PullError(f"gh pr view {url}: {result.describe()}")
    state = jsonish.text(jsonish.loads_obj(result.stdout) or {}, "state").upper()
    if state not in STATES:
        raise PullError(f"{url}: unexpected state {state!r}")
    return state
