from __future__ import annotations

import re
from pathlib import Path

import pytest

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FORBIDDEN = {
    "a home other than the placeholder": re.compile(r"/Users/(?!owner\b)[A-Za-z0-9_.-]+"),
    "a Remote Control session id": re.compile(r"session_01[0-9A-Za-z]{10,}"),
    "a credential-bearing record": re.compile(r'"(credential|accountUuid)"'),
    "a socket or bridge field": re.compile(r'"(bridgeSessionId|messagingSocketPath)"'),
}
FILES = sorted(p for p in FIXTURES.rglob("*") if p.is_file())


def test_there_are_fixtures() -> None:
    assert len(FILES) >= 20


@pytest.mark.parametrize("fixture", FILES, ids=lambda p: str(p.relative_to(FIXTURES)))
def test_a_fixture_holds_nothing_personal(fixture: Path) -> None:
    text = fixture.read_text(errors="replace")
    found = [what for what, pattern in FORBIDDEN.items() if pattern.search(text)]
    assert found == []
