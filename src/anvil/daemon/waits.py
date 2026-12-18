from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from anvil.core import jsonish, proc
from anvil.events import store
from anvil.fleet import seats
from anvil.github.gh import GhRunner
from anvil.runtime.deliver import Delivery, Mode

SOURCE = "anvild"
PR_WAIT = re.compile(r"^pr\s+(?P<repo>[\w.-]+/[\w.-]+)#(?P<number>\d+)$")
TAG_WAIT = re.compile(r"^tag\s+(?P<repo>[\w.-]+/[\w.-]+)\s+(?P<tag>\S+)$")
NPM_WAIT = re.compile(r"^npm\s+(?P<spec>\S+@\S+)$")
NPM_TIMEOUT = 30.0


class Runner(Protocol):
    def __call__(self, argv: Sequence[str], *, timeout: float) -> proc.Result: ...


class Teller(Protocol):
    def deliver(self, uuid: str, text: str, sender: str | None, mode: Mode,
                timeout: float = 300.0) -> Delivery: ...


@dataclass(frozen=True)
class Probe:
    met: bool
    known: bool = True
    detail: str = ""


def probe(wait_on: str, gh: GhRunner, npm: Runner = proc.run) -> Probe:
    text = wait_on.strip()
    if found := PR_WAIT.match(text):
        result = gh.run(["pr", "view", found["number"], "--repo", found["repo"], "--json",
                         "state"])
        state = jsonish.text(jsonish.loads_obj(result.stdout) or {}, "state") if result.ok else ""
        return Probe(state == "MERGED", detail=f"is {state.lower() or 'unreadable'}")
    if found := TAG_WAIT.match(text):
        result = gh.run(["api", f"repos/{found['repo']}/git/ref/tags/{found['tag']}"])
        return Probe(result.ok, detail="exists" if result.ok else "not there yet")
    if found := NPM_WAIT.match(text):
        result = npm(["npm", "view", found["spec"], "version"], timeout=NPM_TIMEOUT)
        published = result.ok and bool(result.stdout.strip())
        return Probe(published, detail="is published" if published else "not published yet")
    return Probe(met=False, known=False,
                 detail="not a wait Anvil can check (pr owner/repo#N, tag owner/repo TAG, "
                        "npm pkg@ver)")


def check(conn: sqlite3.Connection, runtime: Teller, gh: GhRunner, *,
          npm: Runner = proc.run, now: datetime | None = None) -> int:
    met = 0
    for seat in seats.all_seats(conn, include_gone=False):
        if not seat.wait_on:
            continue
        found = probe(seat.wait_on, gh, npm)
        if not found.met:
            continue
        wait_on = seat.wait_on
        seats.update(conn, seat.uuid, {"wait_on": None}, actor="anvil")
        runtime.deliver(seat.uuid, f"Anvil: your declared wait is over: `{wait_on}` "
                        f"{found.detail}. Carry on.", None, "when_idle", timeout=0.0)
        store.add(conn, SOURCE, "seat.wait_met", f"{seat.uuid}:{wait_on}",
                  f"{seat.label}: `{wait_on}` {found.detail}; told the worker.", now=now)
        met += 1
    return met
