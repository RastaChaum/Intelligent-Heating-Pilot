"""pytest-bdd step definitions for preheats longer than the maximum cycle duration.

Builds the thermostat history of a preheat that stays flat, then warms steadily until its
target, runs the real HeatingCycleService extraction on it with a maximum cycle duration,
and reads the extracted cycle.
"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from custom_components.intelligent_heating_pilot.domain.services.heating_cycle_service import (
    HeatingCycleService,
)
from custom_components.intelligent_heating_pilot.domain.services.learning_cycle_filter import (
    CycleLearningVerdict,
    learning_verdict,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)

scenarios("long_heating_cycle.feature")

DEVICE_ID = "entry_mezzanine"
BASE_TIME = datetime(2026, 11, 30, 4, 0)
# A cycle ends when the room is within this margin of the target
TARGET_MARGIN = 0.2
SENSOR_STEP = 0.1
FLOAT_TOLERANCE = 1e-9
MAX_READINGS = 200
EXTRACTION_HOURS = 12


@pytest.fixture
def long_cycle_context() -> dict[str, Any]:
    """Shared context: thermostat settings, the described preheat and the extracted cycles."""
    return {"slots": [], "cycles": []}


def _reading(timestamp: datetime, value: Any, **attributes: str) -> HistoricalMeasurement:
    return HistoricalMeasurement(timestamp, value, attributes, DEVICE_ID)


def _sensor(temperature: float) -> float:
    """Sensor reading: the room temperature down to the last 0.1 °C step."""
    return round(math.floor(temperature / SENSOR_STEP + FLOAT_TOLERANCE) * SENSOR_STEP, 1)


def _history(context: dict[str, Any]) -> HistoricalDataSet:
    """Thermostat history of the preheat, until the room reaches the target margin."""
    target, interval = context["target_temp"], context["reading_interval"]
    start, flat, rate = context["start_temp"], context["flat_minutes"], context["rate"]
    indoor, targets, states = [], [], []
    for index in range(MAX_READINGS):
        minutes = index * interval
        timestamp = BASE_TIME + timedelta(minutes=minutes)
        temp = _sensor(start + rate * max(minutes - flat, 0) / 60)
        indoor.append(_reading(timestamp, temp))
        targets.append(_reading(timestamp, target))
        states.append(_reading(timestamp, "heat", hvac_action="heating", hvac_mode="heat"))
        if temp >= target - TARGET_MARGIN - FLOAT_TOLERANCE:
            break
    return HistoricalDataSet(
        data={
            HistoricalDataKey.INDOOR_TEMP: indoor,
            HistoricalDataKey.TARGET_TEMP: targets,
            HistoricalDataKey.HEATING_STATE: states,
            HistoricalDataKey.SCHEDULED_SLOT: context["slots"],
        }
    )


def _single_cycle(context: dict[str, Any]) -> Any:
    cycles = context["cycles"]
    assert len(cycles) == 1, f"Expected one extracted cycle, got {len(cycles)}"
    return cycles[0]


# ---------------------------------------------------------------------------
# GIVEN
# ---------------------------------------------------------------------------


@given(
    parsers.parse(
        "a thermostat targeting {target:g} °C, read every {interval:d} minutes "
        "by a sensor reporting 0.1 °C steps"
    )
)
def thermostat(long_cycle_context: dict[str, Any], target: float, interval: int) -> None:
    """GIVEN: the thermostat setpoint and the sensor reporting rhythm."""
    long_cycle_context["target_temp"] = target
    long_cycle_context["reading_interval"] = interval


@given(parsers.parse("heating cycles last at most {minutes:d} minutes"))
def max_duration(long_cycle_context: dict[str, Any], minutes: int) -> None:
    """GIVEN: the maximum cycle duration option."""
    long_cycle_context["max_minutes"] = minutes


@given(
    parsers.parse(
        "a preheat from {start:g} °C that stays flat for {flat:d} minutes, "
        "then rises {rate:g} °C per hour to its target"
    )
)
def preheat(long_cycle_context: dict[str, Any], start: float, flat: int, rate: float) -> None:
    """GIVEN: a room that waits for its heater, then warms steadily until its target."""
    long_cycle_context.update(start_temp=start, flat_minutes=flat, rate=rate)


@given(parsers.parse("its comfort slot comes due {minutes:d} minutes after the preheat started"))
def comfort_slot(long_cycle_context: dict[str, Any], minutes: int) -> None:
    """GIVEN: the slot the preheat heats for comes due while the room is still warming."""
    due = BASE_TIME + timedelta(minutes=minutes)
    long_cycle_context["slots"].append(_reading(due, long_cycle_context["target_temp"]))


# ---------------------------------------------------------------------------
# WHEN
# ---------------------------------------------------------------------------


@when("IHP extracts the heating cycles")
def extract_cycles(long_cycle_context: dict[str, Any]) -> None:
    """WHEN: the real extraction runs on the history of the preheat."""
    service = HeatingCycleService(
        temp_delta_threshold=TARGET_MARGIN,
        max_cycle_duration_minutes=long_cycle_context["max_minutes"],
    )
    long_cycle_context["cycles"] = asyncio.run(
        service.extract_heating_cycles(
            DEVICE_ID,
            _history(long_cycle_context),
            BASE_TIME,
            BASE_TIME + timedelta(hours=EXTRACTION_HOURS),
        )
    )


# ---------------------------------------------------------------------------
# THEN
# ---------------------------------------------------------------------------


@then(
    parsers.parse(
        "a single cycle is extracted, lasting {minutes:d} minutes and ending at {temp:g} °C"
    )
)
def single_cycle(long_cycle_context: dict[str, Any], minutes: int, temp: float) -> None:
    """THEN: the preheat is kept as one cycle, cut at the maximum duration if longer."""
    cycle = _single_cycle(long_cycle_context)
    assert cycle.start_time == BASE_TIME
    assert cycle.end_time == BASE_TIME + timedelta(minutes=minutes)
    assert cycle.end_temp == pytest.approx(temp)


@then(parsers.parse("the cycle has a dead time of {minutes:g} minutes"))
def cycle_dead_time(long_cycle_context: dict[str, Any], minutes: float) -> None:
    """THEN: the dead time is measured within the cycle."""
    assert _single_cycle(long_cycle_context).dead_time_cycle_minutes == pytest.approx(minutes)


@then(parsers.parse("the cycle has a heating slope of {slope:g} °C/h"))
def cycle_slope(long_cycle_context: dict[str, Any], slope: float) -> None:
    """THEN: the slope describes the rise of the room within the cycle."""
    assert _single_cycle(long_cycle_context).avg_heating_slope == pytest.approx(slope)


@then("the cycle is learned from")
def cycle_learned(long_cycle_context: dict[str, Any]) -> None:
    """THEN: the cut cycle is a learnable cycle."""
    verdict = learning_verdict(_single_cycle(long_cycle_context))
    assert verdict is CycleLearningVerdict.USED


@then(
    parsers.parse(
        "the cycle is filed under the slot due {minutes:d} minutes after the preheat started"
    )
)
def cycle_slot(long_cycle_context: dict[str, Any], minutes: int) -> None:
    """THEN: the slot that came due after the cut is still the one the cycle heated for."""
    expected = BASE_TIME + timedelta(minutes=minutes)
    assert _single_cycle(long_cycle_context).scheduled_slot_time == expected
