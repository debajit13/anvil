from __future__ import annotations

import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Result:
    argv: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str
    seconds: float
    timed_out: bool = False
    missing: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.missing

    def describe(self) -> str:
        if self.missing:
            return f"{self.argv[0]}: not found"
        if self.timed_out:
            return f"{self.argv[0]}: timed out after {self.seconds:.1f}s"
        if self.returncode != 0:
            tail = (self.stderr or self.stdout).strip().splitlines()[-1:] or [""]
            return f"{self.argv[0]}: exit {self.returncode}: {tail[0]}"
        return f"{self.argv[0]}: ok"


MISSING_BINARY = 127
TIMED_OUT = 124


def run(
    argv: Sequence[str],
    timeout: float,
    *,
    cwd: Path | None = None,
    env: Mapping[str, str] | None = None,
    stdin: str | None = None,
) -> Result:
    args = tuple(argv)
    started = time.monotonic()
    try:
        done = subprocess.run(
            args,
            cwd=cwd,
            env=dict(env) if env is not None else None,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as missing:
        return Result(args, MISSING_BINARY, "", str(missing), time.monotonic() - started,
                      missing=True)
    except subprocess.TimeoutExpired as expired:
        return Result(args, TIMED_OUT, _text(expired.stdout), _text(expired.stderr),
                      time.monotonic() - started, timed_out=True)
    return Result(args, done.returncode, done.stdout, done.stderr, time.monotonic() - started)


def _text(output: bytes | str | None) -> str:
    if output is None:
        return ""
    if isinstance(output, bytes):
        return output.decode("utf-8", "replace")
    return output
