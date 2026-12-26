"""Rule applying the user's exclusions to heating cycles (#329).

Cycles come from two places with different clocks: freshly extracted cycles carry naive UTC
datetimes from the recorder, stored ones are timezone-aware. Exclusions are matched on the
start time brought to UTC, so the same cycle matches whichever way it was loaded.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime

from ..value_objects import HeatingCycle
from ..value_objects.cycle_exclusion import CycleExclusion, CycleExclusionReason
from .cycle_record_format import is_outdated_cycle_record


def exclusion_key(start_time: datetime) -> datetime:
    """Return the key a cycle start time is matched on: the same instant, in UTC.

    Args:
        start_time: Naive (read as UTC) or aware datetime.

    Returns:
        The aware UTC datetime of the same instant.
    """
    if start_time.tzinfo is None:
        return start_time.replace(tzinfo=UTC)
    return start_time.astimezone(UTC)


def exclusion_applies(exclusion: CycleExclusion, cycle: HeatingCycle) -> bool:
    """Tell whether an exclusion still applies to the cycle it was made for.

    An exclusion made because the cycle was stored in an older format lapses once the cycle
    is stored in the current format: the reason for excluding it is gone. Any other
    exclusion is the user's judgement of what happened in the room, and always applies.

    Args:
        exclusion: The stored exclusion.
        cycle: The cycle starting at the exclusion's start time.

    Returns:
        True if the cycle must be left out of learning.
    """
    if exclusion.reason is CycleExclusionReason.KEPT:
        return False
    if exclusion.reason is CycleExclusionReason.OUTDATED_FORMAT:
        return is_outdated_cycle_record(cycle)
    return True


def index_exclusions(exclusions: Iterable[CycleExclusion]) -> dict[datetime, CycleExclusion]:
    """Index exclusions by the key of the cycle they were made for.

    Args:
        exclusions: Stored exclusions.

    Returns:
        Mapping of exclusion key to exclusion; a later exclusion of the same cycle wins.
    """
    return {exclusion_key(exclusion.start_time): exclusion for exclusion in exclusions}


def apply_exclusions(
    cycles: Iterable[HeatingCycle], exclusions: Iterable[CycleExclusion]
) -> list[HeatingCycle]:
    """Mark the cycles the user excluded, so that learning leaves them out.

    Cycles are marked rather than dropped: an hour whose cycles were all excluded must be
    rejected and fall back to the global slope, as an hour whose cycles were all disturbed
    is, instead of keeping a slope learned before.

    Args:
        cycles: Heating cycles, in any order.
        exclusions: The device's stored exclusions.

    Returns:
        The same cycles, in the same order, with ``excluded`` set where an exclusion
        applies and ``warming_kept`` where the user keeps the cycle, cleared elsewhere.
    """
    index = index_exclusions(exclusions)
    marked: list[HeatingCycle] = []
    for cycle in cycles:
        exclusion = index.get(exclusion_key(cycle.start_time))
        excluded = exclusion is not None and exclusion_applies(exclusion, cycle)
        kept = exclusion is not None and exclusion.reason is CycleExclusionReason.KEPT
        if (cycle.excluded, cycle.warming_kept) != (excluded, kept):
            cycle = replace(cycle, excluded=excluded, warming_kept=kept)
        marked.append(cycle)
    return marked
