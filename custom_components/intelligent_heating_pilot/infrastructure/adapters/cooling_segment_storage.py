"""Home Assistant storage adapter for the cooling segments of a room (#332)."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant

from ...domain.interfaces.cooling_segment_store_interface import ICoolingSegmentStore
from ...domain.value_objects.cooling import CoolingSample, CoolingSegment, CoolingSegmentEnd
from .base_ha_storage import BaseHAStorageAdapter

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "intelligent_heating_pilot_cooling_segments"
SEGMENTS_FIELD = "segments"


class HACoolingSegmentStorage(BaseHAStorageAdapter[dict[str, Any]], ICoolingSegmentStore):
    """Persists the cooling segments of one IHP instance."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the storage.

        Args:
            hass: Home Assistant instance.
            entry_id: Config entry id that scopes the stored file.
        """
        super().__init__(hass=hass, entry_id=entry_id, storage_key=STORAGE_KEY)

    def _get_default_data(self) -> dict[str, Any]:
        """Return the empty storage."""
        return {SEGMENTS_FIELD: []}

    async def load(self) -> tuple[CoolingSegment, ...]:
        """Return the stored segments, oldest first; unreadable ones are skipped."""
        await self._ensure_loaded()
        segments = []
        for raw in self._data.get(SEGMENTS_FIELD) or []:
            try:
                segments.append(self._segment_from(raw))
            except (KeyError, TypeError, ValueError):
                _LOGGER.warning("Ignoring an unreadable cooling segment: %s", raw)
        return tuple(sorted(segments, key=lambda segment: segment.start_time))

    async def replace(self, segments: tuple[CoolingSegment, ...]) -> None:
        """Store these segments instead of the stored ones."""
        await self._ensure_loaded()
        previous = self._data
        self._data = {SEGMENTS_FIELD: [self._segment_to(segment) for segment in segments]}
        try:
            await self._save_data()
        except Exception:
            # What is in memory must stay what is stored, so that a retry saves it again
            self._data = previous
            raise

    def _segment_to(self, segment: CoolingSegment) -> dict[str, Any]:
        return {
            "start_time": self._serialize_datetime(segment.start_time),
            "start_temp": segment.start_temp,
            "duration_minutes": round(segment.duration_minutes, 1),
            "end_reason": segment.end_reason.value,
            "samples": [
                [
                    sample.minutes,
                    sample.indoor_temp,
                    round(sample.avg_outdoor_temp, 2)
                    if sample.avg_outdoor_temp is not None
                    else None,
                ]
                for sample in segment.samples
            ],
        }

    def _segment_from(self, raw: dict[str, Any]) -> CoolingSegment:
        return CoolingSegment(
            start_time=self._parse_datetime(raw["start_time"]),
            start_temp=float(raw["start_temp"]),
            duration_minutes=float(raw["duration_minutes"]),
            end_reason=CoolingSegmentEnd(raw["end_reason"]),
            samples=tuple(
                CoolingSample(
                    int(minutes), float(indoor), float(outdoor) if outdoor is not None else None
                )
                for minutes, indoor, outdoor in raw["samples"]
            ),
        )
