"""Unit tests for the cycle detection learning uses, switchable at run time (#351)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from custom_components.intelligent_heating_pilot.domain.services.switchable_cycle_detector import (
    SwitchableCycleDetector,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
    CycleDetectionMode,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataSet,
)

START = datetime(2026, 11, 28, tzinfo=UTC)
END = START + timedelta(days=1)


def _detectors() -> dict[CycleDetectionMode, AsyncMock]:
    return {mode: AsyncMock() for mode in CycleDetectionMode}


async def test_cycles_come_from_the_selected_mode() -> None:
    detectors = _detectors()
    detector = SwitchableCycleDetector(detectors, CycleDetectionMode.THRESHOLDS)
    history = HistoricalDataSet(data={})

    detector.select(CycleDetectionMode.RISE_FIT)
    await detector.extract_heating_cycles("climate.room", history, START, END, 0)

    assert detector.mode is CycleDetectionMode.RISE_FIT
    detectors[CycleDetectionMode.RISE_FIT].extract_heating_cycles.assert_awaited_once_with(
        "climate.room", history, START, END, 0
    )
    detectors[CycleDetectionMode.THRESHOLDS].extract_heating_cycles.assert_not_awaited()


def test_a_mode_without_detector_is_refused() -> None:
    detectors = {CycleDetectionMode.THRESHOLDS: AsyncMock()}
    detector = SwitchableCycleDetector(detectors, CycleDetectionMode.THRESHOLDS)

    with pytest.raises(ValueError, match="rise_fit"):
        detector.select(CycleDetectionMode.RISE_FIT)
    with pytest.raises(ValueError):
        SwitchableCycleDetector(detectors, CycleDetectionMode.RISE_FIT)
    assert detector.mode is CycleDetectionMode.THRESHOLDS
