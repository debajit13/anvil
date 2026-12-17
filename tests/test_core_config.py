from __future__ import annotations

import tomllib
from pathlib import Path

import pytest

from anvil.core import config
from anvil.core.config import ConfigError


def write(tmp_path: Path, body: str) -> Path:
    target = tmp_path / "config.toml"
    target.write_text(body)
    return target


def test_no_file_gives_the_documented_defaults(tmp_path: Path) -> None:
    loaded = config.load(tmp_path / "missing.toml", {})
    assert not loaded.file_found
    assert loaded.config.workers.max_live == 4
    assert loaded.config.wip.open_prs == 8
    assert loaded.config.models.strong == "claude-opus-5-5"
    assert loaded.config.runtime.relay_limit == 700
    assert loaded.config.review.max_rounds == 3
    assert loaded.config.coordinator.restart_tokens == 180_000
    assert set(loaded.sources.values()) == {"default"}


def test_a_file_value_beats_the_default(tmp_path: Path) -> None:
    loaded = config.load(write(tmp_path, "[workers]\nmax_live = 2\n"), {})
    assert loaded.config.workers.max_live == 2
    assert loaded.sources["workers.max_live"] == "file"
    assert loaded.sources["wip.open_prs"] == "default"


def test_env_beats_the_file(tmp_path: Path) -> None:
    loaded = config.load(write(tmp_path, "[workers]\nmax_live = 2\n"),
                         {"ANVIL__WORKERS__MAX_LIVE": "6"})
    assert loaded.config.workers.max_live == 6
    assert loaded.sources["workers.max_live"] == "env"


def test_env_values_are_coerced_by_type(tmp_path: Path) -> None:
    loaded = config.load(tmp_path / "none.toml", {
        "ANVIL__REVIEW__AFTER_CI": "false",
        "ANVIL__ACCOUNTS__PROFILES": "default, work",
        "UNRELATED": "x",
    })
    assert loaded.config.review.after_ci is False
    assert loaded.config.accounts.profiles == ["default", "work"]


@pytest.mark.parametrize(("body", "message"), [
    ("[workers]\nmax_lives = 2\n", "unknown setting workers.max_lives"),
    ("[wokers]\nmax_live = 2\n", "unknown section [wokers]"),
    ("[workers]\nmax_live = \"two\"\n", "workers.max_live: expected int, got str"),
    ("[workers]\nmax_live = true\n", "workers.max_live: expected int, got bool"),
    ("[accounts]\nprofiles = \"default\"\n", "accounts.profiles: expected a list"),
    ("[repos.sandbox]\nclass = \"claude\"\n", "missing required setting repos.sandbox.path"),
    ("[repos.sandbox]\npath = \"/x\"\nclass = \"yolo\"\n", "is not one of claude, human, both"),
    ("workers = 3\n", "[workers] must be a table"),
    ("[workers\n", "config.toml"),
])
def test_a_bad_file_is_refused_with_the_key(tmp_path: Path, body: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message.replace("[", r"\[").replace("]", r"\]")):
        config.load(write(tmp_path, body), {})


@pytest.mark.parametrize(("name", "value", "message"), [
    ("ANVIL__WORKERS__NOPE", "1", "unknown setting workers.nope"),
    ("ANVIL__WORKERS", "1", "expected ANVIL__<SECTION>__<KEY>"),
    ("ANVIL__WORKERS__MAX_LIVE", "four", "is not an integer"),
    ("ANVIL__REVIEW__AFTER_CI", "maybe", "is not a boolean"),
    ("ANVIL__REPOS__PATH", "/x", "no such setting"),
])
def test_a_bad_env_value_is_refused(tmp_path: Path, name: str, value: str, message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        config.load(tmp_path / "none.toml", {name: value})


def test_repos_and_prefixes_load(tmp_path: Path) -> None:
    loaded = config.load(write(tmp_path, """
[issues.prefixes]
SBX = "owner/sandbox"

[repos.sandbox]
path = "~/.anvil-sandbox/anvil-sandbox"
github = "owner/sandbox"
class = "claude"
ui_paths = ["ui/"]
"""), {})
    repo = loaded.config.repos["sandbox"]
    assert repo.merge_class == "claude"
    assert repo.default_branch == "main"
    assert repo.ui_paths == ["ui/"]
    assert loaded.config.issues.prefixes == {"SBX": "owner/sandbox"}
    assert loaded.sources["repos.sandbox.class"] == "file"


def test_show_round_trips_through_toml(tmp_path: Path) -> None:
    loaded = config.load(write(tmp_path, """
[workers]
max_live = 3
[issues.prefixes]
SBX = "owner/sandbox"
[repos.sandbox]
path = "/tmp/s"
conventions = ["uv run pytest"]
"""), {"ANVIL__WIP__OPEN_PRS": "5"})
    text = config.to_toml(loaded)
    assert "max_live = 3  # file" in text
    assert "open_prs = 5  # env" in text
    assert "pr_files = 30  # default" in text
    reparsed = config.load(write(tmp_path, text), {})
    assert reparsed.config == loaded.config
    assert tomllib.loads(text)["repos"]["sandbox"]["class"] == "claude"


def test_json_names_every_source(tmp_path: Path) -> None:
    text = config.to_json(config.load(tmp_path / "none.toml", {}))
    assert '"workers.max_live": "default"' in text


def test_load_reads_the_process_environment_by_default(monkeypatch: pytest.MonkeyPatch,
                                                       tmp_path: Path) -> None:
    monkeypatch.setenv("ANVIL__RUNTIME__TMUX_SOCKET", "from-env")
    assert config.load(tmp_path / "none.toml").config.runtime.tmux_socket == "from-env"
