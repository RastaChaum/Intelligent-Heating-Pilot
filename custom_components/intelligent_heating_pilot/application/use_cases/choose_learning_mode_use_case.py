"""Choose the cycle detection mode a device learns from (#351).

The cycles, slopes and dead time learned so far came from the former mode, so they are learned
again from the recorder with the new one. The measured preheat arrivals are kept: each records
the mode it was driven under, and they are what compares the modes.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from ...domain.interfaces.learning_mode_store_interface import ILearningModeStore
from ...domain.services.switchable_cycle_detector import SwitchableCycleDetector
from ...domain.value_objects.cycle_detection_mode import CycleDetectionMode

_LOGGER = logging.getLogger(__name__)


class ChooseLearningModeUseCase:
    """Restore and change the mode a device learns its cycles with."""

    def __init__(
        self,
        device_id: str,
        detector: SwitchableCycleDetector,
        store: ILearningModeStore,
        relearn: Callable[[], Awaitable[None]],
    ) -> None:
        """Initialize the use case.

        Args:
            device_id: Device the choice belongs to, for the logs.
            detector: The detector learning extracts its cycles with.
            store: Keeps the choice across restarts and learning resets.
            relearn: Clears the cycles, slopes and dead time learned so far, not the arrivals
                nor the exclusions, and learns them again from the recorder.
        """
        self._device_id = device_id
        self._detector = detector
        self._store = store
        self._relearn = relearn

    @property
    def mode(self) -> CycleDetectionMode:
        """The mode the device learns from."""
        return self._detector.mode

    async def restore(self) -> CycleDetectionMode:
        """Select the mode chosen before a restart; the current one when none is stored."""
        stored = await self._store.load()
        if stored is not None and stored in self._detector.detectors:
            self._detector.select(stored)
        _LOGGER.debug("%s learns from the %s mode", self._device_id, self.mode.value)
        return self.mode

    async def choose(self, mode: CycleDetectionMode) -> bool:
        """Learn from another mode, from the history the recorder still has.

        Args:
            mode: The mode to learn from.

        Returns:
            True if the mode changed; False if the device already learned from it.

        Raises:
            ValueError: If the mode cannot be detected on this device.
        """
        if mode not in self._detector.detectors:
            raise ValueError(f"Unknown cycle detection mode: {mode.value}")
        if mode is self.mode:
            return False
        await self._store.save(mode)
        self._detector.select(mode)
        _LOGGER.info("%s now learns from the %s mode; learning again", self._device_id, mode.value)
        await self._relearn()
        return True
