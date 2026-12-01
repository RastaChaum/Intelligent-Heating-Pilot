"""Preheat arrival store interface (#301)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from ..value_objects.preheat_arrival import ArrivalObservation, PreheatOutcome


class IPreheatArrivalStore(ABC):
    """Contract for persisting the arrival measurements of one IHP instance.

    The observation in progress and the measured preheats must survive a restart and a reload:
    the confidence is built over weeks.
    """

    @abstractmethod
    async def load_observation(self) -> ArrivalObservation | None:
        """Return the observation in progress, or None when there is none or it is unreadable."""

    @abstractmethod
    async def save_observation(self, observation: ArrivalObservation) -> None:
        """Store the observation in progress, replacing any earlier one.

        Args:
            observation: The observation to keep.
        """

    @abstractmethod
    async def clear_observation(self) -> None:
        """Remove the observation in progress, if any."""

    @abstractmethod
    async def load_outcomes(self) -> tuple[PreheatOutcome, ...]:
        """Return the measured preheats, oldest slot first; unreadable ones are skipped."""

    @abstractmethod
    async def add_outcome(self, outcome: PreheatOutcome, keep_after: datetime) -> None:
        """Store a measured preheat and forget those whose slot is older than a limit.

        Args:
            outcome: The measured preheat.
            keep_after: Preheats whose slot is before this time are removed.
        """

    @abstractmethod
    async def clear_outcomes(self) -> None:
        """Forget every measured preheat."""
