from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="anvild",
                                     description="Anvil's supervisor daemon (loops arrive in "
                                                 "Phase 3).")
    parser.parse_args(argv)
    print("anvild: no loops yet; the supervisor is built in Phase 3", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
