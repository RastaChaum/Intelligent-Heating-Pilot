"""pytest-bdd step definitions for the exclusion of heating cycles from learning (#329).

Runs the real lifecycle managers, calculators and use cases over in-memory storage
(``tests/cycle_exclusion_stack.py``).
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from custom_components.intelligent_heating_pilot.domain.services.cycle_exclusion_policy import (
    exclusion_key,
)
from custom_components.intelligent_heating_pilot.domain.services.cycle_record_format import (
    INFORMATION_RECORDED_SINCE_0_7_1,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import (
    CycleExclusion,
    HeatingCycle,
)
from tests.cycle_exclusion_stack import DEVICE_ID, LearningStack, build_learning_stack

scenarios("cycle_exclusion.feature")

FIRST_DAY = datetime(2026, 11, 20, tzinfo=UTC)
CYCLE_HOURS = {"morning": 5, "evening": 17}
CYCLE_DURATION = timedelta(hours=2)
START_TEMP = 17.0


def _start(day: int, moment: str = "morning") -> datetime:
    return FIRST_DAY + timedelta(days=day - 1, hours=CYCLE_HOURS[moment])


@pytest.fixture
def ctx() -> Any:
    loop = asyncio.new_event_loop()
    yield {"cycles": [], "loop": loop}
    loop.close()


def _run_in(ctx: dict[str, Any], coro: Any) -> Any:
    return ctx["loop"].run_until_complete(coro)


def _stack(ctx: dict[str, Any]) -> LearningStack:
    if "stack" not in ctx:
        ctx["stack"] = build_learning_stack(ctx["cycles"])
    return ctx["stack"]


def _cycle_insight(ctx: dict[str, Any], day: int, moment: str = "morning") -> Any:
    insight = _run_in(ctx, _stack(ctx).insights.get_cycles())
    key = exclusion_key(_start(day, moment))
    return next(i for i in insight.cycles if exclusion_key(i.cycle.start_time) == key)


@given(parsers.parse("a room whose cycles are stored for {days:d} days"))
def room(ctx: dict[str, Any], days: int) -> None:
    ctx["retention_days"] = days


@given(
    parsers.re(
        r"an? (?P<moment>morning|evening) cycle on day (?P<day>\d+)(?P<legacy> stored before 0\.7\.1)? "
        r"that heated at (?P<slope>[\d.]+) °C per hour"
    )
)
def cycle(ctx: dict[str, Any], moment: str, day: str, legacy: str | None, slope: str) -> None:
    start = _start(int(day), moment)
    learning_status = None if legacy else False
    ctx["cycles"].append(
        HeatingCycle(
            device_id="entry_bedroom",
            start_time=start,
            end_time=start + CYCLE_DURATION,
            target_temp=START_TEMP + 2 * float(slope) + 0.2,
            start_temp=START_TEMP,
            end_temp=START_TEMP + 2 * float(slope),
            disturbed=learning_status,
            heating_phase_observed=None if legacy else True,
        )
    )


@given("IHP learned from the stored cycles")
def learned(ctx: dict[str, Any]) -> None:
    _run_in(ctx, _stack(ctx).relearn())


@given(parsers.parse("the user excluded the cycle of day {day:d}"))
@when(parsers.parse("the user excludes the cycle of day {day:d}"))
def exclude(ctx: dict[str, Any], day: int) -> None:
    _run_in(ctx, _stack(ctx).exclusions.set_excluded([_start(day)], True))


@when(parsers.parse("the user excludes the evening cycle of day {day:d}"))
def exclude_evening(ctx: dict[str, Any], day: int) -> None:
    _run_in(ctx, _stack(ctx).exclusions.set_excluded([_start(day, "evening")], True))


@when(parsers.parse("the user learns from the cycle of day {day:d} again"))
def include(ctx: dict[str, Any], day: int) -> None:
    _run_in(ctx, _stack(ctx).exclusions.set_excluded([_start(day)], False))


@given("the user excluded the cycles stored in an older format")
@when("the user excludes the cycles stored in an older format")
def exclude_outdated(ctx: dict[str, Any]) -> None:
    ctx["excluded"] = _run_in(ctx, _stack(ctx).exclusions.exclude_outdated())


@when("the cycles are extracted again from the history")
def re_extract(ctx: dict[str, Any]) -> None:
    stack = _stack(ctx)
    # A re-extraction rewrites the stored cycles: new objects, naive recorder times
    stack.cycle_storage.cycles = [
        replace(
            c,
            start_time=c.start_time.replace(tzinfo=None),
            end_time=c.end_time.replace(tzinfo=None),
        )
        for c in stack.cycle_storage.cycles
    ]
    _run_in(ctx, stack.relearn())


@when(parsers.parse("the cycle of day {day:d} is stored again in the current format"))
def store_in_current_format(ctx: dict[str, Any], day: int) -> None:
    stack = _stack(ctx)
    stack.cycle_storage.cycles = [
        replace(c, disturbed=False, heating_phase_observed=True)
        if c.start_time == _start(day)
        else c
        for c in stack.cycle_storage.cycles
    ]
    _run_in(ctx, stack.relearn())


@when("the user reads the cycles")
def read_cycles(ctx: dict[str, Any]) -> None:
    ctx["insight"] = _run_in(ctx, _stack(ctx).insights.get_cycles())


@then(parsers.parse("the global slope is {slope:f} °C per hour"))
def global_slope(ctx: dict[str, Any], slope: float) -> None:
    assert _run_in(ctx, _stack(ctx).lhs_manager.get_global_lhs()) == pytest.approx(slope)


@then(parsers.parse('the cycle of day {day:d} is reported as "{verdict}"'))
def reported_as(ctx: dict[str, Any], day: int, verdict: str) -> None:
    assert _cycle_insight(ctx, day).verdict.value == verdict


@then("the sensors are refreshed")
def sensors_refreshed(ctx: dict[str, Any]) -> None:
    _stack(ctx).on_learning_changed.assert_awaited()


@then("the evening hour is rejected and has no learned slope")
def evening_rejected(ctx: dict[str, Any]) -> None:
    stack = _stack(ctx)
    hour = _cycle_insight(ctx, 1, "evening").contextual_hour
    slopes = _run_in(ctx, stack.insights.get_slopes())
    assert slopes.hours[hour].rejected is True
    assert slopes.hours[hour].learned_lhs is None
    assert hour not in stack.lhs_storage.contextual


@then(parsers.parse("only the cycle of day {day:d} is flagged as stored in an older format"))
def only_flagged(ctx: dict[str, Any], day: int) -> None:
    flagged = [i.cycle.start_time for i in ctx["insight"].cycles if i.outdated_format]
    assert flagged == [_start(day)]


@then(
    parsers.parse(
        "the cycle of day {day:d} misses the disturbance, the heating phase, the dead time end "
        "temperature, the late preheat slot and the plateau"
    )
)
def misses_everything(ctx: dict[str, Any], day: int) -> None:
    assert _cycle_insight(ctx, day).missing_information == INFORMATION_RECORDED_SINCE_0_7_1


@then(parsers.parse("{count:d} cycles are excluded"))
def cycles_excluded(ctx: dict[str, Any], count: int) -> None:
    assert ctx["excluded"] == count


@given(
    parsers.parse(
        "a morning cycle on day {day:d} that heated at {slope:f} °C per hour after a "
        "{minutes:d} minute dead time"
    )
)
def cycle_with_dead_time(ctx: dict[str, Any], day: int, slope: float, minutes: int) -> None:
    start = _start(day)
    ctx["cycles"].append(
        HeatingCycle(
            device_id="entry_bedroom",
            start_time=start,
            end_time=start + CYCLE_DURATION,
            target_temp=START_TEMP + 2 * slope + 0.2,
            start_temp=START_TEMP,
            end_temp=START_TEMP + 2 * slope,
            dead_time_cycle_minutes=float(minutes),
            disturbed=False,
            heating_phase_observed=True,
        )
    )


@then("no dead time is learned, so the configured dead time applies")
def no_learned_dead_time(ctx: dict[str, Any]) -> None:
    assert _stack(ctx).lhs_storage.dead_time is None


@given(parsers.parse("the user excluded a cycle {old:d} days ago and a cycle {recent:d} days ago"))
def old_and_recent_exclusions(ctx: dict[str, Any], old: int, recent: int) -> None:
    now = datetime.now(UTC)
    ctx["exclusion_times"] = {old: now - timedelta(days=old), recent: now - timedelta(days=recent)}
    _run_in(
        ctx,
        _stack(ctx).exclusion_storage.add_exclusions(
            DEVICE_ID, [CycleExclusion(t) for t in ctx["exclusion_times"].values()]
        ),
    )


@when("IHP refreshes its cycles")
def refresh(ctx: dict[str, Any]) -> None:
    stack = _stack(ctx)
    _run_in(ctx, stack.heating_cycle_manager._prune_and_relearn(stack.cycle_storage))  # type: ignore[arg-type]


@then(parsers.parse("only the exclusion of the cycle {days:d} days ago is kept"))
def only_recent_kept(ctx: dict[str, Any], days: int) -> None:
    remaining = _run_in(ctx, _stack(ctx).exclusion_storage.get_exclusions(DEVICE_ID))
    assert [e.start_time for e in remaining] == [ctx["exclusion_times"][days]]
