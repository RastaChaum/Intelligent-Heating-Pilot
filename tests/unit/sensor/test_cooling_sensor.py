"""Unit tests for the sensor of the temperature a room loses (#332)."""

from __future__ import annotations

from unittest.mock import Mock

from custom_components.intelligent_heating_pilot.const import EVENT_COOLING_UPDATED
from custom_components.intelligent_heating_pilot.domain.services.thermal_model_service import (
    ThermalModelService,
)
from custom_components.intelligent_heating_pilot.sensor import IntelligentHeatingPilotCoolingSensor
from tests.cooling_history import make_segment

WINDOW = "binary_sensor.room_window_state"


def make_sensor(nights: int, outdoor: float | None = 5.0) -> IntelligentHeatingPilotCoolingSensor:
    service = ThermalModelService()
    segments = [make_segment(n, hours=4, outdoor=outdoor) for n in range(nights)]
    coordinator = Mock(
        cooling_report=service.report(nights, service.learn(segments)),
        get_window_sensor=Mock(return_value=WINDOW),
    )
    entry = Mock(entry_id="entry", data={"name": "Room"})
    return IntelligentHeatingPilotCoolingSensor(coordinator, entry, "Room")


def test_it_shows_the_degrees_lost_in_one_hour() -> None:
    sensor = make_sensor(3)

    assert sensor.native_value == 0.73
    assert sensor.native_unit_of_measurement == "°C"
    # With a device class, a user in Fahrenheit would read 0.73 °C as 33.3 °F
    assert sensor.device_class is None
    assert sensor.extra_state_attributes == {
        "status": "learned",
        "segments_count": 3,
        "temperature_lost": {
            "0.5 h": 0.37,
            "1 h": 0.73,
            "1.5 h": 1.08,
            "2 h": 1.43,
            "3 h": 2.09,
            "4 h": 2.72,
        },
        "usual_gap": 15.0,
        "outdoor_source": True,
        "window_source": WINDOW,
        "speed_hours": 20.0,
        "shape": 1.0,
    }


def test_it_says_that_it_is_learning() -> None:
    sensor = make_sensor(2)

    assert sensor.native_value is None
    assert sensor.extra_state_attributes["status"] == "learning"
    assert sensor.extra_state_attributes["segments_count"] == 2


def test_it_says_that_the_drop_ignores_the_weather() -> None:
    sensor = make_sensor(3, outdoor=None)

    assert sensor.native_value is not None
    assert sensor.extra_state_attributes["outdoor_source"] is False
    assert sensor.extra_state_attributes["usual_gap"] is None


def test_it_is_unknown_before_the_device_is_loaded() -> None:
    sensor = make_sensor(3)
    sensor._coordinator.cooling_report = None

    assert sensor.native_value is None
    assert sensor.extra_state_attributes == {}


async def test_it_follows_the_updates_of_its_own_device(hass) -> None:  # type: ignore[no-untyped-def]
    sensor = make_sensor(3)
    sensor.hass = hass
    sensor.async_write_ha_state = Mock()  # type: ignore[method-assign]
    await sensor.async_added_to_hass()

    hass.bus.async_fire(EVENT_COOLING_UPDATED, {"entry_id": "another"})
    await hass.async_block_till_done()
    sensor.async_write_ha_state.assert_not_called()

    hass.bus.async_fire(EVENT_COOLING_UPDATED, {"entry_id": "entry"})
    await hass.async_block_till_done()
    sensor.async_write_ha_state.assert_called_once()
