"""Reconcile the cycles just read from the recorder with the stored ones (#352).

A stored cycle is replaced only if its whole history was read again. The others are kept:

- the Recorder purged their history, in full or in part, and nothing can bring them back;
- they run over the edge of the period read, which cuts them. Read alone, a day starts with
  the tail of the cycle that ran over midnight; storing that tail would teach a wrong slope.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

from ..value_objects.heating import HeatingCycle
from ..value_objects.historical_data import HistoricalDataKey, HistoricalDataSet
from .cycle_exclusion_policy import exclusion_key

# A cycle cannot be detected before each of these has a first reading
_CYCLE_KEYS = (
    HistoricalDataKey.INDOOR_TEMP,
    HistoricalDataKey.TARGET_TEMP,
    HistoricalDataKey.HEATING_STATE,
)


@dataclass(frozen=True)
class HistoryCoverage:
    """Span whose history was read in full.

    Attributes:
        since: From when every reading that cycles need is known.
        until: End of the period read.
    """

    since: datetime
    until: datetime

    def contains(self, cycle: HeatingCycle) -> bool:
        """Whether the whole cycle lies in the span, whatever its clock."""
        return exclusion_key(self.since) <= exclusion_key(cycle.start_time) and exclusion_key(
            cycle.end_time
        ) <= exclusion_key(self.until)


@dataclass(frozen=True)
class CycleReconciliation:
    """Changes to make to the stored cycles.

    Attributes:
        outdated: Stored cycles to remove, their history having been read again.
        new: Cycles to store.
    """

    outdated: tuple[HeatingCycle, ...]
    new: tuple[HeatingCycle, ...]


def history_coverage(history: HistoricalDataSet, until: datetime) -> HistoryCoverage | None:
    """Return the span a history covers, or None if it lacks what cycles are detected from.

    The Recorder gives the state at the start of the period when it still has it. A first
    reading later than that start therefore means the beginning was purged.

    Args:
        history: The history read for a period.
        until: End of that period.
    """
    first_readings = [
        min(exclusion_key(measurement.timestamp) for measurement in history.data[key])
        for key in _CYCLE_KEYS
        if history.data.get(key)
    ]
    if len(first_readings) < len(_CYCLE_KEYS):
        return None
    return HistoryCoverage(since=max(first_readings), until=until)


def _overlap(first: HeatingCycle, second: HeatingCycle) -> bool:
    """Whether both cycles start together or share some time, whatever their clocks."""
    first_start, second_start = exclusion_key(first.start_time), exclusion_key(second.start_time)
    if first_start == second_start:
        return True
    return second_start < exclusion_key(first.end_time) and first_start < exclusion_key(
        second.end_time
    )


def reconcile_cycles(
    found: Iterable[HeatingCycle], stored: Iterable[HeatingCycle], coverage: HistoryCoverage
) -> CycleReconciliation:
    """Tell which stored cycles the cycles found replace, and which of these to store.

    Args:
        found: Cycles just extracted.
        stored: Cycles already stored.
        coverage: The span whose history was read in full.

    Returns:
        The stored cycles to remove, and the cycles found that overlap no cycle kept.
    """
    outdated: list[HeatingCycle] = []
    kept: list[HeatingCycle] = []
    for cycle in stored:
        (outdated if coverage.contains(cycle) else kept).append(cycle)
    new = [cycle for cycle in found if not any(_overlap(other, cycle) for other in kept)]
    return CycleReconciliation(outdated=tuple(outdated), new=tuple(new))
