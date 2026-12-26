"""Cooling segment store interface (#332)."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..value_objects.cooling import CoolingSegment


class ICoolingSegmentStore(ABC):
    """Contract for persisting the cooling segments of one IHP instance.

    They are kept longer than the recorder history they come from.
    """

    @abstractmethod
    async def load(self) -> tuple[CoolingSegment, ...]:
        """Return the stored segments, oldest first; unreadable ones are skipped."""

    @abstractmethod
    async def replace(self, segments: tuple[CoolingSegment, ...]) -> None:
        """Store these segments instead of the stored ones.

        Args:
            segments: The segments to keep.
        """
