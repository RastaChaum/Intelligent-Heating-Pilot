"""Keep only the extracted cycles that no stored cycle already covers (#352).

A cycle that runs over midnight is cut at the first day read. When a single day is read
again, the tail of the previous day's cycle therefore comes out as a cycle of its own,
starting at midnight without its dead time. Storing it would teach a wrong slope, although
the whole cycle is already stored.
"""

from __future__ import annotations

from collections.abc import Iterable

from ..value_objects.heating import HeatingCycle
from .cycle_exclusion_policy import exclusion_key


def _covers(stored: HeatingCycle, cycle: HeatingCycle) -> bool:
    """Whether both cycles start together or share some time, whatever their clocks."""
    stored_start, cycle_start = exclusion_key(stored.start_time), exclusion_key(cycle.start_time)
    if stored_start == cycle_start:
        return True
    return cycle_start < exclusion_key(stored.end_time) and stored_start < exclusion_key(
        cycle.end_time
    )


def cycles_not_stored(
    cycles: Iterable[HeatingCycle], stored: Iterable[HeatingCycle]
) -> list[HeatingCycle]:
    """Return the cycles that overlap no stored cycle.

    Args:
        cycles: Cycles just extracted.
        stored: Cycles already stored, which win over an extracted one.

    Returns:
        The cycles worth storing, in their original order.
    """
    known = list(stored)
    return [cycle for cycle in cycles if not any(_covers(other, cycle) for other in known)]
