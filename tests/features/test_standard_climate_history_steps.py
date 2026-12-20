"""pytest-bdd step definitions for the history of a standard (non-VTherm) thermostat (#367).

Builds the Recorder states of a thermostat that keeps its HVAC mode in its state, as every
standard Home Assistant climate does, reads them through the real HAClimateDataReader and
runs the real HeatingCycleService extraction on the result.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, Mock, patch

import pytest
from homeassistant.core import State
from pytest_bdd import given, parsers, scenarios, then, when

from custom_components.intelligent_heating_pilot.domain.services.heating_cycle_service import (
    HeatingCycleService,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.climate_data_reader import (
    HAClimateDataReader,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.generic_climate_attribute_mapper import (
    GenericClimateAttributeMapper,
)
from custom_components.intelligent_heating_pilot.infrastructure.recorder_queue import (
    RecorderAccessQueue,
)

scenarios("standard_climate_history.feature")

ENTITY_ID = "climate.floor_heating"
DEVICE_ID = "entry_floor_heating"
BASE_TIME = datetime(2026, 12, 18, 5, 0)
READING_INTERVAL_MINUTES = 10
TEMPERATURE_STEP = 0.1
READINGS = 11
HISTORY_HOURS = 4
TARGET_MARGIN = 0.2


@pytest.fixture
def climate_history() -> dict[str, Any]:
    """Shared context: the recorded thermostat states and the extracted cycles."""
    return {"states": [], "cycles": []}


def _state(minutes: int, mode: str, action: str, temp: float, target: float) -> State:
    """A Recorder state of a standard climate: the mode is the state, not an attribute."""
    attributes = {"current_temperature": temp, "temperature": target, "hvac_action": action}
    when = BASE_TIME + timedelta(minutes=minutes)
    return State(ENTITY_ID, mode, attributes, last_changed=when, last_updated=when)


def _reader() -> HAClimateDataReader:
    """The real reader, with the generic mapper a non-VTherm climate gets."""
    hass = Mock()
    reader = HAClimateDataReader(hass, RecorderAccessQueue(), ENTITY_ID)
    registry = MagicMock()
    registry.get_mapper_for_entity.return_value = GenericClimateAttributeMapper(hass)
    reader._mapper_registry = registry
    return reader


async def _read_and_extract(states: list[State]) -> list[Any]:
    recorder = Mock()
    recorder.async_add_executor_job = AsyncMock(return_value={ENTITY_ID: states})
    end = BASE_TIME + timedelta(hours=HISTORY_HOURS)
    with patch("homeassistant.components.recorder.get_instance", return_value=recorder):
        history = await _reader().fetch_all_historical_data(ENTITY_ID, BASE_TIME, end)
    service = HeatingCycleService(temp_delta_threshold=TARGET_MARGIN)
    return await service.extract_heating_cycles(DEVICE_ID, history, BASE_TIME, end)


# ---------------------------------------------------------------------------
# GIVEN
# ---------------------------------------------------------------------------


@given(
    "a standard thermostat that records its heating mode as its state, "
    "without an hvac_mode attribute"
)
def standard_thermostat() -> None:
    """GIVEN: a climate such as Generic Thermostat or xiaomi_miot (built by _state)."""


@given(
    parsers.parse(
        "its history holds a preheat from {start:g} °C to its {target:g} °C target, "
        "heating all along"
    )
)
def preheat(climate_history: dict[str, Any], start: float, target: float) -> None:
    """GIVEN: the room warms one step per reading while the thermostat heats."""
    for index in range(READINGS):
        temp = round(min(start + index * TEMPERATURE_STEP, target), 1)
        minutes = index * READING_INTERVAL_MINUTES
        climate_history["states"].append(_state(minutes, "heat", "heating", temp, target))


@given(
    parsers.parse(
        "its history holds a room at {temp:g} °C below its {target:g} °C target, "
        "with the thermostat off"
    )
)
def thermostat_off(climate_history: dict[str, Any], temp: float, target: float) -> None:
    """GIVEN: the room stays cold because the thermostat is switched off."""
    for index in range(READINGS):
        minutes = index * READING_INTERVAL_MINUTES
        climate_history["states"].append(_state(minutes, "off", "off", temp, target))


# ---------------------------------------------------------------------------
# WHEN
# ---------------------------------------------------------------------------


@when("IHP reads its history and extracts the heating cycles")
def extract(climate_history: dict[str, Any]) -> None:
    """WHEN: the real reader and extraction run on the recorded states."""
    climate_history["cycles"] = asyncio.run(_read_and_extract(climate_history["states"]))


# ---------------------------------------------------------------------------
# THEN
# ---------------------------------------------------------------------------


@then(parsers.parse("a single heating cycle is extracted, from {start:g} °C"))
def single_cycle(climate_history: dict[str, Any], start: float) -> None:
    """THEN: the preheat is found, so IHP can learn from it."""
    cycles = climate_history["cycles"]
    assert len(cycles) == 1, f"Expected one extracted cycle, got {len(cycles)}"
    assert cycles[0].start_time == BASE_TIME
    assert cycles[0].start_temp == pytest.approx(start)


@then("no heating cycle is extracted")
def no_cycle(climate_history: dict[str, Any]) -> None:
    """THEN: a thermostat switched off is not taken for a preheat."""
    assert climate_history["cycles"] == []
