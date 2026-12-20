"""Unit tests for the value objects of an identified heating rise (#351)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    RiseEnd,
    RiseVerdict,
)
from tests.unit.domain.fixtures import get_test_datetime, make_heating_rise, make_rise_fit

ANCHOR = get_test_datetime()


class TestRiseFit:
    def test_the_ramp_runs_to_the_end_without_plateau(self) -> None:
        fit = make_rise_fit(dead_time_minutes=30.0, span_minutes=120.0, slope_per_hour=1.2)

        assert fit.ramp_minutes == 90.0
        assert fit.amplitude == pytest.approx(1.8)

    def test_the_ramp_stops_at_the_plateau(self) -> None:
        fit = make_rise_fit(dead_time_minutes=30.0, plateau_minutes=60.0)

        assert fit.ramp_minutes == 30.0

    def test_the_fitted_temperature_follows_the_three_pieces(self) -> None:
        fit = make_rise_fit(
            start_level=18.0,
            pre_slope_per_hour=-0.6,
            dead_time_minutes=30.0,
            slope_per_hour=1.2,
            plateau_minutes=80.0,
        )

        assert fit.temperature_at(0) == pytest.approx(18.0)
        assert fit.temperature_at(30) == pytest.approx(17.7)
        assert fit.temperature_at(80) == pytest.approx(18.7)
        assert fit.temperature_at(120) == pytest.approx(18.7)


class TestWallTime:
    def test_heating_time_stops_during_a_bridged_shedding(self) -> None:
        segment = make_heating_rise(ANCHOR).segment
        segment = replace(
            segment, sheddings=((ANCHOR + timedelta(minutes=20), ANCHOR + timedelta(minutes=30)),)
        )

        assert segment.wall_time(10) == ANCHOR + timedelta(minutes=10)
        assert segment.wall_time(20) == ANCHOR + timedelta(minutes=20)
        assert segment.wall_time(30) == ANCHOR + timedelta(minutes=40)

    def test_without_shedding_heating_time_is_wall_time(self) -> None:
        assert make_heating_rise(ANCHOR).segment.wall_time(45) == ANCHOR + timedelta(minutes=45)


class TestHeatingRise:
    def test_places_the_hinge_and_the_plateau_in_time(self) -> None:
        rise = make_heating_rise(ANCHOR, fit=make_rise_fit(plateau_minutes=100.0))

        assert rise.heating_phase_start_time == ANCHOR + timedelta(minutes=30)
        assert rise.plateau_start_time == ANCHOR + timedelta(minutes=100)
        assert rise.end_time == ANCHOR + timedelta(minutes=120)

    def test_a_rise_without_fit_has_no_phase(self) -> None:
        rise = make_heating_rise(ANCHOR)
        rise = type(rise)(**{**rise.__dict__, "fit": None})

        assert rise.heating_phase_start_time is None
        assert rise.plateau_start_time is None

    @pytest.mark.parametrize(
        ("end", "aborted"),
        [
            (RiseEnd.SETPOINT_LOWERED, True),
            (RiseEnd.MODE_OFF, True),
            (RiseEnd.LOAD_SHEDDING, True),
            (RiseEnd.TARGET_REACHED, False),
            (RiseEnd.HORIZON, False),
            (RiseEnd.DATA_END, False),
        ],
    )
    def test_an_interrupted_demand_is_aborted(self, end: RiseEnd, aborted: bool) -> None:
        assert make_heating_rise(ANCHOR, end_reason=end).aborted is aborted

    def test_only_the_learnable_verdict_is_learnable(self) -> None:
        assert make_heating_rise(ANCHOR).learnable
        assert not make_heating_rise(ANCHOR, verdict=RiseVerdict.DISTURBED).learnable
