"""Unit tests for the comparison of the cycle detection modes on a period (#351)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from custom_components.intelligent_heating_pilot.application.use_cases import (
    CompareCycleDetectionUseCase,
)
from custom_components.intelligent_heating_pilot.application.use_cases.compare_cycle_detection_use_case import (
    MAX_COMPARED_DAYS,
)
from custom_components.intelligent_heating_pilot.domain.interfaces import IHeatingCycleService
from custom_components.intelligent_heating_pilot.domain.services.contextual_lhs_calculator_service import (
    ContextualLHSCalculatorService,
)
from custom_components.intelligent_heating_pilot.domain.services.learning_cycle_filter import (
    CycleLearningVerdict,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
    CycleDetectionMode,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_exclusion import (
    CycleExclusion,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating import HeatingCycle
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    RiseVerdict,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataSet,
)
from tests.cycle_exclusion_stack import InMemoryExclusionStorage
from tests.unit.domain.fixtures import create_test_heating_cycle, make_rise_fit

DEVICE = "climate.living_room"
START = datetime(2026, 11, 28, 0, 0, tzinfo=UTC)
END = START + timedelta(days=1)
THRESHOLDS = CycleDetectionMode.THRESHOLDS
RISE_FIT = CycleDetectionMode.RISE_FIT


def _measured(hour: int, rise: float = 2.0) -> HeatingCycle:
    """A cycle of the threshold mode, learned from."""
    cycle = create_test_heating_cycle(DEVICE, START + timedelta(hours=hour), temp_increase=rise)
    return replace(
        cycle, disturbed=False, heating_phase_observed=True, dead_time_cycle_minutes=10.0
    )


def _fitted(hour: int, verdict: RiseVerdict, slope: float = 0.5) -> HeatingCycle:
    """A cycle of the rise fit mode."""
    return replace(
        _measured(hour),
        dead_time_cycle_minutes=60.0,
        fit=make_rise_fit(slope_per_hour=slope, dead_time_minutes=60.0),
        identification_verdict=verdict,
    )


class _Detector(IHeatingCycleService):
    def __init__(self, cycles: list[HeatingCycle] | None = None, error: bool = False) -> None:
        self.cycles = cycles or []
        self.error = error
        self.calls: list[tuple[datetime, datetime]] = []

    async def extract_heating_cycles(
        self,
        device_id: str,
        history_data_set: HistoricalDataSet,
        start_time: datetime,
        end_time: datetime,
        cycle_split_duration_minutes: int | None = 0,
    ) -> list[HeatingCycle]:
        self.calls.append((start_time, end_time))
        if self.error:
            raise ValueError("no heating state")
        return list(self.cycles)


class _Fixture:
    def __init__(self, thresholds: _Detector, rise_fit: _Detector) -> None:
        self.reads: list[tuple[datetime, datetime]] = []
        self.exclusions = InMemoryExclusionStorage()
        self.use_case = CompareCycleDetectionUseCase(
            device_id=DEVICE,
            read_history=self._read,
            detectors={THRESHOLDS: thresholds, RISE_FIT: rise_fit},
            learning_mode=lambda: THRESHOLDS,
            contextual_lhs_calculator=ContextualLHSCalculatorService(local_tz=UTC),
            exclusion_storage=self.exclusions,
        )

    async def _read(self, start: datetime, end: datetime) -> HistoricalDataSet:
        self.reads.append((start, end))
        return HistoricalDataSet(data={})


def _fixture(
    thresholds: list[HeatingCycle] | None = None, rise_fit: list[HeatingCycle] | None = None
) -> _Fixture:
    return _Fixture(_Detector(thresholds), _Detector(rise_fit))


class TestCompare:
    async def test_every_mode_runs_on_one_read_of_the_period(self) -> None:
        thresholds, rise_fit = _Detector([_measured(6)]), _Detector([])
        fixture = _Fixture(thresholds, rise_fit)

        await fixture.use_case.compare(START, END, RISE_FIT)

        assert fixture.reads == [(START, END)]
        assert thresholds.calls == rise_fit.calls == [(START, END)]

    async def test_the_cycles_of_the_listed_mode_come_oldest_first(self) -> None:
        fixture = _fixture(
            rise_fit=[_fitted(9, RiseVerdict.LEARNABLE), _fitted(6, RiseVerdict.DISTURBED)]
        )

        comparison = await fixture.use_case.compare(START, END, RISE_FIT)

        assert comparison.mode is RISE_FIT
        assert comparison.learning_mode is THRESHOLDS
        assert [insight.cycle.start_time.hour for insight in comparison.cycles] == [6, 9]
        assert [insight.verdict for insight in comparison.cycles] == [
            CycleLearningVerdict.DISTURBED,
            CycleLearningVerdict.USED,
        ]

    async def test_each_mode_is_summarized(self) -> None:
        fixture = _fixture(
            thresholds=[_measured(6, rise=0.0)],
            rise_fit=[
                _fitted(6, RiseVerdict.LEARNABLE, slope=0.3),
                _fitted(12, RiseVerdict.LEARNABLE, slope=0.5),
                _fitted(18, RiseVerdict.NOT_IDENTIFIABLE),
            ],
        )

        comparison = await fixture.use_case.compare(START, END, THRESHOLDS)

        thresholds, rise_fit = comparison.summaries
        assert thresholds.mode is THRESHOLDS
        assert (thresholds.total, thresholds.used, thresholds.median_slope) == (1, 0, None)
        assert rise_fit.mode is RISE_FIT
        assert (rise_fit.total, rise_fit.used) == (3, 2)
        assert rise_fit.median_slope == pytest.approx(0.4)
        assert rise_fit.median_dead_time_minutes == 60.0
        assert rise_fit.reasons == {"used": 2, "not_identifiable": 1}

    async def test_exclusions_apply_to_the_learning_mode_only(self) -> None:
        fixture = _fixture(thresholds=[_measured(6)], rise_fit=[_fitted(6, RiseVerdict.LEARNABLE)])
        await fixture.exclusions.add_exclusions(
            DEVICE, [CycleExclusion(START + timedelta(hours=6))]
        )

        learned = await fixture.use_case.compare(START, END, THRESHOLDS)
        fitted = await fixture.use_case.compare(START, END, RISE_FIT)

        assert learned.cycles[0].verdict is CycleLearningVerdict.EXCLUDED
        assert fitted.cycles[0].verdict is CycleLearningVerdict.USED

    async def test_a_mode_missing_its_data_detects_nothing(self) -> None:
        fixture = _Fixture(_Detector(error=True), _Detector([_fitted(6, RiseVerdict.LEARNABLE)]))

        comparison = await fixture.use_case.compare(START, END, THRESHOLDS)

        assert comparison.cycles == ()
        assert comparison.summaries[0].total == 0
        assert comparison.summaries[1].total == 1


class TestRefusedRequests:
    async def test_an_empty_period_is_refused(self) -> None:
        with pytest.raises(ValueError, match="end after"):
            await _fixture().use_case.compare(END, START, THRESHOLDS)

    async def test_a_too_long_period_is_refused(self) -> None:
        end = START + timedelta(days=MAX_COMPARED_DAYS, minutes=1)

        with pytest.raises(ValueError, match="longer"):
            await _fixture().use_case.compare(START, end, THRESHOLDS)

    async def test_a_mode_without_detector_is_refused(self) -> None:
        fixture = _fixture()
        use_case = CompareCycleDetectionUseCase(
            device_id=DEVICE,
            read_history=fixture._read,
            detectors={THRESHOLDS: _Detector()},
            learning_mode=lambda: THRESHOLDS,
            contextual_lhs_calculator=ContextualLHSCalculatorService(local_tz=UTC),
            exclusion_storage=fixture.exclusions,
        )

        assert use_case.modes == (THRESHOLDS,)
        with pytest.raises(ValueError, match="rise_fit"):
            await use_case.compare(START, END, RISE_FIT)
        assert fixture.reads == []
