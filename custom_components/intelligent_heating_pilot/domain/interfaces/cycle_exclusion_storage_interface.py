"""Interface for the storage of cycles excluded from learning (#329)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from datetime import datetime

from ..value_objects.cycle_exclusion import CycleExclusion


class ICycleExclusionStorage(ABC):
    """Contract for keeping the cycles a user excluded from learning.

    Exclusions are stored apart from the cycles: the cycles are re-extracted from the
    recorder and rewritten, and an exclusion must outlive that.
    """

    @abstractmethod
    async def get_exclusions(self, device_id: str) -> tuple[CycleExclusion, ...]:
        """Return the exclusions of a device.

        Args:
            device_id: The device identifier.

        Returns:
            The stored exclusions, in no particular order.
        """

    @abstractmethod
    async def add_exclusions(self, device_id: str, exclusions: Iterable[CycleExclusion]) -> int:
        """Store exclusions, replacing any earlier one for the same cycle.

        Args:
            device_id: The device identifier.
            exclusions: The exclusions to keep.

        Returns:
            How many exclusions were added or changed.
        """

    @abstractmethod
    async def remove_exclusions(self, device_id: str, start_times: Iterable[datetime]) -> int:
        """Remove the exclusions of the cycles starting at the given times.

        Args:
            device_id: The device identifier.
            start_times: Start times of the cycles to learn from again, timezone-aware.

        Returns:
            How many exclusions were removed.
        """

    @abstractmethod
    async def prune_exclusions(self, device_id: str, before: datetime) -> int:
        """Remove the exclusions of cycles that started before a moment.

        Such cycles have left the retention window: their exclusions can no longer match
        a stored cycle.

        Args:
            device_id: The device identifier.
            before: Timezone-aware moment; exclusions of earlier cycles are removed.

        Returns:
            How many exclusions were removed.
        """
