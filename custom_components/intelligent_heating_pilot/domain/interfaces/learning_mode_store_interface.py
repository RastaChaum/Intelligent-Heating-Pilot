"""Learning mode store interface (#351)."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..value_objects.cycle_detection_mode import CycleDetectionMode


class ILearningModeStore(ABC):
    """Contract for persisting the cycle detection mode a device learns from.

    The mode is a learning choice, like the cycle exclusions: it must survive a restart and a
    learning reset, and is kept apart from the configuration.
    """

    @abstractmethod
    async def load(self) -> CycleDetectionMode | None:
        """Return the chosen mode, or None when none was chosen or it is no longer known."""

    @abstractmethod
    async def save(self, mode: CycleDetectionMode) -> None:
        """Store the chosen mode.

        Args:
            mode: The mode the device learns from from now on.
        """
