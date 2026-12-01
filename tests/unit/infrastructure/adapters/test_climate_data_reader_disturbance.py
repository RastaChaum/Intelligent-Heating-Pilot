"""Tests for HAClimateDataReader.is_heating_disturbed (#301)."""

from __future__ import annotations

from unittest.mock import Mock

import pytest
from homeassistant.core import State

from custom_components.intelligent_heating_pilot.infrastructure.adapters.climate_data_reader import (
    HAClimateDataReader,
)
from custom_components.intelligent_heating_pilot.infrastructure.recorder_queue import (
    RecorderAccessQueue,
)

ENTITY = "climate.vtherm"


def _reader(state: State | None) -> HAClimateDataReader:
    hass = Mock()
    hass.states.get = Mock(return_value=state)
    return HAClimateDataReader(hass, RecorderAccessQueue(), ENTITY)


def _vtherm(visible: str, preset: str | None, requested: str = "heat") -> State:
    return State(
        ENTITY,
        visible,
        {
            "preset_mode": preset,
            "specific_states": {"requested_state": {"hvac_mode": requested, "preset": "comfort"}},
        },
    )


@pytest.mark.parametrize(
    ("state", "disturbed"),
    [
        (_vtherm("heat", "comfort"), False),
        (_vtherm("heat", "power"), True),
        (_vtherm("heat", "safety"), True),
        (_vtherm("off", "comfort"), True),
        (_vtherm("off", "comfort", requested="off"), False),
        (State(ENTITY, "off", {"preset_mode": "eco"}), False),
        (State(ENTITY, "unavailable", {}), False),
        (None, False),
    ],
    ids=[
        "heating",
        "load-shedding",
        "safety",
        "window-open",
        "switched-off-by-user",
        "other-climate-off",
        "unavailable",
        "missing",
    ],
)
def test_disturbance_from_the_visible_state(state: State | None, disturbed: bool) -> None:
    assert _reader(state).is_heating_disturbed() is disturbed
