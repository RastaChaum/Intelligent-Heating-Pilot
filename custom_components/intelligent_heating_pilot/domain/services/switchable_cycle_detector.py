"""The cycle detection a device learns from, switchable at run time (#351)."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import datetime

from ..interfaces.heating_cycle_service_interface import IHeatingCycleService
from ..value_objects.cycle_detection_mode import CycleDetectionMode
from ..value_objects.heating import HeatingCycle
from ..value_objects.historical_data import HistoricalDataSet

_LOGGER = logging.getLogger(__name__)


class SwitchableCycleDetector(IHeatingCycleService):
    """Detects cycles with the mode selected among several, so learning can change mode.

    The lifecycle manager and the extraction queue hold this one detector; choosing another
    mode only selects another delegate, without rebuilding them.
    """

    def __init__(
        self,
        detectors: Mapping[CycleDetectionMode, IHeatingCycleService],
        mode: CycleDetectionMode,
    ) -> None:
        """Initialize the detector.

        Args:
            detectors: One detector per available mode.
            mode: The mode selected at first.

        Raises:
            ValueError: If ``mode`` has no detector.
        """
        self._detectors = dict(detectors)
        self._mode = self._known(mode)

    @property
    def mode(self) -> CycleDetectionMode:
        """The mode cycles are detected with."""
        return self._mode

    @property
    def detectors(self) -> Mapping[CycleDetectionMode, IHeatingCycleService]:
        """Every available detector, by mode."""
        return dict(self._detectors)

    def select(self, mode: CycleDetectionMode) -> None:
        """Detect cycles with another mode from now on.

        Raises:
            ValueError: If ``mode`` has no detector.
        """
        self._mode = self._known(mode)
        _LOGGER.debug("Cycles are now detected with the %s mode", mode.value)

    async def extract_heating_cycles(
        self,
        device_id: str,
        history_data_set: HistoricalDataSet,
        start_time: datetime,
        end_time: datetime,
        cycle_split_duration_minutes: int | None = 0,
    ) -> list[HeatingCycle]:
        """Extract cycles with the selected mode. See ``IHeatingCycleService``."""
        return await self._detectors[self._mode].extract_heating_cycles(
            device_id, history_data_set, start_time, end_time, cycle_split_duration_minutes
        )

    def _known(self, mode: CycleDetectionMode) -> CycleDetectionMode:
        if mode not in self._detectors:
            raise ValueError(f"No detector for the {mode.value} mode")
        return mode
