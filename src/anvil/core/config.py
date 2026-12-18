from __future__ import annotations

import dataclasses
import json
import os
import tomllib
import types
import typing
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from anvil.core import paths

ENV_PREFIX = "ANVIL__"
Source = Literal["default", "file", "env"]
MergeClass = Literal["claude", "human", "both", "never"]
MERGE_CLASSES: tuple[str, ...] = typing.get_args(MergeClass)


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class WorkersConfig:
    max_live: int = 4
    owner_instructions: bool = True


@dataclass(frozen=True)
class WipConfig:
    open_prs: int = 8
    pr_files: int = 30
    pr_lines: int = 1000


@dataclass(frozen=True)
class ModelsConfig:
    strong: str = "claude-opus-5-5"
    strong_effort: str = "xhigh"
    mid: str = "claude-sonnet-5-5"
    mid_effort: str = "medium"
    small: str = "claude-haiku-5-5"


@dataclass(frozen=True)
class RuntimeConfig:
    claude_bin: str = "claude"
    relay_limit: int = 700
    hold_ttl: int = 3600
    boot_timeout: int = 60
    fork_boot_timeout: int = 90
    compact_window: int = 300_000
    tmux_socket: str = ""
    tmux_width: int = 250
    tmux_height: int = 50


@dataclass(frozen=True)
class ReviewConfig:
    enabled: bool = True
    after_ci: bool = True
    max_rounds: int = 3
    model: str = ""
    effort: str = "high"
    timeout: int = 600
    max_turns: int = 40
    max_input_tokens: int = 60_000
    daily_budget: int = 2_000_000


@dataclass(frozen=True)
class MergeConfig:
    enabled: bool = True
    strategy: Literal["squash", "merge", "rebase"] = "squash"
    require_spec: bool = True
    require_picture: bool = True
    tolerated_checks: list[str] = field(default_factory=list[str])
    delete_branch: bool = True


@dataclass(frozen=True)
class PrsConfig:
    pass_every: int = 300
    probe_every: int = 60
    watch_own: bool = False
    extra: list[str] = field(default_factory=list[str])
    flake_signatures: list[str] = field(default_factory=lambda: [
        "The runner has received a shutdown signal",
        "No space left on device",
        "Could not resolve host",
        "ECONNRESET",
        "The operation was canceled",
    ])
    rebuild_flakes: bool = True


@dataclass(frozen=True)
class WebConfig:
    enabled: bool = True
    port: int = 7317
    stream_poll: float = 1.0


@dataclass(frozen=True)
class DigestConfig:
    interval: int = 600
    max_rows: int = 60
    max_prompt_tokens: int = 8000
    budget_calls: int = 6
    budget_window_minutes: int = 59
    raw_after_minutes: int = 25
    model: str = ""
    timeout: int = 90


@dataclass(frozen=True)
class CoordinatorConfig:
    restart_tokens: int = 180_000
    model: str = ""
    effort: str = ""
    remote_control: bool = True
    owner: str = ""


@dataclass(frozen=True)
class HeavyConfig:
    slots: int = 0
    cores_per_slot: int = 6
    load_factor: float = 1.5
    poll: float = 0.5
    kill_grace: float = 5.0


@dataclass(frozen=True)
class AccountsConfig:
    profiles: list[str] = field(default_factory=lambda: ["default"])
    dirs: dict[str, str] = field(default_factory=dict[str, str])
    coordinators_only: list[str] = field(default_factory=list[str])
    reserve: list[str] = field(default_factory=list[str])
    coordinator: str = ""
    read_every: int = 300
    cache_minutes: int = 15
    weekly_line: float = 95.0
    five_hour_line: float = 60.0
    weekly_prefer: float = 90.0
    probe: bool = True
    probe_timeout: int = 60


@dataclass(frozen=True)
class IssuesConfig:
    prefixes: dict[str, str] = field(default_factory=dict[str, str])


@dataclass(frozen=True)
class RepoConfig:
    path: str
    github: str = ""
    default_branch: str = "main"
    merge_class: MergeClass = "claude"
    conventions: list[str] = field(default_factory=list[str])
    notes: str = ""
    ui_paths: list[str] = field(default_factory=list[str])


@dataclass(frozen=True)
class Config:
    workers: WorkersConfig = field(default_factory=WorkersConfig)
    wip: WipConfig = field(default_factory=WipConfig)
    models: ModelsConfig = field(default_factory=ModelsConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    review: ReviewConfig = field(default_factory=ReviewConfig)
    merge: MergeConfig = field(default_factory=MergeConfig)
    prs: PrsConfig = field(default_factory=PrsConfig)
    web: WebConfig = field(default_factory=WebConfig)
    digest: DigestConfig = field(default_factory=DigestConfig)
    coordinator: CoordinatorConfig = field(default_factory=CoordinatorConfig)
    accounts: AccountsConfig = field(default_factory=AccountsConfig)
    heavy: HeavyConfig = field(default_factory=HeavyConfig)
    issues: IssuesConfig = field(default_factory=IssuesConfig)
    repos: dict[str, RepoConfig] = field(default_factory=dict[str, RepoConfig])


@dataclass(frozen=True)
class Loaded:
    config: Config
    sources: dict[str, Source]
    file: Path
    file_found: bool


TOML_ALIASES = {"merge_class": "class"}


def load(file: Path | None = None, environ: Mapping[str, str] | None = None) -> Loaded:
    target = file or paths.config_file()
    raw: dict[str, Any] = {}
    if target.exists():
        try:
            raw = tomllib.loads(target.read_text())
        except tomllib.TOMLDecodeError as bad:
            raise ConfigError(f"{target}: {bad}") from bad
    env_layer = _env_layer(os.environ if environ is None else environ)
    sources: dict[str, Source] = {}
    config = _build_config(raw, env_layer, sources)
    return Loaded(config, sources, target, target.exists())


def _env_layer(environ: Mapping[str, str]) -> dict[tuple[str, str], str]:
    layer: dict[tuple[str, str], str] = {}
    for name, value in environ.items():
        if not name.startswith(ENV_PREFIX):
            continue
        parts = name[len(ENV_PREFIX):].lower().split("__")
        if len(parts) != 2:
            raise ConfigError(f"{name}: expected {ENV_PREFIX}<SECTION>__<KEY>")
        layer[(parts[0], parts[1])] = value
    return layer


def _build_config(raw: dict[str, Any], env: dict[tuple[str, str], str],
                  sources: dict[str, Source]) -> Config:
    known = {f.name for f in dataclasses.fields(Config)}
    for name in raw:
        if name not in known:
            raise ConfigError(f"unknown section [{name}]")
    for section, key in env:
        if section not in known or section in ("repos", "issues"):
            raise ConfigError(f"{ENV_PREFIX}{section.upper()}__{key.upper()}: no such setting")
    values: dict[str, Any] = {}
    hints = typing.get_type_hints(Config)
    for section_field in dataclasses.fields(Config):
        name = section_field.name
        table = raw.get(name, {})
        if not isinstance(table, dict):
            raise ConfigError(f"[{name}] must be a table")
        if name == "repos":
            values[name] = _build_repos(typing.cast(dict[str, Any], table), sources)
            continue
        section_env = {k: v for (s, k), v in env.items() if s == name}
        values[name] = _build_section(name, hints[name], typing.cast(dict[str, Any], table),
                                      section_env, sources)
    return Config(**values)


def _build_section(prefix: str, cls: type[Any], table: dict[str, Any],
                   env: dict[str, str], sources: dict[str, Source]) -> Any:
    hints = typing.get_type_hints(cls)
    by_toml_key = {TOML_ALIASES.get(f.name, f.name): f for f in dataclasses.fields(cls)}
    for key in [*table, *env]:
        if key not in by_toml_key:
            raise ConfigError(f"unknown setting {prefix}.{key}")
    values: dict[str, Any] = {}
    for toml_key, item in by_toml_key.items():
        path = f"{prefix}.{toml_key}"
        if toml_key in env:
            values[item.name] = _coerce_env(path, env[toml_key], hints[item.name])
            sources[path] = "env"
        elif toml_key in table:
            values[item.name] = _check(path, table[toml_key], hints[item.name])
            sources[path] = "file"
        elif item.default is dataclasses.MISSING and item.default_factory is dataclasses.MISSING:
            raise ConfigError(f"missing required setting {path}")
        else:
            sources[path] = "default"
    return cls(**values)


def _build_repos(table: dict[str, Any], sources: dict[str, Source]) -> dict[str, RepoConfig]:
    repos: dict[str, RepoConfig] = {}
    for name, body in table.items():
        if not isinstance(body, dict):
            raise ConfigError(f"[repos.{name}] must be a table")
        repos[name] = _build_section(f"repos.{name}", RepoConfig,
                                     typing.cast(dict[str, Any], body), {}, sources)
    return repos


def _check(path: str, value: Any, hint: Any) -> Any:
    origin = typing.get_origin(hint)
    if origin is Literal:
        allowed = typing.get_args(hint)
        if value not in allowed:
            raise ConfigError(f"{path}: {value!r} is not one of {', '.join(allowed)}")
        return value
    if origin is list:
        (inner,) = typing.get_args(hint)
        if not isinstance(value, list):
            raise ConfigError(f"{path}: expected a list")
        return [_check(f"{path}[]", v, inner) for v in typing.cast(list[Any], value)]
    if origin is dict:
        key_type, value_type = typing.get_args(hint)
        if not isinstance(value, dict):
            raise ConfigError(f"{path}: expected a table")
        entries = typing.cast(dict[Any, Any], value).items()
        return {_check(path, k, key_type): _check(f"{path}.{k}", v, value_type)
                for k, v in entries}
    if isinstance(hint, type | types.UnionType) and _is_instance(value, hint):
        return value
    raise ConfigError(f"{path}: expected {_type_name(hint)}, got {type(value).__name__}")


def _is_instance(value: Any, hint: Any) -> bool:
    if hint is int:
        return isinstance(value, int) and not isinstance(value, bool)
    if hint is float:
        return isinstance(value, int | float) and not isinstance(value, bool)
    return isinstance(value, hint)


def _coerce_env(path: str, text: str, hint: Any) -> Any:
    if hint is bool:
        lowered = text.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
        raise ConfigError(f"{path}: {text!r} is not a boolean")
    if hint is int:
        try:
            return int(text)
        except ValueError as bad:
            raise ConfigError(f"{path}: {text!r} is not an integer") from bad
    if typing.get_origin(hint) is list:
        return _check(path, [part.strip() for part in text.split(",") if part.strip()], hint)
    return _check(path, text, hint)


def _type_name(hint: Any) -> str:
    return getattr(hint, "__name__", str(hint))


def to_toml(loaded: Loaded) -> str:
    lines: list[str] = []
    config = loaded.config
    for section_field in dataclasses.fields(Config):
        name = section_field.name
        section = getattr(config, name)
        if name == "repos":
            for repo_name, repo in typing.cast(dict[str, RepoConfig], section).items():
                _emit_table(lines, f"repos.{repo_name}", repo, loaded.sources)
            continue
        _emit_table(lines, name, section, loaded.sources)
    return "\n".join(lines).rstrip() + "\n"


def _emit_table(lines: list[str], prefix: str, section: Any, sources: dict[str, Source]) -> None:
    lines.append(f"[{prefix}]")
    nested: list[tuple[str, dict[str, Any]]] = []
    for item in dataclasses.fields(section):
        key = TOML_ALIASES.get(item.name, item.name)
        value = getattr(section, item.name)
        origin = sources.get(f"{prefix}.{key}", "default")
        if isinstance(value, dict):
            nested.append((key, typing.cast(dict[str, Any], value)))
            continue
        lines.append(f"{key} = {_toml_value(value)}  # {origin}")
    lines.append("")
    for key, table in nested:
        origin = sources.get(f"{prefix}.{key}", "default")
        lines.append(f"[{prefix}.{key}]  # {origin}")
        lines.extend(f"{_toml_key(k)} = {_toml_value(v)}" for k, v in table.items())
        lines.append("")


def _toml_key(key: str) -> str:
    return key if key.replace("_", "").replace("-", "").isalnum() else json.dumps(key)


def _toml_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in typing.cast(list[Any], value)) + "]"
    return json.dumps(value)


def to_json(loaded: Loaded) -> str:
    return json.dumps({"file": str(loaded.file), "file_found": loaded.file_found,
                       "config": dataclasses.asdict(loaded.config), "sources": loaded.sources},
                      indent=2, sort_keys=True)
