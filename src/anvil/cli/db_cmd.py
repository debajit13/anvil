from __future__ import annotations

import argparse
from typing import Any

from anvil.cli.common import help_handler
from anvil.core import db, paths


def register(commands: Any) -> None:
    group: argparse.ArgumentParser = commands.add_parser("db", help="the state database")
    sub = group.add_subparsers(title="db commands", metavar="<action>")
    migrate = sub.add_parser("migrate", help="apply pending migrations to the state database")
    migrate.add_argument("--status", action="store_true",
                         help="list applied and pending migrations, change nothing")
    migrate.set_defaults(handler=run_migrate)
    group.set_defaults(handler=help_handler(group))


def run_migrate(args: argparse.Namespace) -> int:
    target = paths.db_path()
    conn = db.open_db(target)
    try:
        migrations = db.bundled_migrations()
        if args.status:
            todo = {m.version for m in db.pending(conn, migrations)}
            print(f"database: {target}")
            for m in migrations:
                mark = "pending" if m.version in todo else "applied"
                print(f"  {m.version:04d} {m.name:<24} {mark}")
            return 0
        applied = db.migrate(conn, migrations)
    finally:
        conn.close()
    print(f"database: {target}")
    if not applied:
        print("  up to date")
    for m in applied:
        print(f"  applied {m.version:04d} {m.name}")
    return 0
