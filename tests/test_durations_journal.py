from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from anvil.core import durations, paths
from anvil.handoff import journal


@pytest.mark.parametrize(("text", "seconds"), [("90", 90), ("90s", 90), ("10m", 600),
                                               ("1h", 3600), ("2d", 172800), ("1.5h", 5400)])
def test_durations(text: str, seconds: int) -> None:
    assert durations.parse(text) == timedelta(seconds=seconds)


def test_a_bad_duration_says_how() -> None:
    with pytest.raises(ValueError, match="like 90s"):
        durations.parse("soon")


def test_the_journal_keeps_its_last_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(paths.HOME_ENV, str(tmp_path))
    now = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)
    for n in range(journal.KEEP_LINES + 3):
        journal.add(f"batch {n}\n  handled", now=now)
    lines = journal.journal_path().read_text().splitlines()
    assert len(lines) == journal.KEEP_LINES
    assert lines[-1] == f"- 2026-12-17T09:00:00.000Z batch {journal.KEEP_LINES + 2} handled"
    assert journal.tail(2) == lines[-2:]
