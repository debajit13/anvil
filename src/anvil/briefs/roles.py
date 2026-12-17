from __future__ import annotations

from dataclasses import dataclass

from anvil.briefs.document import READING_PROFILES
from anvil.core.config import ModelsConfig

STRONG_ROLES = frozenset({"judge", "design", "root-cause", "plan", "review"})
MID_ROLES = frozenset({"mechanical"})
SMALL_ROLES = frozenset({"chore"})
ROLES = STRONG_ROLES | MID_ROLES | SMALL_ROLES
READING_EFFORT = "medium"
PROFILE_ROLES = {"bug": "root-cause", "feature": "mechanical", "techdebt": "mechanical",
                 "ui": "design"}
EFFORT_LADDER = ("low", "medium", "high", "xhigh", "max")
SMALL_TICKET_POINTS = 1.0


class RoleError(Exception):
    pass


@dataclass(frozen=True)
class Choice:
    model: str
    effort: str
    role: str | None
    why: str


def role_for(profile: str | None, declared: str | None) -> str | None:
    if declared:
        role = declared.strip().lower()
        if role not in ROLES:
            raise RoleError(f"role {role!r} is not one of {', '.join(sorted(ROLES))}")
        return role
    return PROFILE_ROLES.get(profile or "")


def lower(effort: str) -> str:
    if effort not in EFFORT_LADDER:
        return effort
    index = EFFORT_LADDER.index(effort)
    return EFFORT_LADDER[max(index - 1, 0)]


def by_role(models: ModelsConfig, role: str | None, profile: str | None) -> tuple[str, str, str]:
    if profile in READING_PROFILES and role is None:
        return models.mid, READING_EFFORT, f"reading profile {profile}"
    if role in STRONG_ROLES:
        return models.strong, models.strong_effort, f"role {role}"
    if role in SMALL_ROLES:
        return models.small, "", f"role {role}"
    if role in MID_ROLES:
        return models.mid, models.mid_effort, f"role {role}"
    return models.mid, models.mid_effort, "default"


def effort_for(model: str, models: ModelsConfig) -> str:
    known = {models.strong: models.strong_effort, models.mid: models.mid_effort}
    return known.get(model, "")


def choose(models: ModelsConfig, *, requested: str | None, brief_model: str | None,
           role: str | None, profile: str | None, spawnable: bool,
           points: float | None) -> Choice:
    if requested:
        model, effort, why = requested, effort_for(requested, models), "--model"
    elif brief_model:
        model, effort, why = brief_model, effort_for(brief_model, models), "brief model:"
    else:
        model, effort, why = by_role(models, role, profile)
    if spawnable and points is not None and points <= SMALL_TICKET_POINTS and effort:
        effort, why = lower(effort), f"{why}, effort lowered for a {points:g}-point ticket"
    return Choice(model, effort, role, why)
