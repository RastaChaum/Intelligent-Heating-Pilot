"""Find the rises of a room: anchored on a heating demand, followed to the target (#351).

Only the anchor reads control signals: the temperature alone cannot say when heating was asked
for, and the dead time is measured from that moment. A rise is anchored on:

- a setpoint step up, the room more than ``temp_delta_threshold`` below the new target (an IHP
  preheat drives the climate's target, so it is one too);
- the heating mode back on after a recorded off (window closed, safety cutoff over);
- heating resumed after ``RISE_ANCHOR_MIN_IDLE_MINUTES`` without heating, the room more than
  ``REGULATION_MAX_START_GAP_C`` below its target, so TPI flapping and regulation pulses (#345)
  do not count.

A temperature rise with no demand behind it (sun, shower) is therefore not a rise. From its
anchor a rise is followed until the room holds its target, the demand is interrupted (setpoint
lowered, mode off), the horizon or the end of the data.

A load shedding is frequent and short: VTherm stops heating, and often lowers its target, for a
few minutes. One that ends within ``RISE_MAX_BRIDGED_SHEDDING_MINUTES`` is bridged: the rise goes
on and the shedding is recorded, so the fit can leave it out of the heating time. A longer one
ends the rise where it started, as disturbed. The end of a shedding is never an anchor.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from ..constants import (
    DEFAULT_TEMP_DELTA_THRESHOLD,
    REGULATION_MAX_START_GAP_C,
    RISE_ANCHOR_MIN_IDLE_MINUTES,
    RISE_HORIZON_MINUTES,
    RISE_MAX_BRIDGED_SHEDDING_MINUTES,
    RISE_TARGET_HOLD_MINUTES,
    TEMP_FLOAT_TOLERANCE_C,
)
from ..value_objects.heating_rise import AnchorKind, RiseEnd, RiseSegment
from ..value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from .heating_state import is_heating_active, is_load_shedding, is_mode_on

Reading = tuple[datetime, float]


def float_readings(measurements: list[HistoricalMeasurement]) -> list[Reading]:
    """(time, value) pairs sorted by time; values that are not numbers are dropped."""
    readings: list[Reading] = []
    for measurement in measurements:
        if isinstance(measurement.value, bool):
            continue
        try:
            readings.append((measurement.timestamp, float(measurement.value)))
        except (TypeError, ValueError):
            continue
    return sorted(readings, key=lambda reading: reading[0])


@dataclass
class _ControlState:
    """What the climate says at a point in time; None until first recorded."""

    mode_on: bool | None = None
    active: bool | None = None
    idle_since: datetime | None = None
    target: float | None = None
    indoor: float | None = None
    shedding_since: datetime | None = None

    def snapshot(self) -> _ControlState:
        """A copy, to compare the state before and after a timestamp's records."""
        return _ControlState(
            self.mode_on,
            self.active,
            self.idle_since,
            self.target,
            self.indoor,
            self.shedding_since,
        )

    def apply_heating_state(self, measurement: HistoricalMeasurement) -> None:
        """Record a heating state, and since when heating has been idle."""
        active = is_heating_active(measurement)
        if active:
            self.idle_since = None
        elif self.active is not False:
            self.idle_since = measurement.timestamp
        self.mode_on = is_mode_on(measurement)
        self.active = active
        if not is_load_shedding(measurement):
            self.shedding_since = None
        elif self.shedding_since is None:
            self.shedding_since = measurement.timestamp

    @property
    def gap(self) -> float | None:
        """How far the room is below its target."""
        if self.target is None or self.indoor is None:
            return None
        return self.target - self.indoor


@dataclass
class _OpenRise:
    """A rise being followed."""

    anchor_time: datetime
    anchor_kind: AnchorKind
    target: float
    sheddings: list[tuple[datetime, datetime]] = field(default_factory=list)

    def close(self, end_time: datetime, reason: RiseEnd) -> RiseSegment:
        """The segment of this rise, ended at end_time."""
        return RiseSegment(
            self.anchor_time,
            self.anchor_kind,
            end_time,
            reason,
            self.target,
            tuple(self.sheddings),
        )


class RiseSegmenter:
    """Cuts a climate history into rises, each anchored on the start of a heating demand."""

    def __init__(self, temp_delta_threshold: float = DEFAULT_TEMP_DELTA_THRESHOLD) -> None:
        """Initialize the segmenter.

        Args:
            temp_delta_threshold: How far below its target the room must be for a setpoint
                step to be a demand, and how close to it the room has reached its target.
        """
        self._threshold = temp_delta_threshold
        self._horizon = timedelta(minutes=RISE_HORIZON_MINUTES)
        self._hold = timedelta(minutes=RISE_TARGET_HOLD_MINUTES)
        self._min_idle = timedelta(minutes=RISE_ANCHOR_MIN_IDLE_MINUTES)
        self._max_shedding = timedelta(minutes=RISE_MAX_BRIDGED_SHEDDING_MINUTES)

    def segments(
        self, history: HistoricalDataSet, start_time: datetime, end_time: datetime
    ) -> list[RiseSegment]:
        """The rises anchored between start_time and end_time.

        Args:
            history: Climate history with heating states, targets and indoor temperatures.
            start_time: Earliest anchor.
            end_time: End of the data; a rise still followed then ends there.

        Returns:
            The segments in time order.
        """
        states = sorted(
            history.data.get(HistoricalDataKey.HEATING_STATE, []), key=lambda m: m.timestamp
        )
        targets = float_readings(history.data.get(HistoricalDataKey.TARGET_TEMP, []))
        indoors = float_readings(history.data.get(HistoricalDataKey.INDOOR_TEMP, []))
        indoor_times = [time for time, _ in indoors]
        events = self._events_by_time(states, targets, indoors)

        state = _ControlState()
        open_rise: _OpenRise | None = None
        segments: list[RiseSegment] = []
        for time in sorted(events):
            if time > end_time:
                break
            previous = state.snapshot()
            indoor_updated = self._apply(state, events[time])
            if open_rise is not None and time >= open_rise.anchor_time + self._horizon:
                segments.append(
                    open_rise.close(open_rise.anchor_time + self._horizon, RiseEnd.HORIZON)
                )
                open_rise = None
            if open_rise is not None:
                closed = self._follow(
                    open_rise, previous, state, indoor_updated, indoors, indoor_times, time
                )
                if closed is not None:
                    segments.append(closed)
                    open_rise = None
                continue
            if time >= start_time and previous.shedding_since is None:
                kind = self._anchor_kind(previous, state, time)
                if kind is not None and state.target is not None:
                    open_rise = _OpenRise(time, kind, state.target)
        if open_rise is not None:
            segments.append(self._close_at_data_end(open_rise, state, end_time))
        return segments

    @staticmethod
    def _events_by_time(
        states: list[HistoricalMeasurement], targets: list[Reading], indoors: list[Reading]
    ) -> dict[datetime, list[tuple[HistoricalDataKey, object]]]:
        """Every record grouped by timestamp, so a timestamp's records apply together."""
        events: dict[datetime, list[tuple[HistoricalDataKey, object]]] = {}
        for measurement in states:
            events.setdefault(measurement.timestamp, []).append(
                (HistoricalDataKey.HEATING_STATE, measurement)
            )
        for time, value in targets:
            events.setdefault(time, []).append((HistoricalDataKey.TARGET_TEMP, value))
        for time, value in indoors:
            events.setdefault(time, []).append((HistoricalDataKey.INDOOR_TEMP, value))
        return events

    @staticmethod
    def _apply(state: _ControlState, records: list[tuple[HistoricalDataKey, object]]) -> bool:
        """Apply a timestamp's records; True if one of them is an indoor reading."""
        indoor_updated = False
        for key, value in records:
            if key is HistoricalDataKey.HEATING_STATE and isinstance(value, HistoricalMeasurement):
                state.apply_heating_state(value)
            elif key is HistoricalDataKey.TARGET_TEMP and isinstance(value, float):
                state.target = value
            elif key is HistoricalDataKey.INDOOR_TEMP and isinstance(value, float):
                state.indoor = value
                indoor_updated = True
        return indoor_updated

    def _anchor_kind(
        self, previous: _ControlState, state: _ControlState, time: datetime
    ) -> AnchorKind | None:
        """The control event that starts a heating demand at this timestamp, if any."""
        gap = state.gap
        if not state.mode_on or gap is None or state.shedding_since is not None:
            return None
        is_demand = gap > self._threshold + TEMP_FLOAT_TOLERANCE_C
        if (
            is_demand
            and previous.target is not None
            and state.target is not None
            and state.target > previous.target + TEMP_FLOAT_TOLERANCE_C
        ):
            return AnchorKind.SETPOINT_STEP_UP
        if is_demand and previous.mode_on is False:
            return AnchorKind.HEATING_MODE_ON
        if (
            state.active
            and previous.active is False
            and previous.idle_since is not None
            and time - previous.idle_since >= self._min_idle
            and gap > REGULATION_MAX_START_GAP_C + TEMP_FLOAT_TOLERANCE_C
        ):
            return AnchorKind.HEATING_RESUMED
        return None

    def _follow(
        self,
        open_rise: _OpenRise,
        previous: _ControlState,
        state: _ControlState,
        indoor_updated: bool,
        indoors: list[Reading],
        indoor_times: list[datetime],
        time: datetime,
    ) -> RiseSegment | None:
        """Follow a rise through a timestamp; its segment if it ends there.

        While a load shedding lasts, its target drop and mode change do not end the rise.
        """
        if state.shedding_since is not None:
            if time - state.shedding_since > self._max_shedding:
                return open_rise.close(state.shedding_since, RiseEnd.LOAD_SHEDDING)
            return None
        if previous.shedding_since is not None:
            open_rise.sheddings.append((previous.shedding_since, time))
        ended = self._end_reason(open_rise, state, indoor_updated, indoors, indoor_times, time)
        return open_rise.close(time, ended) if ended is not None else None

    def _end_reason(
        self,
        open_rise: _OpenRise,
        state: _ControlState,
        indoor_updated: bool,
        indoors: list[Reading],
        indoor_times: list[datetime],
        time: datetime,
    ) -> RiseEnd | None:
        """Why the rise ends at this timestamp, if it does; raises its target on a step up."""
        if state.mode_on is False:
            return RiseEnd.MODE_OFF
        if state.target is not None:
            if state.target < open_rise.target - TEMP_FLOAT_TOLERANCE_C:
                return RiseEnd.SETPOINT_LOWERED
            open_rise.target = max(open_rise.target, state.target)
        if indoor_updated and self._holds_target(open_rise.target, indoors, indoor_times, time):
            return RiseEnd.TARGET_REACHED
        return None

    def _holds_target(
        self, target: float, indoors: list[Reading], indoor_times: list[datetime], time: datetime
    ) -> bool:
        """Whether the reading at time reached the target and no reading falls back soon after.

        A single high outlier is followed by a lower reading within the hold delay, so it does
        not end the rise.
        """
        reached = target - self._threshold - TEMP_FLOAT_TOLERANCE_C
        first = bisect.bisect_left(indoor_times, time)
        last = bisect.bisect_right(indoor_times, time + self._hold)
        return all(value >= reached for _, value in indoors[first:last])

    def _close_at_data_end(
        self, open_rise: _OpenRise, state: _ControlState, end_time: datetime
    ) -> RiseSegment:
        """Close a rise still followed when the data ends: at its horizon if that comes first.

        A load shedding still going on at the end is bridged only if it is already short enough
        to be; otherwise the rise ends where it started.
        """
        shedding = state.shedding_since
        if shedding is not None and end_time - shedding > self._max_shedding:
            return open_rise.close(shedding, RiseEnd.LOAD_SHEDDING)
        horizon = open_rise.anchor_time + self._horizon
        if horizon <= end_time:
            return open_rise.close(horizon, RiseEnd.HORIZON)
        return open_rise.close(end_time, RiseEnd.DATA_END)
