"""Identify heating rises from the temperature response of the room (#351).

Three stages: anchor on the start of the heating demand, follow the temperature to the target
(``RiseSegmenter``), fit dead time and slope on the whole rise (``fit_rise``). Every reading
contributes, so one outlier or a coarse sensor no longer drops a cycle.
"""

from __future__ import annotations

import asyncio
import bisect
import logging
from dataclasses import replace
from datetime import datetime

from ..constants import DEFAULT_TEMP_DELTA_THRESHOLD
from ..interfaces.cycle_identifier_interface import ICycleIdentifier
from ..value_objects.heating_rise import HeatingRise, RiseEnd, RiseSegment, RiseVerdict
from ..value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from .foreign_heat import foreign_heat_onset
from .heating_state import has_disturbance_preset, is_load_shedding
from .rise_fit import fit_rise, resample_hold
from .rise_learnability import fit_verdict, flag_implausible_slopes
from .rise_segmenter import Reading, RiseSegmenter, float_readings

_LOGGER = logging.getLogger(__name__)

# Rises fitted between two yields to the event loop
_RISES_PER_YIELD = 5


class RiseIdentificationService(ICycleIdentifier):
    """Anchors, follows and fits the rises of a room."""

    def __init__(self, temp_delta_threshold: float = DEFAULT_TEMP_DELTA_THRESHOLD) -> None:
        """Initialize the service.

        Args:
            temp_delta_threshold: How far below its target the room must be for a demand, and
                how close to it the room has reached its target (the device setting).
        """
        self._segmenter = RiseSegmenter(temp_delta_threshold)

    async def identify_rises(
        self,
        device_id: str,
        history_data_set: HistoricalDataSet,
        start_time: datetime,
        end_time: datetime,
        reference_slope: float | None = None,
    ) -> list[HeatingRise]:
        """Identify the rises anchored within a time range (see ``ICycleIdentifier``)."""
        _LOGGER.debug(
            "Identifying heating rises of %s from %s to %s", device_id, start_time, end_time
        )
        segments = self._segmenter.segments(history_data_set, start_time, end_time)
        indoors = float_readings(history_data_set.data.get(HistoricalDataKey.INDOOR_TEMP, []))
        indoor_times = [time for time, _ in indoors]
        states = history_data_set.data.get(HistoricalDataKey.HEATING_STATE, [])
        rises: list[HeatingRise] = []
        for index, segment in enumerate(segments):
            if index and index % _RISES_PER_YIELD == 0:
                await asyncio.sleep(0)
            rises.append(self._identify(device_id, segment, indoors, indoor_times, states))
        _LOGGER.debug("Identified %d heating rises of %s", len(rises), device_id)
        return flag_implausible_slopes(rises, reference_slope)

    @staticmethod
    def _identify(
        device_id: str,
        segment: RiseSegment,
        indoors: list[Reading],
        indoor_times: list[datetime],
        states: list[HistoricalMeasurement],
    ) -> HeatingRise:
        """Fit one segment and give it its verdict."""
        segment = _without_foreign_heat(segment, indoors, indoor_times)
        values = resample_hold(
            indoors, segment.anchor_time, segment.end_time, skipped=segment.sheddings
        )
        fit = fit_rise(values) if values else None
        after_anchor = bisect.bisect_right(indoor_times, segment.anchor_time)
        up_to_end = bisect.bisect_right(indoor_times, segment.end_time)
        disturbed = any(_disturbs(segment, state) for state in states)
        verdict = RiseVerdict.DISTURBED if disturbed else fit_verdict(fit, up_to_end - after_anchor)
        return HeatingRise(
            device_id=device_id,
            segment=segment,
            start_temp=values[0] if values else None,
            end_temp=indoors[up_to_end - 1][1] if up_to_end else None,
            readings=up_to_end - after_anchor,
            fit=fit,
            disturbed=disturbed,
            verdict=verdict,
        )


def _without_foreign_heat(
    segment: RiseSegment, indoors: list[Reading], indoor_times: list[datetime]
) -> RiseSegment:
    """The segment, ended where heat the heater cannot explain starts, if any (#310)."""
    first = bisect.bisect_left(indoor_times, segment.anchor_time)
    last = bisect.bisect_right(indoor_times, segment.end_time)
    onset = foreign_heat_onset(indoors[first:last])
    if onset is None:
        return segment
    return replace(segment, end_time=onset, end_reason=RiseEnd.FOREIGN_HEAT)


def _disturbs(segment: RiseSegment, state: HistoricalMeasurement) -> bool:
    """Whether a heating state record disturbs the rise.

    Safety mode always does. A load shedding does unless it was bridged: a long one ends the
    rise where it started, so its first record, at the end of the rise, disturbs it.
    """
    if not segment.anchor_time <= state.timestamp <= segment.end_time:
        return False
    if not has_disturbance_preset(state):
        return False
    return not (
        is_load_shedding(state)
        and any(start <= state.timestamp < end for start, end in segment.sheddings)
    )
