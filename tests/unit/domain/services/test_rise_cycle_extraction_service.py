"""Unit tests for the cycles of the ``rise_fit`` detection mode (#351)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.interfaces.cycle_identifier_interface import (
    ICycleIdentifier,
)
from custom_components.intelligent_heating_pilot.domain.services.rise_cycle_extraction_service import (
    RiseCycleExtractionService,
    rise_to_cycle,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    HeatingRise,
    RiseVerdict,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from tests.unit.domain.fixtures import get_test_datetime, make_heating_rise, make_rise_fit

ANCHOR = get_test_datetime()
DEVICE = "climate.living_room"


def _outdoor(*values: tuple[float, float]) -> dict[HistoricalDataKey, list[HistoricalMeasurement]]:
    """Outdoor readings, as (minutes after the anchor, °C)."""
    return {
        HistoricalDataKey.OUTDOOR_TEMP: [
            HistoricalMeasurement(ANCHOR + timedelta(minutes=minute), value, {}, "sensor.out")
            for minute, value in values
        ]
    }


class TestRiseToCycle:
    def test_the_cycle_carries_the_fitted_dead_time_and_slope(self) -> None:
        cycle = rise_to_cycle(make_heating_rise(ANCHOR), {})

        assert cycle is not None
        assert cycle.start_time == ANCHOR
        assert cycle.end_time == ANCHOR + timedelta(minutes=120)
        assert cycle.dead_time_cycle_minutes == 30.0
        assert cycle.dead_time_end_temp == pytest.approx(18.0)
        assert cycle.avg_heating_slope == 1.0
        assert cycle.heating_phase_observed is True
        assert cycle.identification_verdict is RiseVerdict.LEARNABLE

    def test_the_dead_time_is_in_clock_minutes_across_a_bridged_shedding(self) -> None:
        rise = make_heating_rise(ANCHOR)
        shedding = (ANCHOR + timedelta(minutes=10), ANCHOR + timedelta(minutes=22))
        rise = replace(rise, segment=replace(rise.segment, sheddings=(shedding,)))

        cycle = rise_to_cycle(rise, {})

        assert cycle is not None
        assert cycle.dead_time_cycle_minutes == 42.0

    def test_the_plateau_starts_where_the_fit_puts_it(self) -> None:
        fit = make_rise_fit(plateau_minutes=90.0)

        cycle = rise_to_cycle(make_heating_rise(ANCHOR, fit=fit), {})

        assert cycle is not None
        assert cycle.plateau_start_time == ANCHOR + timedelta(minutes=90)
        assert cycle.plateau_start_temp == pytest.approx(19.0)

    def test_a_rise_without_fit_has_no_heating_phase(self) -> None:
        rise = replace(make_heating_rise(ANCHOR), fit=None, verdict=RiseVerdict.NOT_IDENTIFIABLE)

        cycle = rise_to_cycle(rise, {})

        assert cycle is not None
        assert cycle.dead_time_cycle_minutes is None
        assert cycle.heating_phase_observed is False
        assert cycle.identification_verdict is RiseVerdict.NOT_IDENTIFIABLE

    def test_the_outdoor_temperature_is_averaged_over_the_rise(self) -> None:
        cycle = rise_to_cycle(make_heating_rise(ANCHOR), _outdoor((0, 4.0), (60, 6.0)))

        assert cycle is not None
        assert cycle.avg_outdoor_temp == pytest.approx(5.0, abs=1.0)

    def test_a_rise_without_any_indoor_reading_is_no_cycle(self) -> None:
        rise = replace(make_heating_rise(ANCHOR), start_temp=None, end_temp=None)

        assert rise_to_cycle(rise, {}) is None

    def test_a_missing_start_reading_falls_back_on_the_end_one(self) -> None:
        rise = replace(make_heating_rise(ANCHOR), start_temp=None)

        cycle = rise_to_cycle(rise, {})

        assert cycle is not None
        assert cycle.start_temp == cycle.end_temp == 19.8


class _FakeIdentifier(ICycleIdentifier):
    def __init__(self, rises: list[HeatingRise]) -> None:
        self.rises = rises

    async def identify_rises(
        self,
        device_id: str,
        history_data_set: HistoricalDataSet,
        start_time: datetime,
        end_time: datetime,
        reference_slope: float | None = None,
    ) -> list[HeatingRise]:
        return self.rises


class TestRiseCycleExtractionService:
    async def test_a_slope_far_above_the_others_is_flagged(self) -> None:
        rises = [
            make_heating_rise(ANCHOR + timedelta(days=day), fit=make_rise_fit(slope_per_hour=s))
            for day, s in enumerate((1.0, 1.1, 0.9, 5.0))
        ]
        service = RiseCycleExtractionService(_FakeIdentifier(rises))

        cycles = await service.extract_heating_cycles(
            DEVICE, HistoricalDataSet(data={}), ANCHOR, ANCHOR + timedelta(days=4)
        )

        assert [cycle.identification_verdict for cycle in cycles] == [
            RiseVerdict.LEARNABLE,
            RiseVerdict.LEARNABLE,
            RiseVerdict.LEARNABLE,
            RiseVerdict.IMPLAUSIBLE_SLOPE,
        ]

    async def test_rises_without_reading_are_left_out(self) -> None:
        empty = replace(make_heating_rise(ANCHOR), start_temp=None, end_temp=None)
        service = RiseCycleExtractionService(_FakeIdentifier([empty, make_heating_rise(ANCHOR)]))

        cycles = await service.extract_heating_cycles(
            DEVICE, HistoricalDataSet(data={}), ANCHOR, ANCHOR + timedelta(days=1)
        )

        assert len(cycles) == 1
