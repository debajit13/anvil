from __future__ import annotations

import re

from anvil.review.prompt import split_diff

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(?P<start>\d+)(?:,(?P<count>\d+))? @@")


def new_side_lines(diff: str) -> dict[str, set[int]]:
    lines: dict[str, set[int]] = {}
    for path, piece in split_diff(diff):
        found = lines.setdefault(path, set())
        current = 0
        in_hunk = False
        for row in piece.splitlines():
            header = HUNK.match(row)
            if header:
                current = int(header["start"])
                in_hunk = True
                continue
            if not in_hunk or row.startswith("\\"):
                continue
            if row.startswith("+"):
                found.add(current)
                current += 1
            elif row.startswith("-"):
                continue
            else:
                found.add(current)
                current += 1
    return lines
