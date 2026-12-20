"""pytest-bdd step definitions for the regulation cycles (#345).

Runs the real lifecycle managers, calculators and use cases over in-memory storage
(``tests/cycle_exclusion_stack.py``), and the JSON translation of the WebSocket API.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from custom_components.intelligent_heating_pilot.domain.services.cycle_exclusion_policy import (
    exclusion_key,
)
from custom_components.intelligent_heating_pilot.domain.services.learning_cycle_filter import (
    is_learnable_cycle,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import HeatingCycle
from custom_components.intelligent_heating_pilot.infrastructure.websocket_api import (
    serialize_cycles,
)
from tests.cycle_exclusion_stack import DEVICE_ID, LearningStack, build_learning_stack

scenarios("regulation_cycles.feature")

FIRST_DAY = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)
CYCLE_DURATION = timedelta(hours=1)
DEAD_TIME_MINUTES = 20.0


def _start(day: int) -> datetime:
    return FIRST_DAY + timedelta(days=day - 1)


@pytest.fixture
def ctx() -> Iterator[dict[str, Any]]:
    loop = asyncio.new_event_loop()
    yield {"cycles": [], "loop": loop}
    loop.close()


def _run_in(ctx: dict[str, Any], coro: Any) -> Any:
    return ctx["loop"].run_until_complete(coro)


def _stack(ctx: dict[str, Any]) -> LearningStack:
    if "stack" not in ctx:
        ctx["stack"] = build_learning_stack(ctx["cycles"])
    return ctx["stack"]


def _cycle_insight(ctx: dict[str, Any], day: int) -> Any:
    key = exclusion_key(_start(day))
    return next(i for i in ctx["insight"].cycles if exclusion_key(i.cycle.start_time) == key)


@given(parsers.parse("a room heated to {target:f} °C"))
def room(ctx: dict[str, Any], target: float) -> None:
    ctx["target"] = target


@given(
    parsers.re(
        r"a cycle on day (?P<day>\d+) from (?P<start>[\d.]+) °C to (?P<end>[\d.]+) °C "
        r"(?P<kind>in which the room never gained 0\.2 °C|whose room warmed after its dead time)"
    )
)
def cycle(ctx: dict[str, Any], day: str, start: str, end: str, kind: str) -> None:
    warmed = kind.startswith("whose")
    start_time = _start(int(day))
    ctx["cycles"].append(
        HeatingCycle(
            device_id=DEVICE_ID,
            start_time=start_time,
            end_time=start_time + CYCLE_DURATION,
            target_temp=ctx["target"],
            start_temp=float(start),
            end_temp=float(end),
            dead_time_cycle_minutes=DEAD_TIME_MINUTES if warmed else None,
            dead_time_end_temp=float(start) + 0.2 if warmed else None,
            disturbed=False,
            heating_phase_observed=warmed,
        )
    )


@when("the user reads the cycles")
def read_cycles(ctx: dict[str, Any]) -> None:
    ctx["insight"] = _run_in(ctx, _stack(ctx).insights.get_cycles())


@when("IHP learns from the stored cycles")
def learn(ctx: dict[str, Any]) -> None:
    _run_in(ctx, _stack(ctx).relearn())


@when("a dashboard reads the cycle list")
def read_cycle_list(ctx: dict[str, Any]) -> None:
    ctx["json"] = serialize_cycles(_run_in(ctx, _stack(ctx).insights.get_cycles()))


@then(parsers.parse('the cycle of day {day:d} is reported as "{verdict}"'))
def reported_as(ctx: dict[str, Any], day: int, verdict: str) -> None:
    assert _cycle_insight(ctx, day).verdict.value == verdict


@then(parsers.parse("the cycle of day {day:d} is not learned from"))
def not_learned(ctx: dict[str, Any], day: int) -> None:
    assert is_learnable_cycle(_cycle_insight(ctx, day).cycle) is False


@then(parsers.parse("the global slope is the one of the cycle of day {day:d}"))
def global_slope_of(ctx: dict[str, Any], day: int) -> None:
    cycle = next(c for c in ctx["cycles"] if c.start_time == _start(day))
    learned = _run_in(ctx, _stack(ctx).lhs_manager.get_global_lhs())
    assert learned == pytest.approx(cycle.avg_heating_slope)


@then(
    parsers.parse(
        "the summary counts {total:d} cycles, {used:d} used and {regulation:d} regulation cycles"
    )
)
def summary_counts(ctx: dict[str, Any], total: int, used: int, regulation: int) -> None:
    summary = ctx["json"]["summary"]
    assert (summary["total"], summary["used"], summary["regulation"]) == (total, used, regulation)
