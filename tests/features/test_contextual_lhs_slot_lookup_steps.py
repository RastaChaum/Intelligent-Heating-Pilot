"""pytest-bdd step definitions for contextual LHS slot lookup scenarios.

Exercises the real write path (update_contextual_lhs_from_cycles) and read path
(get_contextual_lhs) together, so both sides must agree on the hour key (#183),
including for cycles that reach the target around the slot (#214) and for slots
a scheduler states in UTC while the home is not on UTC (#365).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util
from pytest_bdd import given, parsers, scenarios, then, when

from custom_components.intelligent_heating_pilot.application.lhs_lifecycle_manager import (
    LhsLifecycleManager,
)
from custom_components.intelligent_heating_pilot.domain.services.contextual_hour import (
    contextual_hour,
)
from custom_components.intelligent_heating_pilot.domain.services.contextual_lhs_calculator_service import (
    ContextualLHSCalculatorService,
)
from custom_components.intelligent_heating_pilot.domain.services.global_lhs_calculator_service import (
    GlobalLHSCalculatorService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating import HeatingCycle
from custom_components.intelligent_heating_pilot.domain.value_objects.lhs_cache_entry import (
    LHSCacheEntry,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.chauffage_reader import (
    HAChauffageReader,
)

scenarios("contextual_lhs_slot_lookup.feature")
scenarios("contextual_lhs_nearest_hour.feature")
scenarios("contextual_lhs_home_clock.feature")

CYCLE_DAY = datetime(2025, 2, 9, tzinfo=UTC)
SLOT_DAY = datetime(2025, 2, 10, tzinfo=UTC)
CYCLE_START_TEMP = 17.0
PREHEAT_SLOPES = (3.0, 4.0)
# A preheat that reached its target on the home's clock, before the slots of #365
HOME_CYCLE_DAY = (2026, 12, 15)
HOME_PREHEAT_HOURS = 1.5


class InMemoryLhsStorage:
    """Minimal ILhsStorage stand-in that keeps cached LHS values in a dict."""

    def __init__(self) -> None:
        """Start with no cached values."""
        self.global_lhs: LHSCacheEntry | None = None
        self.contextual: dict[int, LHSCacheEntry] = {}

    async def get_cached_global_lhs(self) -> LHSCacheEntry | None:
        """Return the cached global LHS."""
        return self.global_lhs

    async def set_cached_global_lhs(self, value: float, updated_at: datetime) -> None:
        """Cache the global LHS."""
        self.global_lhs = LHSCacheEntry(value=value, updated_at=updated_at)

    async def get_cached_contextual_lhs(self, hour: int) -> LHSCacheEntry | None:
        """Return the cached contextual LHS for an hour."""
        return self.contextual.get(hour)

    async def set_cached_contextual_lhs(
        self, hour: int, value: float, updated_at: datetime
    ) -> None:
        """Cache a contextual LHS for an hour."""
        self.contextual[hour] = LHSCacheEntry(value=value, updated_at=updated_at, hour=hour)

    async def delete_cached_contextual_lhs(self, hour: int) -> None:
        """Forget the contextual LHS of an hour."""
        self.contextual.pop(hour, None)


def _build_manager(
    storage: InMemoryLhsStorage, local_tz: ZoneInfo | None = None
) -> LhsLifecycleManager:
    return LhsLifecycleManager(
        model_storage=storage,  # type: ignore[arg-type]
        global_lhs_calculator=GlobalLHSCalculatorService(),
        contextual_lhs_calculator=ContextualLHSCalculatorService(local_tz),
    )


def _at(day: datetime, hhmm: str) -> datetime:
    hour, minute = (int(part) for part in hhmm.split(":"))
    return day.replace(hour=hour, minute=minute)


@pytest.fixture
def slot_context() -> dict:
    """Shared state between steps."""
    return {"cycles": []}


@given("a heating slope learner with persistent storage")
def learner_with_storage(slot_context: dict) -> None:
    """GIVEN: A real lifecycle manager backed by in-memory persistent storage."""
    slot_context["storage"] = InMemoryLhsStorage()
    slot_context["manager"] = _build_manager(slot_context["storage"])


@given(parsers.parse('the home is in the "{tz_name}" time zone'))
def home_time_zone(slot_context: dict, request: pytest.FixtureRequest, tz_name: str) -> None:
    """GIVEN: Home Assistant's time zone, restored after the scenario."""
    previous = dt_util.DEFAULT_TIME_ZONE
    request.addfinalizer(lambda: dt_util.set_default_time_zone(previous))
    slot_context["tz"] = ZoneInfo(tz_name)
    dt_util.set_default_time_zone(slot_context["tz"])


@given("a heating slope learner on the home's clock")
def learner_on_home_clock(slot_context: dict) -> None:
    """GIVEN: The learner files cycles under the home's hours, as the integration builds it."""
    slot_context["storage"] = InMemoryLhsStorage()
    slot_context["manager"] = _build_manager(slot_context["storage"], slot_context["tz"])


@given(
    parsers.parse(
        "a preheat that reached its target at {end} home time, heating at {slope:f} degrees per hour"
    )
)
def home_time_preheat(slot_context: dict, end: str, slope: float) -> None:
    """GIVEN: A preheat recorded in UTC, as cycles are, that ended at a home-clock time."""
    hour, minute = (int(part) for part in end.split(":"))
    end_time = datetime(*HOME_CYCLE_DAY, hour, minute, tzinfo=slot_context["tz"]).astimezone(UTC)
    start_time = end_time - timedelta(hours=HOME_PREHEAT_HOURS)
    end_temp = CYCLE_START_TEMP + slope * HOME_PREHEAT_HOURS
    slot_context["cycles"].append(
        HeatingCycle(
            device_id="climate.test_vtherm",
            start_time=start_time,
            end_time=end_time,
            target_temp=end_temp,
            end_temp=end_temp,
            start_temp=CYCLE_START_TEMP,
        )
    )


@given(parsers.parse('the ha-chauffage next change is "{next_change}"'))
def chauffage_next_change(slot_context: dict, next_change: str) -> None:
    """GIVEN: The "Next change" sensor states the slot as Home Assistant does: in UTC."""
    state = Mock(state=next_change, attributes={"hvac_mode": "heat", "preset_mode": "comfort"})
    slot_context["slot_time"], _ = HAChauffageReader().read(state)


@given(
    parsers.re(
        r"a (?:preheat|daytime|slow) cycle from (?P<start>\d\d:\d\d) to (?P<end>\d\d:\d\d) "
        r"that heated at (?P<slope>[\d.]+) degrees per hour"
    )
)
def heating_cycle(slot_context: dict, start: str, end: str, slope: str) -> None:
    """GIVEN: A recorded heating cycle with a known slope."""
    start_time = _at(CYCLE_DAY, start)
    end_time = _at(CYCLE_DAY, end)
    hours = (end_time - start_time).total_seconds() / 3600
    end_temp = CYCLE_START_TEMP + float(slope) * hours
    slot_context["cycles"].append(
        HeatingCycle(
            device_id="climate.test_vtherm",
            start_time=start_time,
            end_time=end_time,
            target_temp=end_temp,
            end_temp=end_temp,
            start_temp=CYCLE_START_TEMP,
        )
    )


@given(parsers.parse("the global heating slope is {slope:f} degrees per hour"))
def global_slope(slot_context: dict, slope: float) -> None:
    """GIVEN: The room has learned a global heating slope."""
    asyncio.run(slot_context["storage"].set_cached_global_lhs(slope, CYCLE_DAY))


@given(parsers.parse("a slope of {slope:f} degrees per hour is stored for {slot}"))
def stored_slope(slot_context: dict, slope: float, slot: str) -> None:
    """GIVEN: Storage holds a contextual slope, possibly written by an earlier version."""
    hour = _at(SLOT_DAY, slot).hour
    asyncio.run(slot_context["storage"].set_cached_contextual_lhs(hour, slope, CYCLE_DAY))


@given(parsers.parse("a slope of {slope:f} degrees per hour was learned earlier for {slot}"))
def earlier_learned_slope(slot_context: dict, slope: float, slot: str) -> None:
    """GIVEN: Storage holds a realistic slope learned from cycles no longer retained."""
    hour = _at(SLOT_DAY, slot).hour
    asyncio.run(slot_context["storage"].set_cached_contextual_lhs(hour, slope, CYCLE_DAY))


@given("the global slope is learned from these cycles")
def learn_global_slope(slot_context: dict) -> None:
    """GIVEN: The write path persists the global slope from the cycles."""
    asyncio.run(slot_context["manager"].update_global_lhs_from_cycles(slot_context["cycles"]))


@given("contextual slopes are learned from these cycles")
def learn_contextual_slopes(slot_context: dict) -> None:
    """GIVEN: The write path persists contextual slopes from the cycles."""
    asyncio.run(slot_context["manager"].update_contextual_lhs_from_cycles(slot_context["cycles"]))


@given("Home Assistant restarts")
def home_assistant_restarts(slot_context: dict) -> None:
    """GIVEN: A fresh manager with empty memory starts up on the same storage."""
    slot_context["manager"] = _build_manager(slot_context["storage"])
    asyncio.run(slot_context["manager"].startup())


@when(parsers.parse("the heating slope for a slot at {slot} is requested"))
def request_slot_slope(slot_context: dict, slot: str) -> None:
    """WHEN: The read path is asked for the slope of a scheduled slot."""
    slot_context["result"] = asyncio.run(
        slot_context["manager"].get_contextual_lhs(
            target_time=_at(SLOT_DAY, slot),
            cycles=slot_context["cycles"],
        )
    )


@when("the heating slope for the next change is requested")
def request_next_change_slope(slot_context: dict) -> None:
    """WHEN: The anticipation asks for the slope of the slot the scheduler gave."""
    slot_context["result"] = asyncio.run(
        slot_context["manager"].get_contextual_lhs(
            target_time=slot_context["slot_time"],
            cycles=slot_context["cycles"],
        )
    )


@then(parsers.parse("the next change is looked up under {slot}"))
def next_change_hour(slot_context: dict, slot: str) -> None:
    """THEN: The slot's contextual hour is its hour on the home's clock."""
    assert contextual_hour(slot_context["slot_time"]) == int(slot.split(":")[0])


@then(parsers.parse("the heating slope returned is {expected:f} degrees per hour"))
def slope_returned(slot_context: dict, expected: float) -> None:
    """THEN: The slot uses the slope learned for it."""
    assert slot_context["result"] == pytest.approx(expected, abs=0.01)


@then(parsers.parse("no slope is stored for {slot} any more"))
def no_slope_stored(slot_context: dict, slot: str) -> None:
    """THEN: Storage no longer holds a contextual slope for the slot hour."""
    assert _at(SLOT_DAY, slot).hour not in slot_context["storage"].contextual


@then("the heating slope returned is not learned from the preheat cycles")
def slope_not_from_preheat(slot_context: dict) -> None:
    """THEN: The preheat slopes are not filed under the hour the cycles started."""
    result = slot_context["result"]
    learned = (*PREHEAT_SLOPES, sum(PREHEAT_SLOPES) / len(PREHEAT_SLOPES))
    assert all(result != pytest.approx(value, abs=0.01) for value in learned)
