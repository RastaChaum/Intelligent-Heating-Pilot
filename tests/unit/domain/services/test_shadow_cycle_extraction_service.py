"""Unit tests for the shadow mode of the rise identification (#351)."""

from __future__ import annotations

import logging
from datetime import timedelta
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.intelligent_heating_pilot.domain.interfaces.cycle_identifier_interface import (
    ICycleIdentifier,
)
from custom_components.intelligent_heating_pilot.domain.interfaces.heating_cycle_service_interface import (
    IHeatingCycleService,
)
from custom_components.intelligent_heating_pilot.domain.services.shadow_cycle_extraction_service import (
    ShadowCycleExtractionService,
    compare_rises_with_cycles,
    describe_cycle,
    describe_rise,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    RiseVerdict,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataSet,
)
from tests.unit.domain.fixtures import (
    create_test_heating_cycle,
    get_test_datetime,
    make_heating_rise,
    make_rise_fit,
)

START = get_test_datetime()
END = START + timedelta(days=1)
DEVICE = "climate.living_room"
HISTORY = HistoricalDataSet(data={})


def _services(rises=None, error: Exception | None = None):
    cycles = [create_test_heating_cycle(DEVICE, START + timedelta(hours=1))]
    primary = Mock(spec=IHeatingCycleService)
    primary.extract_heating_cycles = AsyncMock(return_value=cycles)
    identifier = Mock(spec=ICycleIdentifier)
    identifier.identify_rises = AsyncMock(return_value=rises or [], side_effect=error)
    return ShadowCycleExtractionService(primary, identifier), primary, identifier, cycles


class TestShadowCycleExtractionService:
    async def test_returns_the_cycles_of_the_current_extraction(self) -> None:
        shadow, primary, identifier, cycles = _services([make_heating_rise(START)])

        result = await shadow.extract_heating_cycles(DEVICE, HISTORY, START, END, 30)

        assert result is cycles
        primary.extract_heating_cycles.assert_awaited_once_with(DEVICE, HISTORY, START, END, 30)
        identifier.identify_rises.assert_awaited_once_with(DEVICE, HISTORY, START, END)

    async def test_an_identifier_error_does_not_break_the_extraction(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        shadow, _, _, cycles = _services(error=RuntimeError("boom"))

        with caplog.at_level(logging.WARNING):
            result = await shadow.extract_heating_cycles(DEVICE, HISTORY, START, END)

        assert result is cycles
        assert "Shadow identification" in caplog.text

    async def test_logs_both_results_side_by_side(self, caplog: pytest.LogCaptureFixture) -> None:
        rise = make_heating_rise(START + timedelta(minutes=50))
        shadow, _, _, _ = _services([rise])

        with caplog.at_level(logging.DEBUG):
            await shadow.extract_heating_cycles(DEVICE, HISTORY, START, END)

        assert "1 rises (1 learnable) vs 1 current cycles" in caplog.text
        assert "setpoint_step_up" in caplog.text
        assert "current: cycle" in caplog.text

    async def test_flags_implausible_slopes_against_the_period(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        rises = [
            make_heating_rise(START + timedelta(hours=hour), fit=make_rise_fit(slope_per_hour=s))
            for hour, s in ((1, 0.5), (5, 0.6), (9, 0.7), (13, 3.0))
        ]
        shadow, _, _, _ = _services(rises)

        with caplog.at_level(logging.DEBUG):
            await shadow.extract_heating_cycles(DEVICE, HISTORY, START, END)

        assert "4 rises (3 learnable)" in caplog.text
        assert RiseVerdict.IMPLAUSIBLE_SLOPE.value in caplog.text


class TestCompareRisesWithCycles:
    def test_pairs_each_rise_with_the_cycles_it_overlaps(self) -> None:
        overlapping = create_test_heating_cycle(DEVICE, START + timedelta(minutes=30))
        apart = create_test_heating_cycle(DEVICE, START + timedelta(hours=6))
        rise = make_heating_rise(START, minutes=120)

        comparisons, unpaired = compare_rises_with_cycles([rise], [apart, overlapping])

        assert comparisons[0].rise is rise
        assert comparisons[0].cycles == (overlapping,)
        assert unpaired == [apart]

    def test_a_rise_without_cycle_is_compared_with_none(self) -> None:
        comparisons, unpaired = compare_rises_with_cycles([make_heating_rise(START)], [])

        assert comparisons[0].cycles == ()
        assert unpaired == []


class TestDescriptions:
    def test_a_rise_without_fit_says_so(self) -> None:
        rise = make_heating_rise(START, verdict=RiseVerdict.NOT_IDENTIFIABLE)
        rise = type(rise)(**{**rise.__dict__, "fit": None})

        assert "no fit -> not_identifiable" in describe_rise(rise)

    def test_a_rise_with_a_plateau_names_it(self) -> None:
        rise = make_heating_rise(START, fit=make_rise_fit(plateau_minutes=90.0))

        assert f"plateau {START + timedelta(minutes=90)}" in describe_rise(rise)

    def test_a_cycle_names_its_dead_time_slope_and_verdict(self) -> None:
        description = describe_cycle(create_test_heating_cycle(DEVICE, START))

        assert "dead time" in description
        assert "°C/h ->" in description
