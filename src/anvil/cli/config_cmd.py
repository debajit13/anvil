from __future__ import annotations

import argparse
import os
from typing import Any

from anvil.cli.common import help_handler
from anvil.core import config


def register(commands: Any) -> None:
    group: argparse.ArgumentParser = commands.add_parser("config", help="read the configuration")
    sub = group.add_subparsers(title="config commands", metavar="<action>")
    show = sub.add_parser("show", help="print the effective configuration and where each value "
                                       "came from (default, file or env)")
    show.add_argument("--json", action="store_true", help="print JSON instead of TOML")
    show.set_defaults(handler=run_show)
    group.set_defaults(handler=help_handler(group))


def run_show(args: argparse.Namespace) -> int:
    loaded = config.load(environ=os.environ)
    if args.json:
        print(config.to_json(loaded))
        return 0
    state = "found" if loaded.file_found else "not found, defaults apply"
    print(f"# config file: {loaded.file} ({state})")
    print(config.to_toml(loaded), end="")
    return 0
