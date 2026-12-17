from __future__ import annotations

import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from anvil.core import jsonish, proc

LEAN_FLAGS = ("--output-format", "json", "--safe-mode", "--strict-mcp-config",
              "--disable-slash-commands", "--no-session-persistence")
READ_TOOLS = "Read,Grep,Glob,Bash"
READ_ALLOW = "Read Grep Glob Bash(git diff:*) Bash(git log:*) Bash(git show:*)"
DROPPED_ENV = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID", "ANVIL_SEAT",
               "ANVIL_COORD", "TMUX", "TMUX_PANE")

Runner = Callable[..., proc.Result]


@dataclass(frozen=True)
class PrintSpec:
    claude_bin: str
    model: str
    prompt: str
    cwd: Path
    timeout: float
    effort: str = ""
    max_turns: int = 0
    read_only_tools: bool = False
    config_dir: str = ""


@dataclass(frozen=True)
class PrintResult:
    ok: bool
    text: str
    tokens: int
    cost: float
    error: str = ""
    turns: int = 0


def argv(spec: PrintSpec) -> list[str]:
    args = [spec.claude_bin, "-p", "--model", spec.model, *LEAN_FLAGS]
    if spec.effort:
        args += ["--effort", spec.effort]
    if spec.read_only_tools:
        args += ["--tools", READ_TOOLS, "--allowedTools", READ_ALLOW,
                 "--permission-mode", "dontAsk"]
    else:
        args += ["--tools", ""]
    if spec.max_turns:
        args += ["--max-turns", str(spec.max_turns)]
    return args


def environment(spec: PrintSpec, base: Mapping[str, str] | None = None) -> dict[str, str]:
    source = os.environ if base is None else base
    env = {k: v for k, v in source.items() if k not in DROPPED_ENV}
    if spec.config_dir:
        env["CLAUDE_CONFIG_DIR"] = spec.config_dir
    return env


def tokens_of(usage: jsonish.Obj) -> int:
    keys = ("input_tokens", "output_tokens", "cache_creation_input_tokens",
            "cache_read_input_tokens")
    return int(sum(jsonish.number(usage, key) or 0 for key in keys))


def _envelope(stdout: str) -> jsonish.Obj | None:
    whole = jsonish.loads_obj(stdout.strip())
    if whole is not None:
        return whole
    lines = stdout.strip().splitlines()
    return jsonish.loads_obj(lines[-1]) if lines else None


def parse(result: proc.Result) -> PrintResult:
    envelope = _envelope(result.stdout)
    if envelope is None:
        why = result.describe() if not result.ok else "claude -p printed no JSON"
        return PrintResult(False, "", 0, 0.0, error=why)
    tokens = tokens_of(jsonish.obj(envelope, "usage"))
    cost = jsonish.number(envelope, "total_cost_usd") or 0.0
    turns = jsonish.integer(envelope, "num_turns") or 0
    text = jsonish.text(envelope, "result")
    if envelope.get("is_error") or jsonish.text(envelope, "subtype") != "success":
        errors = "; ".join(str(e) for e in jsonish.items(envelope, "errors"))
        why = errors or jsonish.text(envelope, "subtype") or "claude -p failed"
        return PrintResult(False, text, tokens, cost, error=why, turns=turns)
    return PrintResult(True, text, tokens, cost, turns=turns)


def call(spec: PrintSpec, run: Runner = proc.run,
         env: Mapping[str, str] | None = None) -> PrintResult:
    result = run(argv(spec), timeout=spec.timeout, cwd=spec.cwd, env=environment(spec, env),
                 stdin=spec.prompt)
    if result.timed_out:
        return PrintResult(False, "", 0, 0.0, error=result.describe())
    return parse(result)
