"""Where a rise starts being warmed by something else than its heater (#310).

A shower or an oven warms a room far faster than its heater was doing just before. The rise is
cut there, so that only the part the heater made is fitted. The pace is compared with the one
the rise set itself: a fast heater, fast from its first step, is not cut. Heat that arrives
before a pace is set, or as gradually as the sun, is not seen here; the implausible slope
check remains for it.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta

from ..constants import (
    FOREIGN_HEAT_MIN_PACE_GAIN_C,
    FOREIGN_HEAT_MIN_RISE_C,
    FOREIGN_HEAT_PACE_RATIO,
    FOREIGN_HEAT_WINDOW_MINUTES,
    RISE_TARGET_HOLD_MINUTES,
    TEMP_FLOAT_TOLERANCE_C,
)

Reading = tuple[datetime, float]


def foreign_heat_onset(readings: Sequence[Reading]) -> datetime | None:
    """The last reading before a jump the pace of the rise cannot explain.

    Args:
        readings: (time, °C) pairs of one rise, sorted by time.

    Returns:
        The time to cut the rise at, or None when it has no such jump.
    """
    window = timedelta(minutes=FOREIGN_HEAT_WINDOW_MINUTES)
    for index, (time, value) in enumerate(readings):
        gain = _held_peak(readings[index:], time + window) - value
        if gain < FOREIGN_HEAT_MIN_RISE_C - TEMP_FLOAT_TOLERANCE_C:
            continue
        pace = _pace(readings[: index + 1])
        if pace is not None and gain / _hours(window) >= FOREIGN_HEAT_PACE_RATIO * pace:
            return time
    return None


def _held_peak(readings: Sequence[Reading], until: datetime) -> float:
    """The highest temperature reached up to ``until`` and not fallen from right after.

    One outlier is followed by a lower reading within the hold delay, so it never counts.
    """
    hold = timedelta(minutes=RISE_TARGET_HOLD_MINUTES)
    peak = readings[0][1]
    for index, (time, _) in enumerate(readings):
        if time > until:
            break
        held = min(value for when, value in readings[index:] if when <= time + hold)
        peak = max(peak, held)
    return peak


def _pace(readings: Sequence[Reading]) -> float | None:
    """The warming in °C/h from the first reading above the lowest to the last one.

    Measured from the first step up, so the dead time does not dilute it. None until the rise
    has gained enough to tell a pace from one sensor step.
    """
    lowest = min(range(len(readings)), key=lambda index: readings[index][1])
    floor = readings[lowest][1]
    first = next((r for r in readings[lowest:] if r[1] > floor), None)
    if first is None:
        return None
    last = readings[-1]
    gain = last[1] - first[1]
    if gain < FOREIGN_HEAT_MIN_PACE_GAIN_C - TEMP_FLOAT_TOLERANCE_C:
        return None
    return gain / _hours(last[0] - first[0])


def _hours(duration: timedelta) -> float:
    return duration.total_seconds() / 3600.0
