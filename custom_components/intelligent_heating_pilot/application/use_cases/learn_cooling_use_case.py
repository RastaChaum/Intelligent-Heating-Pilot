"""Learn how a room cools from the history read for its heating cycles (#332)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta

from ...domain.interfaces.cooling_segment_store_interface import ICoolingSegmentStore
from ...domain.interfaces.sun_reader_interface import ISunReader
from ...domain.services.cooling_segment_detector import CoolingSegmentDetector
from ...domain.services.thermal_model_service import ThermalModelService
from ...domain.value_objects.cooling import CoolingModel, CoolingReport, CoolingSegment
from ...domain.value_objects.historical_data import HistoricalDataSet

_LOGGER = logging.getLogger(__name__)


def merge_segments(
    stored: Iterable[CoolingSegment], found: Iterable[CoolingSegment]
) -> tuple[CoolingSegment, ...]:
    """Merge segments, keeping the longest of those that start together.

    A period read up to its edge cuts the segment running over it: reading that period again,
    alone, must not shorten a night already known in full.

    Args:
        stored: The stored segments.
        found: The segments just detected; one replaces a stored one of the same length.

    Returns:
        The segments to keep, oldest first.
    """
    merged = {segment.start_time: segment for segment in stored}
    for segment in found:
        known = merged.get(segment.start_time)
        if known is None or len(segment.samples) >= len(known.samples):
            merged[segment.start_time] = segment
    return tuple(merged[start] for start in sorted(merged))


class LearnCoolingUseCase:
    """Keeps the cooling segments of a room and the model learned from them."""

    def __init__(
        self,
        device_id: str,
        store: ICoolingSegmentStore,
        sun_reader: ISunReader,
        now: Callable[[], datetime],
        retention_days: Callable[[], int],
        on_learned: Callable[[], None],
        detector: CoolingSegmentDetector | None = None,
        thermal_model: ThermalModelService | None = None,
    ) -> None:
        """Initialize the use case.

        Args:
            device_id: The device, for the logs.
            store: Persists the segments.
            sun_reader: Tells the daylight hours.
            now: Current time, timezone-aware.
            retention_days: How many days segments are kept, as currently configured.
            on_learned: Called when what the sensor shows changed.
            detector: Finds the segments.
            thermal_model: Fits the model.
        """
        self._device_id = device_id
        self._store = store
        self._sun_reader = sun_reader
        self._now = now
        self._retention_days = retention_days
        self._on_learned = on_learned
        self._detector = detector or CoolingSegmentDetector()
        self._thermal_model = thermal_model or ThermalModelService()
        self._report = self._thermal_model.report(0, None)
        # Several periods of a device can be extracted at once
        self._lock = asyncio.Lock()

    @property
    def report(self) -> CoolingReport:
        """What the room learned so far, for the sensor."""
        return self._report

    @property
    def model(self) -> CoolingModel | None:
        """The learned model, None until enough segments."""
        return self._report.model

    async def restore(self) -> None:
        """Learn from the stored segments, after a restart."""
        async with self._lock:
            self._learn(self._within_retention(await self._store.load()))

    async def learn_from_history(
        self, history: HistoricalDataSet, start_time: datetime, end_time: datetime
    ) -> None:
        """Store the cooling segments of a period and learn again from all of them.

        Args:
            history: The history read for the period.
            start_time: Start of the period.
            end_time: End of the period, possibly in the future for today.

        Raises:
            Exception: Whatever the store or the sun reader raises.
        """
        until = min(end_time, self._now())
        if until <= start_time:
            return
        daylight = await self._sun_reader.get_daylight_periods(start_time, until)
        found = self._detector.detect(history, daylight, until)
        _LOGGER.debug(
            "Cooling of device=%s from %s to %s: %d segments, %d stops left out",
            self._device_id,
            start_time,
            until,
            len(found.segments),
            len(found.rejections),
        )
        async with self._lock:
            stored = await self._store.load()
            kept = self._within_retention(merge_segments(stored, found.segments))
            if kept != stored:
                await self._store.replace(kept)
            self._learn(kept)

    async def reset(self) -> None:
        """Forget every segment and the model."""
        async with self._lock:
            await self._store.replace(())
            self._learn(())

    def _within_retention(self, segments: Iterable[CoolingSegment]) -> tuple[CoolingSegment, ...]:
        oldest = self._now() - timedelta(days=self._retention_days())
        return tuple(segment for segment in segments if segment.start_time >= oldest)

    def _learn(self, segments: tuple[CoolingSegment, ...]) -> None:
        """Fit the model again and announce it if it changed."""
        model = self._thermal_model.learn(segments)
        report = self._thermal_model.report(len(segments), model)
        if report == self._report:
            return
        if model is not None and self._report.model is None:
            _LOGGER.info(
                "Learned how the room of device=%s cools from %d nights, up to %d minutes",
                self._device_id,
                model.segments_count,
                model.max_minutes,
            )
        self._report = report
        self._on_learned()
