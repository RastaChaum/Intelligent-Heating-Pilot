"""Find the periods a room cools freely in its recorded history (#332).

Works from what any climate entity records. A thermostat that publishes ``hvac_action`` says
when it heats; for one that does not, only a mode off or a setpoint well below the room proves
that the heater is stopped.
"""

from __future__ import annotations

import logging
from bisect import bisect_right
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from ..constants import (
    COOLING_MAX_REGAIN_C,
    COOLING_MIN_SETPOINT_DROP_C,
    COOLING_SAMPLE_MINUTES,
    SAFETY_PRESET,
    TEMP_FLOAT_TOLERANCE_C,
)
from ..value_objects.cooling import (
    CoolingDetection,
    CoolingRejection,
    CoolingSample,
    CoolingSegment,
    CoolingSegmentEnd,
)
from ..value_objects.daylight_period import DaylightPeriod
from ..value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from .cycle_exclusion_policy import exclusion_key as as_utc
from .heating_state import HEATING_MODES, preset_of

_LOGGER = logging.getLogger(__name__)

SECONDS_PER_MINUTE = 60.0
_STOPPED_ACTIONS = frozenset({"idle", "off"})
_HEATING_ACTIONS = frozenset({"heating", "preheating"})
_MODE_OFF = "off"


class _Heater(Enum):
    """What a climate record says of the heater."""

    HEATING = "heating"  # or possibly heating, when the thermostat does not say
    STOPPED = "stopped"
    OTHER = "other"  # cooling, drying, ventilating, or in safety: not a free-cooling room


@dataclass(frozen=True)
class _Reading:
    """Room temperature and heater at a climate record."""

    time: datetime
    temp: float
    heater: _Heater


class _HeldSeries:
    """A recorded series, whose values hold until the next one."""

    def __init__(self, points: Iterable[tuple[datetime, float]]) -> None:
        ordered = sorted(points)
        self._times = [time for time, _ in ordered]
        self._values = [value for _, value in ordered]

    def at(self, time: datetime) -> float | None:
        """Value held at a time, None before the first one."""
        index = bisect_right(self._times, time)
        return self._values[index - 1] if index else None

    def average(self, start: datetime, end: datetime) -> float | None:
        """Time-weighted average over a period, None if the series starts after it."""
        value = self.at(start)
        if value is None:
            return None
        total, since = 0.0, start
        for index in range(bisect_right(self._times, start), bisect_right(self._times, end)):
            total += value * (self._times[index] - since).total_seconds()
            value, since = self._values[index], self._times[index]
        total += value * (end - since).total_seconds()
        return total / (end - start).total_seconds()

    def first_at_or_after(self, start: datetime, wanted: float) -> datetime | None:
        """When the series first has a value from a time on, None if it never does."""
        if self.at(start) == wanted:
            return start
        for index in range(bisect_right(self._times, start), len(self._times)):
            if self._values[index] == wanted:
                return self._times[index]
        return None


class CoolingSegmentDetector:
    """Detects the cooling segments of a room. Stateless."""

    def detect(
        self,
        history: HistoricalDataSet,
        daylight: Sequence[DaylightPeriod],
        until: datetime,
    ) -> CoolingDetection:
        """Find the periods a room cooled freely in the dark.

        A heater already stopped at the first record stopped at an unknown time, so nothing is
        learned until it has heated again.

        Args:
            history: The recorded history of the climate, the outdoor source and the window.
            daylight: Daylight periods over that history; empty if the sun position is unknown.
            until: End of what is recorded: a value is not held into the future.

        Returns:
            The segments to learn from, and why the other stops are not.
        """
        end = as_utc(until)
        readings = [r for r in _readings(history) if r.time < end]
        outdoor = _HeldSeries(_numbers(history, HistoricalDataKey.OUTDOOR_TEMP))
        window = _HeldSeries(
            (as_utc(m.timestamp), float(bool(m.value)))
            for m in history.data.get(HistoricalDataKey.WINDOW_OPEN, [])
        )
        segments: list[CoolingSegment] = []
        rejections: list[CoolingRejection] = []
        for run, run_end, reason in _stops(readings, end):
            found = _segment(run, run_end, reason, daylight, window, outdoor)
            if isinstance(found, CoolingSegment):
                segments.append(found)
                _LOGGER.debug(
                    "Cooling segment from %s for %.0f min, ended by %s",
                    found.start_time,
                    found.duration_minutes,
                    found.end_reason.value,
                )
            else:
                rejections.append(found)
                _LOGGER.debug("Heater stopped at %s not learned: %s", run[0].time, found.value)
        return CoolingDetection(segments=tuple(segments), rejections=tuple(rejections))


def _numbers(
    history: HistoricalDataSet, key: HistoricalDataKey
) -> Iterable[tuple[datetime, float]]:
    """The numeric values of a series, on the UTC clock."""
    for measurement in history.data.get(key, []):
        if isinstance(measurement.value, int | float) and not isinstance(measurement.value, bool):
            yield as_utc(measurement.timestamp), float(measurement.value)


def _readings(history: HistoricalDataSet) -> list[_Reading]:
    """The climate records in time order, with what each says of the heater."""
    targets = _HeldSeries(_numbers(history, HistoricalDataKey.TARGET_TEMP))
    readings = []
    for record in history.data.get(HistoricalDataKey.INDOOR_TEMP, []):
        if not isinstance(record.value, int | float) or isinstance(record.value, bool):
            continue
        time, temp = as_utc(record.timestamp), float(record.value)
        readings.append(_Reading(time, temp, _heater(record, temp, targets.at(time))))
    return sorted(readings, key=lambda reading: reading.time)


def _attribute(record: HistoricalMeasurement, name: str) -> str | None:
    value = (record.attributes or {}).get(name)
    return value.lower() if isinstance(value, str) and value else None


def _heater(record: HistoricalMeasurement, temp: float, target: float | None) -> _Heater:
    """What a climate record says of the heater, whatever the thermostat publishes."""
    mode, action = _attribute(record, "hvac_mode"), _attribute(record, "hvac_action")
    if preset_of(record) == SAFETY_PRESET:
        return _Heater.OTHER
    if mode == _MODE_OFF:
        return _Heater.STOPPED
    if mode is not None and mode not in HEATING_MODES:
        return _Heater.OTHER
    if action is not None:
        if action in _STOPPED_ACTIONS:
            return _Heater.STOPPED
        return _Heater.HEATING if action in _HEATING_ACTIONS else _Heater.OTHER
    if target is not None and (
        temp - target >= COOLING_MIN_SETPOINT_DROP_C - TEMP_FLOAT_TOLERANCE_C
    ):
        return _Heater.STOPPED
    return _Heater.HEATING


def _stops(
    readings: Sequence[_Reading], until: datetime
) -> Iterable[tuple[list[_Reading], datetime, CoolingSegmentEnd]]:
    """The readings of each stop that follows a heating, with when and why it ended."""
    run: list[_Reading] = []
    previous: _Heater | None = None
    for reading in readings:
        if reading.heater is _Heater.STOPPED:
            if run or previous is _Heater.HEATING:
                run.append(reading)
        elif run:
            heating = reading.heater is _Heater.HEATING
            yield (
                run,
                reading.time,
                CoolingSegmentEnd.HEATING_RESUMED
                if heating
                else CoolingSegmentEnd.NOT_FREE_COOLING,
            )
            run = []
        previous = reading.heater
    if run:
        yield run, until, CoolingSegmentEnd.DATA_END


def _segment(
    run: Sequence[_Reading],
    end: datetime,
    reason: CoolingSegmentEnd,
    daylight: Sequence[DaylightPeriod],
    window: _HeldSeries,
    outdoor: _HeldSeries,
) -> CoolingSegment | CoolingRejection:
    """The segment a stop gives, cut at the first thing that disturbs it, or why it gives none."""
    start = run[0].time
    if any(as_utc(day.sunrise) <= start < as_utc(day.sunset) for day in daylight):
        return CoolingRejection.DAYLIGHT
    opened = window.first_at_or_after(start, 1.0)
    if opened == start:
        return CoolingRejection.WINDOW_OPEN
    cuts = [(end, reason)]
    if opened is not None:
        cuts.append((opened, CoolingSegmentEnd.WINDOW_OPEN))
    cuts += [
        (as_utc(d.sunrise), CoolingSegmentEnd.SUNRISE)
        for d in daylight
        if as_utc(d.sunrise) > start
    ]
    end, reason = min(cuts, key=lambda cut: cut[0])
    regain = _lowest_before_regain([r for r in run if r.time <= end])
    if regain is not None:
        end, reason = regain, CoolingSegmentEnd.OTHER_HEAT_SOURCE

    indoor = _HeldSeries((reading.time, reading.temp) for reading in run)
    samples = tuple(_samples(start, end, indoor, outdoor))
    if not samples:
        return CoolingRejection.TOO_SHORT
    return CoolingSegment(
        start_time=start,
        start_temp=run[0].temp,
        duration_minutes=round((end - start).total_seconds() / SECONDS_PER_MINUTE, 1),
        end_reason=reason,
        samples=samples,
    )


def _lowest_before_regain(run: Sequence[_Reading]) -> datetime | None:
    """When the room was last at its lowest before something else warmed it, if anything did.

    A rise before the room dropped below its start temperature is the after-heat of the
    emitter, which belongs to how the room cools.
    """
    start_temp, lowest = run[0].temp, run[0]
    for reading in run:
        if reading.temp <= lowest.temp:
            lowest = reading
        elif (
            lowest.temp < start_temp
            and reading.temp - lowest.temp >= COOLING_MAX_REGAIN_C - TEMP_FLOAT_TOLERANCE_C
        ):
            return lowest.time
    return None


def _samples(
    start: datetime, end: datetime, indoor: _HeldSeries, outdoor: _HeldSeries
) -> Iterable[CoolingSample]:
    """The temperatures at the fixed durations a segment reached."""
    for minutes in COOLING_SAMPLE_MINUTES:
        time = start + timedelta(minutes=minutes)
        temp = indoor.at(time)
        if time > end or temp is None:
            return
        average = outdoor.average(start, time)
        yield CoolingSample(minutes, temp, round(average, 2) if average is not None else None)
