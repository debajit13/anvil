from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from pathlib import Path

UNSET_ALWAYS = ("CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SKIP_PROMPT_HISTORY", "CLAUDECODE",
                "CLAUDE_CODE_ENTRYPOINT")
CONFIG_DIR_ENV = "CLAUDE_CONFIG_DIR"


@dataclass(frozen=True)
class LaunchSpec:
    uuid: str
    model: str
    effort: str
    launch_dir: Path
    settings_path: Path
    claude_bin: str = "claude"
    compact_window: int = 300_000
    config_dir: str | None = None
    resume: bool = False
    fork_from: str | None = None
    boot_timeout: float | None = None
    env: dict[str, str] = field(default_factory=dict[str, str])


def environment(spec: LaunchSpec) -> list[str]:
    assignments = {
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": str(spec.compact_window),
        "CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION": "false",
        "BROWSER": "none",
        "ANVIL_SEAT": spec.uuid,
        **spec.env,
    }
    if spec.config_dir:
        assignments = {CONFIG_DIR_ENV: spec.config_dir, **assignments}
    return [f"{key}={value}" for key, value in assignments.items()]


def unset_flags(spec: LaunchSpec) -> list[str]:
    names = [*UNSET_ALWAYS, *([] if spec.config_dir else [CONFIG_DIR_ENV])]
    return [part for name in names for part in ("-u", name)]


def claude_argv(spec: LaunchSpec) -> list[str]:
    if spec.fork_from:
        identity = ["--resume", spec.fork_from, "--fork-session", "--session-id", spec.uuid]
    elif spec.resume:
        identity = ["--resume", spec.uuid]
    else:
        identity = ["--session-id", spec.uuid]
    effort = ["--effort", spec.effort] if spec.effort else []
    return [spec.claude_bin, *identity, "--model", spec.model, *effort,
            "--dangerously-skip-permissions", "--settings", str(spec.settings_path)]


def launch_line(spec: LaunchSpec) -> str:
    command = ["env", *unset_flags(spec), *environment(spec), *claude_argv(spec)]
    return f"cd {shlex.quote(str(spec.launch_dir))} && exec {shlex.join(command)}"


def coordinator_line(workdir: Path, script: Path, assignments: dict[str, str]) -> str:
    names = [*UNSET_ALWAYS, *([] if CONFIG_DIR_ENV in assignments else [CONFIG_DIR_ENV])]
    unset = [part for name in names for part in ("-u", name)]
    pairs = [f"{key}={value}" for key, value in assignments.items()]
    command = ["env", *unset, *pairs, "/bin/sh", str(script)]
    return f"cd {shlex.quote(str(workdir))} && exec {shlex.join(command)}"
