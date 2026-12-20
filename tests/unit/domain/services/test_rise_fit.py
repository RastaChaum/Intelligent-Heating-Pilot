"""Unit tests for the piecewise-linear fit of a heating rise (#351)."""

from __future__ import annotations

from datetime import timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.services.rise_fit import (
    fit_rise,
    resample_hold,
)
from tests.unit.domain.fixtures import get_test_datetime, ramp

START = get_test_datetime()


def _rounded(curve, minutes: int, step: float = 0.1) -> list[float]:
    """Resampled readings of a sensor rounding to its step, one per minute."""
    return [round(round(curve(minute) / step) * step, 2) for minute in range(minutes + 1)]


class TestResampleHold:
    def test_holds_the_last_reading_until_the_next(self) -> None:
        readings = [(START, 19.0), (START + timedelta(minutes=2, seconds=30), 19.1)]

        values = resample_hold(readings, START, START + timedelta(minutes=4))

        assert values == [19.0, 19.0, 19.0, 19.1, 19.1]

    def test_starts_from_the_reading_before_the_anchor(self) -> None:
        readings = [(START - timedelta(hours=1), 18.5)]

        assert resample_hold(readings, START, START + timedelta(minutes=2)) == [18.5] * 3

    def test_leaves_out_the_skipped_intervals(self) -> None:
        readings = [(START, 19.0), (START + timedelta(minutes=3), 19.1)]
        skipped = [(START + timedelta(minutes=1), START + timedelta(minutes=3))]

        values = resample_hold(readings, START, START + timedelta(minutes=4), skipped=skipped)

        assert values == [19.0, 19.1, 19.1]

    def test_is_none_without_a_reading_at_or_before_the_anchor(self) -> None:
        readings = [(START + timedelta(minutes=1), 19.0)]

        assert resample_hold(readings, START, START + timedelta(minutes=5)) is None


class TestFitRise:
    def test_a_single_outlier_does_not_move_the_hinge(self) -> None:
        """The 2026-11-28 living room: 61 min flat, then 0.33 °C/h, one 19.2 °C outlier."""
        values = _rounded(ramp(19.0, 61, 0.33), 200)
        values[4] = 19.2

        fit = fit_rise(values)

        assert fit is not None
        assert fit.dead_time_minutes == pytest.approx(61, abs=5)
        assert fit.slope_per_hour == pytest.approx(0.33, abs=0.03)
        assert fit.plateau_minutes is None
        assert fit.rmse < 0.05

    def test_a_coarse_sensor_on_a_slow_room_recovers_the_slope(self) -> None:
        values = _rounded(ramp(19.0, 30, 0.2), 360, step=0.2)

        fit = fit_rise(values)

        assert fit is not None
        assert fit.slope_per_hour == pytest.approx(0.2, abs=0.05)

    def test_a_room_settling_below_its_target_gets_a_plateau(self) -> None:
        """#267: 30 min flat, 1 °C/h up to 19.7 °C, then flat; the slope is the ramp's."""
        values = [min(value, 19.7) for value in _rounded(ramp(18.5, 30, 1.0), 360)]

        fit = fit_rise(values)

        assert fit is not None
        assert fit.slope_per_hour == pytest.approx(1.0, abs=0.05)
        assert fit.dead_time_minutes == pytest.approx(30, abs=5)
        assert fit.plateau_minutes == pytest.approx(102, abs=5)

    def test_a_room_cooling_during_the_dead_time_gets_a_sloped_first_piece(self) -> None:
        def underfloor(minute: float) -> float:
            if minute < 90:
                return 19.0 - 0.2 * minute / 60
            return 18.7 + 0.3 * (minute - 90) / 60

        fit = fit_rise(_rounded(underfloor, 360))

        assert fit is not None
        assert fit.pre_slope_per_hour == pytest.approx(-0.2, abs=0.05)
        assert fit.dead_time_minutes == pytest.approx(90, abs=5)
        assert fit.slope_per_hour == pytest.approx(0.3, abs=0.03)

    def test_a_room_warming_at_once_has_no_dead_time(self) -> None:
        fit = fit_rise(_rounded(ramp(18.0, 0, 1.5), 120))

        assert fit is not None
        assert fit.dead_time_minutes == pytest.approx(0, abs=2)
        assert fit.slope_per_hour == pytest.approx(1.5, abs=0.05)

    def test_a_flat_room_has_no_fit(self) -> None:
        assert fit_rise([19.0] * 120) is None

    def test_a_cooling_room_has_no_fit(self) -> None:
        assert fit_rise(_rounded(lambda minute: 19.0 - minute / 60, 120)) is None

    def test_too_few_points_have_no_fit(self) -> None:
        assert fit_rise([19.0, 19.1, 19.2]) is None
        assert fit_rise([]) is None

    def test_reports_its_quality(self) -> None:
        values = _rounded(ramp(18.0, 30, 1.0), 150)

        fit = fit_rise(values)

        assert fit is not None
        assert fit.grid_points == 151
        assert fit.span_minutes == 150
        assert fit.r_squared > 0.95
        assert fit.start_level == pytest.approx(18.0, abs=0.05)
        assert fit.amplitude == pytest.approx(2.0, abs=0.1)
