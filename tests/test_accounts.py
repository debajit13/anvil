from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from anvil.core import clock
from anvil.core.config import AccountsConfig
from anvil.fleet import accounts
from anvil.fleet.accounts import Profile, Reading, Standing

NOW = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)
CONFIG = AccountsConfig(profiles=["default", "work"])


def at(hours: float) -> str:
    return clock.stamp(NOW + timedelta(hours=hours))


def profile(name: str, **flags: bool) -> Profile:
    return Profile(name, None, flags.get("coordinators_only", False), flags.get("reserve", False))


def reading(name: str, weekly: float | None, five: float | None = 10.0, *, state: str = "ok",
            hours_ago: float = 0.0, resets_in: float = 48.0) -> Reading:
    return Reading(profile=name, at=at(-hours_ago), state=state,  # type: ignore[arg-type]
                   source="seat", five_hour_pct=five, five_hour_resets=at(3),
                   seven_day_pct=weekly, seven_day_resets=at(resets_in))


def standing(name: str, weekly: float | None = 20.0, *, live: int = 0, starts: int = 0,
             state: str = "ok", five: float | None = 10.0, read: bool = True,
             **flags: bool) -> Standing:
    found = reading(name, weekly, five, state=state) if read else None
    return Standing(profile(name, **flags), found, live, starts)


def test_five_spawns_all_avoid_the_profile_at_92_percent() -> None:
    live = {"default": 0, "work": 0}
    chosen: list[str] = []
    for _ in range(5):
        pool = [standing("default", 92.0, live=live["default"]),
                standing("work", 40.0, live=live["work"])]
        picked = accounts.pick(pool, "worker", CONFIG)
        assert picked.profile is not None
        chosen.append(picked.profile.name)
        live[picked.profile.name] += 1
    assert chosen == ["work"] * 5


@pytest.mark.parametrize(("pool", "expected"), [
    ([standing("default", 20, live=2), standing("work", 30, live=0)], "work"),
    ([standing("default", 20, live=1, starts=3), standing("work", 20, live=1)], "work"),
    ([standing("default", 96), standing("work", 50)], "work"),
    ([standing("default", 20, five=61), standing("work", 50)], "work"),
    ([standing("default", 10, state="logged_out"), standing("work", 50)], "work"),
    ([standing("default", 10, state="unreadable"), standing("work", 50)], "work"),
    ([standing("default", 10, coordinators_only=True), standing("work", 80)], "work"),
    ([standing("default", 10, reserve=True), standing("work", 80)], "work"),
    ([standing("default", read=False), standing("work", 80)], "work"),
    ([standing("default", read=False), standing("work", 93)], "default"),
])
def test_pick_order(pool: list[Standing], expected: str) -> None:
    picked = accounts.pick(pool, "worker", CONFIG)
    assert picked.profile is not None
    assert picked.profile.name == expected


def test_coordinators_may_use_the_reserve() -> None:
    pool = [standing("default", 97), standing("work", 10, reserve=True)]
    assert accounts.pick(pool, "worker", CONFIG).profile is None
    picked = accounts.pick(pool, "coordinator", CONFIG)
    assert picked.profile is not None
    assert picked.profile.name == "work"


def test_nothing_usable_says_why() -> None:
    pool = [standing("default", 97), standing("work", 10, state="logged_out")]
    picked = accounts.pick(pool, "worker", CONFIG)
    assert picked.profile is None
    assert "default: 97% of the week used" in picked.why
    assert "work: logged out" in picked.why


def trail(name: str, points: list[tuple[float, float]]) -> list[Reading]:
    return [reading(name, weekly, hours_ago=ago) for ago, weekly in points]


def pace_for(pool: list[Standing], past: list[Reading], live: int = 4) -> accounts.Pool:
    return accounts.pace_of(pool, past, live, CONFIG, NOW)


ONE = [standing("default", 47.0)]


@pytest.mark.parametrize(("rise", "verdict"), [
    (1.0, "ok"),
    (1.1, "ok"),
    (1.2, "lean"),
    (1.5, "lean"),
    (1.6, "stop"),
])
def test_pace_boundaries(rise: float, verdict: str) -> None:
    pool = pace_for(ONE, trail("default", [(2.0, 47.0 - rise * 2), (0.0, 47.0)]))
    assert pool.pace == pytest.approx(1.0)
    assert pool.verdict == verdict


def test_lean_caps_live_workers_by_pace_over_burn() -> None:
    pool = pace_for(ONE, trail("default", [(2.0, 44.6), (0.0, 47.0)]), live=4)
    assert pool.verdict == "lean"
    assert pool.cap == 3
    eased = pace_for(ONE, trail("default", [(2.0, 44.2), (0.0, 47.0)]), live=6)
    assert eased.verdict == "lean"
    assert eased.cap == 4


def test_a_reset_mid_window_counts_only_the_rise() -> None:
    past = trail("default", [(2.0, 80.0), (1.5, 82.0), (1.0, 3.0), (0.0, 4.0)])
    pool = pace_for([standing("default", 4.0)], past)
    assert pool.burn == pytest.approx(1.5)


def test_a_logged_out_profile_adds_no_pace() -> None:
    pool = [standing("default", 47.0), standing("work", 10.0, state="logged_out")]
    assert pace_for(pool, []).pace == pytest.approx(1.0)


def test_all_profiles_at_the_line_is_stop() -> None:
    assert pace_for([standing("default", 95.0)], []).verdict == "stop"


def test_no_readings_is_unknown() -> None:
    assert pace_for([standing("default", read=False)], []).verdict == "unknown"


def test_burn_needs_a_quarter_hour_of_readings() -> None:
    pool = pace_for(ONE, trail("default", [(0.1, 40.0), (0.0, 47.0)]))
    assert (pool.verdict, pool.burn) == ("ok", None)


def test_profiles_map_names_to_config_dirs() -> None:
    config = AccountsConfig(profiles=["default", "work", "spare"], dirs={"spare": "/x/claude"},
                            coordinators_only=["work"])
    found = {p.name: p for p in accounts.profiles(config)}
    assert found["default"].config_dir is None
    assert (found["work"].config_dir or "").endswith("/.claude-work")
    assert found["work"].coordinators_only
    assert found["spare"].config_dir == "/x/claude"
