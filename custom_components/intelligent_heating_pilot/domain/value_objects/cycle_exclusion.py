"""Value objects for the exclusion of a heating cycle from learning (#329)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum


class CycleExclusionReason(Enum):
    """Why a cycle was excluded from learning.

    The reason matters after the exclusion was made: a cycle excluded because it was stored
    in an older format is learned from again once it is stored in the current format, while
    a cycle the user found disturbed stays excluded however often it is re-extracted.
    """

    USER = "user"
    OUTDATED_FORMAT = "outdated_format"


@dataclass(frozen=True)
class CycleExclusion:
    """One cycle the user does not want IHP to learn from.

    A cycle is identified by its start time: cycles are re-extracted from the recorder and
    rewritten, so nothing else about them is stable.

    Attributes:
        start_time: Start of the excluded cycle, timezone-aware.
        reason: Why the cycle was excluded.
    """

    start_time: datetime
    reason: CycleExclusionReason = CycleExclusionReason.USER

    def __post_init__(self) -> None:
        """Validate the exclusion.

        Raises:
            ValueError: If the start time carries no timezone.
        """
        if self.start_time.tzinfo is None:
            raise ValueError("A cycle exclusion start time must carry a timezone")
