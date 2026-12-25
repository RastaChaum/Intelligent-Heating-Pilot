"""Unit tests for the onset of heat the heater cannot explain (#310)."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.services.foreign_heat import (
    foreign_heat_onset,
)
from tests.unit.domain.fixtures import get_test_datetime

ANCHOR = get_test_datetime()


def _readings(*values: tuple[float, float]) -> list[tuple[datetime, float]]:
    return [(ANCHOR + timedelta(minutes=minute), value) for minute, value in values]


def _slow_ramp(until: int = 60) -> list[tuple[float, float]]:
    """A room warming by 0.1 °C every 10 minutes (0.6 °C/h)."""
    return [(minute, 18.0 + minute / 100) for minute in range(0, until + 1, 10)]


def test_a_shower_during_a_steady_rise_starts_where_the_rise_jumps() -> None:
    readings = _readings(*_slow_ramp(), (65, 19.4), (68, 20.2))

    assert foreign_heat_onset(readings) == ANCHOR + timedelta(minutes=60)


def test_a_steady_rise_has_no_foreign_heat() -> None:
    assert foreign_heat_onset(_readings(*_slow_ramp(180))) is None


def test_a_fast_heater_is_not_foreign_heat() -> None:
    """4.8 °C/h after a dead time: fast, but the pace it set itself."""
    readings = _readings((0, 17.0), *[(20 + i * 2.5, 17.0 + 0.2 * i) for i in range(1, 16)])

    assert foreign_heat_onset(readings) is None


def test_a_jump_before_any_pace_is_set_is_left_to_the_slope_check() -> None:
    assert foreign_heat_onset(_readings((0, 18.0), (30, 18.0), (35, 19.5))) is None


@pytest.mark.parametrize("jump", [0.6, 0.8])
def test_a_small_jump_is_sensor_noise_or_a_coarse_step(jump: float) -> None:
    readings = _readings(*_slow_ramp(), (62, 18.6 + jump))

    assert foreign_heat_onset(readings) is None


def test_no_reading_has_no_foreign_heat() -> None:
    assert foreign_heat_onset([]) is None


def test_one_outlier_reading_does_not_cut_the_rise() -> None:
    readings = _readings(*_slow_ramp(), (62, 20.0), (63, 18.6), (70, 18.7))

    assert foreign_heat_onset(readings) is None
