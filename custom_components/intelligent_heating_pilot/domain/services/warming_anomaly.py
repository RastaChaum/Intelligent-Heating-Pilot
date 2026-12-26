"""Cycles warmed by something else than the heater, found among the others of the room (#310).

A shower or an oven warms a room far faster than its heater ever does. How fast is too fast
depends on the room, so no speed is fixed here: the fastest quarter of an hour of a cycle is
compared with those of the room's other cycles, with a robust limit (median and median absolute
deviation) that the anomalies themselves hardly move.

Heat as gradual as the sun is not seen. When most cycles of a room are inflated, that is what
is usual for it: the user excludes them by hand, and they no longer count.
"""

from __future__ import annotations

import bisect
import statistics
from collections.abc import Iterable, Sequence
from dataclasses import replace
from datetime import datetime, timedelta

from ..constants import (
    MAD_TO_STANDARD_DEVIATION,
    RISE_TARGET_HOLD_MINUTES,
    TEMP_FLOAT_TOLERANCE_C,
    WARMING_ANOMALY_DEVIATIONS,
    WARMING_ANOMALY_MIN_REFERENCES,
    WARMING_ANOMALY_MIN_STEPS,
    WARMING_PEAK_WINDOW_MINUTES,
)
from ..value_objects.heating import HeatingCycle
from ..value_objects.heating_rise import WarmingPeak
from .learning_cycle_filter import is_learnable_cycle

Reading = tuple[datetime, float]


def warming_peak(readings: Sequence[Reading], start: datetime, end: datetime) -> WarmingPeak | None:
    """The fastest warming of a room between two times.

    A sensor reports when its value changes, so each reading holds until the next one. One
    outlier reading is ignored.

    Args:
        readings: (time, °C) pairs of the room, sorted by time.
        start: Start of the rise; the reading held then counts.
        end: End of the rise.

    Returns:
        The peak, or None if the room never warmed.
    """
    times = [time for time, _ in readings]
    first = max(bisect.bisect_right(times, start) - 1, 0)
    rise = _without_outliers(readings[first : bisect.bisect_right(times, end)])
    if len(rise) < 2:
        return None
    window = timedelta(minutes=WARMING_PEAK_WINDOW_MINUTES)
    gain, oldest = 0.0, 0
    for index, (time, value) in enumerate(rise):
        # The reading held at the start of the window is the last one at or before it
        while oldest + 1 <= index and rise[oldest + 1][0] <= time - window:
            oldest += 1
        gain = max(gain, value - min(held for _, held in rise[oldest : index + 1]))
    if gain <= TEMP_FLOAT_TOLERANCE_C:
        return None
    steps = [abs(after[1] - before[1]) for before, after in zip(rise, rise[1:], strict=False)]
    return WarmingPeak(
        gain=gain, sensor_step=min(step for step in steps if step > TEMP_FLOAT_TOLERANCE_C)
    )


def warming_limit(cycles: Iterable[HeatingCycle]) -> float | None:
    """The gain, in °C within the peak window, above which a cycle of the room is abnormal.

    Args:
        cycles: Cycles of the room; those that are not learned from do not count.

    Returns:
        The limit, or None when too few cycles tell what is usual.
    """
    peaks = [
        cycle.warming_peak
        for cycle in cycles
        if cycle.warming_peak is not None
        and is_learnable_cycle(replace(cycle, abnormal_warming=False))
    ]
    if len(peaks) < WARMING_ANOMALY_MIN_REFERENCES:
        return None
    gains = [peak.gain for peak in peaks]
    usual = statistics.median(gains)
    deviation = MAD_TO_STANDARD_DEVIATION * statistics.median(abs(g - usual) for g in gains)
    rounding = WARMING_ANOMALY_MIN_STEPS * statistics.median(peak.sensor_step for peak in peaks)
    return usual + max(WARMING_ANOMALY_DEVIATIONS * deviation, rounding)


def mark_abnormal_warming(
    cycles: Sequence[HeatingCycle], references: Sequence[HeatingCycle] | None = None
) -> list[HeatingCycle]:
    """Mark the cycles that warmed far faster than the others of the room.

    Args:
        cycles: Cycles to mark, with the user's decisions already applied: a cycle the user
            keeps is never marked.
        references: Cycles telling what is usual for the room; ``cycles`` by default.

    Returns:
        The same cycles, in the same order, with ``abnormal_warming`` set or cleared.
    """
    limit = warming_limit(cycles if references is None else references)
    return [_marked(cycle, limit) for cycle in cycles]


def can_be_kept(cycle: HeatingCycle) -> bool:
    """Whether the user can learn from an abnormally warmed cycle anyway.

    Only when its warming is all that rules it out: a rise that cannot be fitted, for one,
    has no slope to learn.
    """
    return cycle.abnormal_warming and is_learnable_cycle(replace(cycle, abnormal_warming=False))


def _marked(cycle: HeatingCycle, limit: float | None) -> HeatingCycle:
    peak = cycle.warming_peak
    abnormal = (
        limit is not None
        and peak is not None
        and not cycle.warming_kept
        and peak.gain > limit + TEMP_FLOAT_TOLERANCE_C
    )
    if cycle.abnormal_warming == abnormal:
        return cycle
    return replace(cycle, abnormal_warming=abnormal)


def _without_outliers(readings: Sequence[Reading]) -> list[Reading]:
    """The readings without the ones that jump away from both neighbors and come straight back."""
    hold = timedelta(minutes=RISE_TARGET_HOLD_MINUTES)
    kept = list(readings[:1])
    for reading, after in zip(readings[1:], readings[2:], strict=False):
        from_before, from_after = reading[1] - kept[-1][1], reading[1] - after[1]
        if from_before * from_after > 0 and after[0] - reading[0] < hold:
            continue
        kept.append(reading)
    return [*kept, *readings[1:][-1:]]
