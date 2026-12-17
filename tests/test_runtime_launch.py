from __future__ import annotations

import shlex
from pathlib import Path

from anvil.runtime.launch import LaunchSpec, launch_line

UUID = "00000000-0000-4000-8000-000000000001"


def spec(**overrides: object) -> LaunchSpec:
    values: dict[str, object] = {
        "uuid": UUID, "model": "claude-haiku-5-5", "effort": "low",
        "launch_dir": Path("/tmp/anvil dev/launch"),
        "settings_path": Path("/h/.anvil/hooks/settings.json"),
        "env": {"ANVIL_HOME": "/h/.anvil"},
    }
    values.update(overrides)
    return LaunchSpec(**values)  # type: ignore[arg-type]


def test_the_default_profile_launch_line() -> None:
    assert launch_line(spec()) == (
        "cd '/tmp/anvil dev/launch' && exec env -u CLAUDE_CODE_CHILD_SESSION "
        "-u CLAUDE_CODE_SKIP_PROMPT_HISTORY -u CLAUDECODE -u CLAUDE_CODE_ENTRYPOINT "
        "-u CLAUDE_CONFIG_DIR CLAUDE_CODE_AUTO_COMPACT_WINDOW=300000 "
        "CLAUDE_CODE_ENABLE_PROMPT_SUGGESTION=false BROWSER=none "
        f"ANVIL_SEAT={UUID} ANVIL_HOME=/h/.anvil claude --session-id {UUID} "
        "--model claude-haiku-5-5 --effort low --dangerously-skip-permissions "
        "--settings /h/.anvil/hooks/settings.json")


def test_a_named_profile_sets_the_config_dir_and_does_not_unset_it() -> None:
    line = launch_line(spec(config_dir="/h/.claude-work"))
    assert "CLAUDE_CONFIG_DIR=/h/.claude-work" in line
    assert "-u CLAUDE_CONFIG_DIR" not in line


def test_the_default_profile_never_points_at_dot_claude() -> None:
    assert "CLAUDE_CONFIG_DIR=" not in launch_line(spec())


def test_resume_replaces_session_id() -> None:
    words = shlex.split(launch_line(spec(resume=True)).split("&& exec ", 1)[1])
    assert words[words.index("--resume") + 1] == UUID
    assert "--session-id" not in words


def test_no_effort_means_no_flag() -> None:
    assert "--effort" not in launch_line(spec(effort=""))


def test_a_fork_resumes_the_source_under_a_fresh_id() -> None:
    words = shlex.split(launch_line(spec(fork_from="src-uuid")).split("&& exec ", 1)[1])
    start = words.index("--resume")
    assert words[start:start + 5] == ["--resume", "src-uuid", "--fork-session", "--session-id",
                                      UUID]
