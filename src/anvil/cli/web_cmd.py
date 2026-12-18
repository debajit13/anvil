from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any

from anvil.cli.common import help_handler
from anvil.cli.fleetctx import SEAT_ENV, Fleet, fail
from anvil.core import paths
from anvil.web import auth

NOT_RUNNING = 3
PROBE_TIMEOUT = 2.0


def register(commands: Any) -> None:
    parser: argparse.ArgumentParser = commands.add_parser(
        "web", help="the owner's board in the browser (served by anvild on 127.0.0.1)")
    sub = parser.add_subparsers(title="web commands", metavar="<command>")
    parser.set_defaults(handler=help_handler(parser))
    opened = sub.add_parser("open", help="sign this browser in with a one-time link and open it")
    opened.add_argument("--print", action="store_true", dest="print_only",
                        help="print the link instead of opening a browser")
    opened.set_defaults(handler=run_open)
    link = sub.add_parser("link", help="print a one-time sign-in link for another browser or "
                                       "device (the board listens on 127.0.0.1 only)")
    link.set_defaults(handler=run_open, print_only=True)
    status = sub.add_parser("status", help="is the board up, and is it built?")
    status.set_defaults(handler=run_status)


def base_url(port: int) -> str:
    return f"http://127.0.0.1:{port}"


def board_up(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url(port)}/api/board", timeout=PROBE_TIMEOUT):
            return True
    except urllib.error.HTTPError as answered:
        return answered.code == 401
    except (urllib.error.URLError, OSError):
        return False


def board_is_ours(port: int) -> bool:
    try:
        saved = (paths.web_dir() / auth.TOKEN_FILE).read_text().strip()
    except OSError:
        return False
    request = urllib.request.Request(f"{base_url(port)}/api/board",
                                     headers={"Cookie": f"{auth.COOKIE}={saved}"})
    try:
        with urllib.request.urlopen(request, timeout=PROBE_TIMEOUT):
            return True
    except (urllib.error.URLError, OSError):
        return False


def run_open(args: argparse.Namespace) -> int:
    if os.environ.get(SEAT_ENV):
        return fail("the board is the owner's; workers do not open it")
    fleet = Fleet()
    try:
        port = fleet.config.web.port
        if not board_up(port):
            return fail(f"the board is not answering on {base_url(port)}: is anvild running "
                        "(`anvil daemon status`)?", NOT_RUNNING)
        auth.token()
        link = f"{base_url(port)}/open?code={auth.new_link(fleet.conn)}"
    finally:
        fleet.close()
    opener = shutil.which("open") or shutil.which("xdg-open")
    if args.print_only or opener is None:
        print(link)
        print("one use, within 10 minutes", file=sys.stderr)
        return 0
    subprocess.run([opener, link], check=False)
    print(f"opened the board at {base_url(port)}")
    return 0


def run_status(_args: argparse.Namespace) -> int:
    fleet = Fleet()
    try:
        port = fleet.config.web.port
    finally:
        fleet.close()
    built = (paths.ui_dist() / "index.html").is_file()
    up = board_up(port)
    print(f"board: {'up' if up else 'down'} at {base_url(port)}; "
          f"ui {'built' if built else 'not built (npm run build in ui/)'}")
    return 0 if up and built else 1
