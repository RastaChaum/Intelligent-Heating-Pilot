"""Tests of the reconciliation of the cycles read again with the stored ones (#352)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.services.cycle_reconciliation import (
    HistoryCoverage,
    history_coverage,
    reconcile_cycles,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating import HeatingCycle
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)

DAY = datetime(2026, 12, 20, tzinfo=UTC)
COVERAGE = HistoryCoverage(since=DAY, until=DAY + timedelta(days=1))


def _cycle(start: float, end: float) -> HeatingCycle:
    """A cycle between two hours of the day read, negative the day before."""
    return HeatingCycle(
        device_id="d",
        start_time=DAY + timedelta(hours=start),
        end_time=DAY + timedelta(hours=end),
        target_temp=20.0,
        start_temp=18.0,
        end_temp=20.0,
    )


@pytest.mark.parametrize(
    ("stored", "found", "outdated", "new"),
    [
        pytest.param([], [(6, 8)], [], [(6, 8)], id="a lost cycle is stored"),
        pytest.param([(6, 8)], [(6, 9)], [(6, 8)], [(6, 9)], id="a covered cycle is replaced"),
        pytest.param([(-1, 2)], [(0, 2), (6, 8)], [], [(6, 8)], id="cut by the start"),
        pytest.param([(23, 26)], [(23, 24)], [], [], id="cut by the end"),
        pytest.param([(-30, -28)], [(6, 8)], [], [(6, 8)], id="another day is left alone"),
    ],
)
def test_reconcile(stored: list, found: list, outdated: list, new: list) -> None:
    changes = reconcile_cycles(
        [_cycle(*span) for span in found], [_cycle(*span) for span in stored], COVERAGE
    )

    assert list(changes.outdated) == [_cycle(*span) for span in outdated]
    assert list(changes.new) == [_cycle(*span) for span in new]


def _history(**hours: float | None) -> HistoricalDataSet:
    keys = {
        "indoor": HistoricalDataKey.INDOOR_TEMP,
        "target": HistoricalDataKey.TARGET_TEMP,
        "heating": HistoricalDataKey.HEATING_STATE,
    }
    return HistoricalDataSet(
        data={
            keys[name]: [HistoricalMeasurement(DAY + timedelta(hours=hour), 1.0, {}, "climate.x")]
            for name, hour in hours.items()
            if hour is not None
        }
    )


def test_the_coverage_starts_once_every_reading_is_known() -> None:
    until = DAY + timedelta(days=1)

    coverage = history_coverage(_history(indoor=0, target=3, heating=1), until)

    assert coverage == HistoryCoverage(since=DAY + timedelta(hours=3), until=until)
    assert history_coverage(_history(indoor=0, target=0, heating=None), until) is None
