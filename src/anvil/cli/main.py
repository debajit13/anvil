from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from importlib.metadata import PackageNotFoundError, version

from anvil.cli import (
    accounts_cmd,
    ask_cmd,
    brief_cmd,
    config_cmd,
    coord_cmd,
    cost_cmd,
    daemon_cmd,
    db_cmd,
    digest_cmd,
    events_cmd,
    fleet_cmd,
    heavy_cmd,
    lifecycle_cmd,
    ops_cmd,
    pr_cmd,
    web_cmd,
)
from anvil.cli.common import USAGE_ERROR, Handler
from anvil.core.config import ConfigError
from anvil.core.db import MigrationError

GROUPS = (fleet_cmd, lifecycle_cmd, brief_cmd, events_cmd, pr_cmd, ask_cmd, web_cmd,
          accounts_cmd, cost_cmd, digest_cmd, heavy_cmd, coord_cmd, daemon_cmd, config_cmd,
          ops_cmd, db_cmd)


def anvil_version() -> str:
    try:
        return version("anvil")
    except PackageNotFoundError:
        return "unknown"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="anvil",
        description="A local fleet of Claude Code sessions: one coordinator dispatches tickets "
                    "to workers that each end as a pull request, under a token-free supervisor.",
    )
    parser.add_argument("--version", action="version", version=f"anvil {anvil_version()}")
    commands = parser.add_subparsers(title="commands", metavar="<command>")
    for group in GROUPS:
        group.register(commands)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handler: Handler | None = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return USAGE_ERROR
    try:
        return handler(args)
    except (ConfigError, MigrationError) as problem:
        print(f"anvil: {problem}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
