from __future__ import annotations

import pytest

from anvil.briefs import roles, verdict
from anvil.briefs.document import parse
from anvil.briefs.rules import Finding
from anvil.core.config import ModelsConfig

MODELS = ModelsConfig()


@pytest.mark.parametrize(("text", "areas"), [
    ("Add a column with a migration.", ["database migration"]),
    ("Fix the refund total.", ["money"]),
    ("Check the user's permissions first.", ["permissions"]),
    ("A race condition in the cache.", ["concurrency"]),
    ("Delete the old user records.", ["data deletion"]),
    ("Rotate the API token.", ["security"]),
    ("Add multiply to calc.", []),
])
def test_risk_areas(text: str, areas: list[str]) -> None:
    assert verdict.risk_areas(parse(f"# T\n{text}")) == areas


def test_a_plain_brief_is_spawnable_and_a_risky_one_must_be_read() -> None:
    assert verdict.decide(parse("# T\nAdd multiply."), []).verdict == "SPAWNABLE"
    read = verdict.decide(parse("# T\nAdd a migration."), [])
    assert read.verdict == "READ"
    assert read.summary == "READ (touches database migration)"


def test_a_lint_error_makes_it_read() -> None:
    found = verdict.decide(parse("# T"), [Finding("acceptance", "error", "x"),
                                         Finding("stop-condition", "info", "y")])
    assert found.reasons == ("lint error: acceptance",)


@pytest.mark.parametrize(("profile", "declared", "role"), [
    ("bug", None, "root-cause"),
    ("feature", None, "mechanical"),
    ("feature", "design", "design"),
    ("research", None, None),
    (None, None, None),
    (None, "Chore", "chore"),
])
def test_role_for(profile: str | None, declared: str | None, role: str | None) -> None:
    assert roles.role_for(profile, declared) == role


def test_an_unknown_role_is_refused() -> None:
    with pytest.raises(roles.RoleError, match="not one of"):
        roles.role_for("feature", "wizard")


def choose(**overrides: object) -> roles.Choice:
    values: dict[str, object] = {"requested": None, "brief_model": None, "role": None,
                                 "profile": None, "spawnable": True, "points": None}
    values.update(overrides)
    return roles.choose(MODELS, **values)  # type: ignore[arg-type]


def test_model_by_role() -> None:
    assert (choose(role="root-cause").model, choose(role="root-cause").effort) == (
        MODELS.strong, MODELS.strong_effort)
    assert choose(role="mechanical").model == MODELS.mid
    assert (choose(role="chore").model, choose(role="chore").effort) == (MODELS.small, "")
    reading = choose(profile="research")
    assert (reading.model, reading.effort) == (MODELS.mid, "medium")


def test_requested_and_brief_models_win_in_that_order() -> None:
    assert choose(requested=MODELS.small, brief_model=MODELS.strong).model == MODELS.small
    assert choose(brief_model=MODELS.strong, role="chore").model == MODELS.strong


def test_effort_is_lowered_for_a_spawnable_small_ticket_only() -> None:
    assert choose(role="root-cause", points=1).effort == "high"
    assert choose(role="mechanical", points=0.5).effort == "low"
    assert choose(role="root-cause", points=2).effort == MODELS.strong_effort
    assert choose(role="root-cause", points=1, spawnable=False).effort == MODELS.strong_effort
    assert choose(role="chore", points=1).effort == ""


def test_lower_stops_at_the_bottom() -> None:
    assert roles.lower("low") == "low"
    assert roles.lower("custom") == "custom"
