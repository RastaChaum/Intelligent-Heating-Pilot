"""Unit tests for the identification of heating rises from a climate history (#351)."""

from __future__ import annotations

import random
from datetime import timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.services.rise_identification_service import (
    RiseIdentificationService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    RiseEnd,
    RiseVerdict,
)
from tests.unit.domain.fixtures import ClimateHistoryBuilder, get_test_datetime, ramp

START = get_test_datetime()
END = START + timedelta(hours=12)


def _preheat(slope: float = 1.0) -> ClimateHistoryBuilder:
    """An idle room at 18 °C whose target steps up to 20 °C at minute 60; warms from 90."""
    history = ClimateHistoryBuilder(START).state(0).target(0, 18.0).indoor(0, 18.0)
    history.target(60, 20.0).state(61, action="heating")
    return history.indoor_curve(61, 400, ramp(18.0, 90, slope))


async def _identify(history: ClimateHistoryBuilder, reference: float | None = None):
    return await RiseIdentificationService().identify_rises(
        "climate.living_room", history.build(), START, END, reference
    )


class TestRiseIdentificationService:
    async def test_identifies_the_dead_time_and_the_slope(self) -> None:
        [rise] = await _identify(_preheat())

        assert rise.verdict is RiseVerdict.LEARNABLE
        assert rise.fit is not None
        assert rise.fit.dead_time_minutes == pytest.approx(30, abs=5)
        assert rise.fit.slope_per_hour == pytest.approx(1.0, abs=0.05)
        assert rise.start_temp == 18.0
        assert rise.end_temp == pytest.approx(19.8)
        assert rise.readings >= 15
        assert not rise.disturbed

    async def test_a_short_load_shedding_is_left_out_of_the_heating_time(self) -> None:
        """12 minutes without heating during the dead time: the room warms 12 minutes later."""
        history = ClimateHistoryBuilder(START).state(0).target(0, 18.0).indoor(0, 18.0)
        history.target(60, 20.0).state(61, action="heating")
        history.state(70, action="idle", preset="power").target(70, 7.0)
        history.state(82, action="heating", preset="comfort").target(82, 20.0)
        history.indoor_curve(61, 400, ramp(18.0, 102, 1.0))

        [rise] = await _identify(history)

        assert rise.verdict is RiseVerdict.LEARNABLE
        assert not rise.disturbed
        assert rise.fit is not None
        assert rise.fit.dead_time_minutes == pytest.approx(30, abs=5)
        assert rise.fit.slope_per_hour == pytest.approx(1.0, abs=0.05)
        assert rise.heating_phase_start_time == rise.segment.wall_time(rise.fit.dead_time_minutes)
        assert rise.heating_phase_start_time > START + timedelta(minutes=60 + 35)

    async def test_a_long_load_shedding_makes_the_rise_disturbed(self) -> None:
        history = _preheat().state(120, action="heating", preset="power")

        [rise] = await _identify(history)

        assert rise.disturbed
        assert rise.aborted
        assert rise.verdict is RiseVerdict.DISTURBED

    async def test_a_room_that_does_not_warm_is_not_identifiable(self) -> None:
        """A thermostat reporting heating while delivering almost nothing."""
        history = ClimateHistoryBuilder(START).state(0).target(0, 18.0).indoor(0, 19.0)
        history.target(60, 20.0)
        noise = random.Random(351)
        for minute in range(65, 420, 7):
            history.indoor(minute, noise.choice([18.9, 19.0, 19.1]))

        [rise] = await _identify(history)

        assert rise.segment.end_reason is RiseEnd.HORIZON
        assert rise.verdict is RiseVerdict.NOT_IDENTIFIABLE

    async def test_a_slope_far_above_the_reference_is_implausible(self) -> None:
        [rise] = await _identify(_preheat(slope=2.0), reference=0.5)

        assert rise.verdict is RiseVerdict.IMPLAUSIBLE_SLOPE

    async def test_safety_mode_makes_the_rise_disturbed(self) -> None:
        [rise] = await _identify(_preheat().state(120, action="heating", preset="safety"))

        assert rise.verdict is RiseVerdict.DISTURBED

    async def test_a_rise_aborted_early_is_kept_but_not_identifiable(self) -> None:
        history = _preheat().target(80, 18.0)

        [rise] = await _identify(history)

        assert rise.aborted
        assert rise.verdict is RiseVerdict.NOT_IDENTIFIABLE

    async def test_a_history_without_rise_gives_none(self) -> None:
        history = ClimateHistoryBuilder(START).state(0).target(0, 20.0).indoor(0, 20.0)

        assert await _identify(history) == []
