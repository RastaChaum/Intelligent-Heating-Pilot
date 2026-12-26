"""A room learns how it cools from a real recorder, with VTherm and standard climates (#332)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.intelligent_heating_pilot.application.heating_cycle_lifecycle_manager_factory import (
    HeatingCycleLifecycleManagerFactory,
)
from custom_components.intelligent_heating_pilot.application.use_cases import LearnCoolingUseCase
from custom_components.intelligent_heating_pilot.domain.interfaces.device_config_reader_interface import (
    DeviceConfig,
)
from custom_components.intelligent_heating_pilot.domain.services import HeatingCycleService
from custom_components.intelligent_heating_pilot.domain.value_objects.cooling import CoolingStatus
from custom_components.intelligent_heating_pilot.infrastructure.adapters import (
    HAHeatingCycleStorage,
    find_window_sensor,
    recording_extraction_queue,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.cooling_segment_storage import (
    HACoolingSegmentStorage,
)
from tests.cooling_history import OUTDOOR_TEMP, FakeSunReader, left

CLIMATE = "climate.room"
OUTDOOR = "sensor.outdoor"
NIGHTS = 3


def _stop(night: int) -> datetime:
    """22:00 UTC of the days before yesterday, so that every night is over."""
    today = datetime.now(UTC).replace(hour=22, minute=0, second=0, microsecond=0)
    return today - timedelta(days=NIGHTS + 1 - night)


class NoSun(FakeSunReader):
    """The test runs at any time of the year: daylight is not checked."""

    async def get_daylight_periods(self, start: datetime, end: datetime) -> list:
        return []


def _record_nights(hass: HomeAssistant, action: bool, window: str | None = None) -> None:
    """Record nights where the setpoint goes from 20 to 15 °C at 22:00, for 5 hours."""

    def climate(time: datetime, temp: float, target: float, state: str) -> None:
        attributes: dict[str, Any] = {"current_temperature": temp, "temperature": target}
        if action:
            attributes["hvac_action"] = state
        hass.states.async_set(CLIMATE, "heat", attributes, timestamp=time.timestamp())

    first = _stop(0) - timedelta(hours=2)
    hass.states.async_set(
        OUTDOOR, str(OUTDOOR_TEMP), {"unit_of_measurement": "°C"}, timestamp=first.timestamp()
    )
    if window is not None:
        hass.states.async_set(window, "off", timestamp=first.timestamp())
    for night in range(NIGHTS):
        stop = _stop(night)
        climate(stop - timedelta(hours=1), 20.0, 20.0, "heating")
        for step in range(30):
            temp = round(OUTDOOR_TEMP + 15 * left(step / 6), 2)
            climate(stop + timedelta(minutes=10 * step), temp, 15.0, "idle")
        if window is not None:
            opened = stop + timedelta(hours=2, minutes=5)
            hass.states.async_set(window, "on", timestamp=opened.timestamp())
            closed = opened + timedelta(minutes=30)
            hass.states.async_set(window, "off", timestamp=closed.timestamp())
        climate(stop + timedelta(hours=5), 16.7, 20.0, "heating")


async def _learn(hass: HomeAssistant) -> LearnCoolingUseCase:
    """Extract the recorded history as the device does at startup."""
    await async_wait_recording_done(hass)
    cooling = LearnCoolingUseCase(
        device_id="entry",
        store=HACoolingSegmentStorage(hass, "entry"),
        sun_reader=NoSun(),
        now=lambda: datetime.now(UTC),
        retention_days=lambda: 30,
        on_learned=lambda: None,
    )
    manager = HeatingCycleLifecycleManagerFactory.create(
        hass=hass,
        device_config=DeviceConfig(
            device_id="entry",
            climate_entity_id=CLIMATE,
            scheduler_entities=[],
            temperature_out_entity_id=OUTDOOR,
        ),
        heating_cycle_service=HeatingCycleService(),
        cycle_cache=HAHeatingCycleStorage(hass, "entry"),
        on_history_read=cooling.learn_from_history,
    )
    with patch.object(recording_extraction_queue, "QUEUE_YIELD_SECONDS", 0):
        await manager.refresh_heating_cycle_cache()
        assert manager._extraction_task is not None
        await manager._extraction_task
    await manager.cancel()
    return cooling


def _add_vtherm_window(hass: HomeAssistant, disabled: bool = False) -> str:
    """Register the entities a Versatile Thermostat with window detection creates."""
    entry = MockConfigEntry(domain="versatile_thermostat")
    entry.add_to_hass(hass)
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "climate", entry.domain, "room", suggested_object_id="room", config_entry=entry
    )
    registry.async_get_or_create(
        "binary_sensor", entry.domain, "room_window_bypass_state", config_entry=entry
    )
    return registry.async_get_or_create(
        "binary_sensor",
        entry.domain,
        "room_window_state",
        suggested_object_id="room_window_state",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER if disabled else None,
    ).entity_id


@pytest.mark.parametrize("action", [True, False])
async def test_a_standard_climate_learns_its_cooling(
    recorder_mock: Any, hass: HomeAssistant, action: bool
) -> None:
    _record_nights(hass, action)

    report = (await _learn(hass)).report

    assert report.status is CoolingStatus.LEARNED
    assert report.segments_count == NIGHTS
    assert report.lost_in_display_time == pytest.approx(0.73, abs=0.05)
    assert report.model is not None and report.model.max_minutes == 240


async def test_the_window_sensor_of_vtherm_ends_the_segments(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    _record_nights(hass, action=True, window=_add_vtherm_window(hass))

    report = (await _learn(hass)).report

    assert report.segments_count == NIGHTS
    # Opened 2 h 05 min after the stop
    assert report.model is not None and report.model.max_minutes == 120


async def test_the_days_read_are_explored(recorder_mock: Any, hass: HomeAssistant) -> None:
    _record_nights(hass, action=False)

    await _learn(hass)

    cache = await HAHeatingCycleStorage(hass, "entry").get_cache_data("entry")
    assert cache is not None
    yesterday: date = (datetime.now(UTC) - timedelta(days=1)).date()
    assert len([day for day in cache.explored_dates if day <= yesterday]) >= NIGHTS


async def test_only_an_enabled_vtherm_sensor_is_a_window_sensor(hass: HomeAssistant) -> None:
    assert find_window_sensor(hass, CLIMATE) is None

    _add_vtherm_window(hass, disabled=True)
    assert find_window_sensor(hass, CLIMATE) is None

    er.async_get(hass).async_update_entity("binary_sensor.room_window_state", disabled_by=None)
    assert find_window_sensor(hass, CLIMATE) == "binary_sensor.room_window_state"
