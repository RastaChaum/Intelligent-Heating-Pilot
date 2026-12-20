"""Context of a heating cycle recorded with it, whatever detected it (#351)."""

from __future__ import annotations

from datetime import datetime

from ..value_objects.historical_data import HistoricalDataKey, HistoricalMeasurement


def average_outdoor_temp(
    data: dict[HistoricalDataKey, list[HistoricalMeasurement]],
    start_time: datetime,
    end_time: datetime,
) -> float | None:
    """Return the time-weighted average outdoor temperature over a cycle window.

    Outdoor readings are a step function: each value holds until the next one.
    The value in force at ``start_time`` is the last reading at or before it.

    Args:
        data: Historical measurements by key; uses OUTDOOR_TEMP only.
        start_time: Start of the window.
        end_time: End of the window.

    Returns:
        Average temperature in °C, or None if no reading covers the window.
    """
    readings = sorted(
        (m.timestamp, float(m.value))
        for m in data.get(HistoricalDataKey.OUTDOOR_TEMP, [])
        if isinstance(m.value, int | float) and not isinstance(m.value, bool)
    )
    current: float | None = None
    segment_start = start_time
    weighted_sum = 0.0
    covered_seconds = 0.0
    for timestamp, value in readings:
        if timestamp >= end_time:
            break
        if timestamp > start_time and current is not None:
            seconds = (timestamp - segment_start).total_seconds()
            weighted_sum += current * seconds
            covered_seconds += seconds
        current = value
        segment_start = max(timestamp, start_time)
    if current is not None:
        seconds = (end_time - segment_start).total_seconds()
        weighted_sum += current * seconds
        covered_seconds += seconds
    return weighted_sum / covered_seconds if covered_seconds > 0 else None
