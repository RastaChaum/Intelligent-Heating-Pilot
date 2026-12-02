"""Unit tests for reading a recorded heating state (shared since #351)."""

from __future__ import annotations

import pytest

from custom_components.intelligent_heating_pilot.domain.services.heating_state import (
    has_disturbance_preset,
    is_heating_active,
    is_load_shedding,
    is_mode_on,
    preset_of,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalMeasurement,
)
from tests.unit.domain.fixtures import get_test_datetime


def _state(value, **attributes) -> HistoricalMeasurement:
    return HistoricalMeasurement(get_test_datetime(), value, attributes, "climate.x")


@pytest.mark.parametrize(
    ("mode", "expected"), [("heat", True), ("AUTO", True), ("heat_cool", True), ("off", False)]
)
def test_is_mode_on_reads_the_hvac_mode(mode: str, expected: bool) -> None:
    assert is_mode_on(_state("idle", hvac_mode=mode)) is expected


@pytest.mark.parametrize(
    ("value", "expected"), [("on", True), ("off", False), (1, True), (0, False)]
)
def test_is_mode_on_falls_back_to_the_state(value, expected: bool) -> None:
    assert is_mode_on(_state(value)) is expected


@pytest.mark.parametrize(
    ("action", "expected"), [("heating", True), ("Preheating", True), ("idle", False)]
)
def test_is_heating_active_reads_the_hvac_action(action: str, expected: bool) -> None:
    assert is_heating_active(_state(action, hvac_action=action)) is expected


@pytest.mark.parametrize(("value", "expected"), [("heat", True), ("off", False), (True, True)])
def test_is_heating_active_falls_back_to_the_state(value, expected: bool) -> None:
    assert is_heating_active(_state(value)) is expected


def test_presets_are_read_lower_cased() -> None:
    shedding = _state("heating", preset_mode="Power")
    safety = _state("heating", preset_mode="safety")

    assert preset_of(shedding) == "power"
    assert is_load_shedding(shedding)
    assert has_disturbance_preset(shedding)
    assert has_disturbance_preset(safety)
    assert not is_load_shedding(safety)
    assert preset_of(_state("heating", preset_mode=3)) is None
    assert not has_disturbance_preset(_state("heating", preset_mode="comfort"))
