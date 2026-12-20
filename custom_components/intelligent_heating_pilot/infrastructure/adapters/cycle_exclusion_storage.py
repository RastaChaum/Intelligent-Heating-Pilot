"""Home Assistant storage adapter for the cycles excluded from learning (#329).

Kept in its own Store, apart from the cycles: the cycle store is rewritten by every
extraction and cleared by a learning reset, and an exclusion must outlive both.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant

from ...domain.interfaces.cycle_exclusion_storage_interface import ICycleExclusionStorage
from ...domain.services.cycle_exclusion_policy import exclusion_key, index_exclusions
from ...domain.value_objects.cycle_exclusion import CycleExclusion, CycleExclusionReason
from .base_ha_storage import BaseHAStorageAdapter

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "intelligent_heating_pilot_cycle_exclusions"


class HACycleExclusionStorage(BaseHAStorageAdapter[dict[str, Any]], ICycleExclusionStorage):
    """Persists the cycles excluded from learning, per device of one IHP instance."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the storage.

        Args:
            hass: Home Assistant instance.
            entry_id: Config entry id that scopes the stored file.
        """
        super().__init__(hass=hass, entry_id=entry_id, storage_key=STORAGE_KEY)

    def _get_default_data(self) -> dict[str, Any]:
        """Return the empty storage: no exclusion for any device."""
        return {}

    async def get_exclusions(self, device_id: str) -> tuple[CycleExclusion, ...]:
        """Return the readable exclusions of a device; unreadable ones are skipped."""
        await self._ensure_loaded()
        exclusions: list[CycleExclusion] = []
        for raw in self._data.get(device_id, []):
            try:
                exclusions.append(self._deserialize(raw))
            except (KeyError, TypeError, ValueError):
                _LOGGER.warning("Ignoring an unreadable cycle exclusion: %s", raw)
        return tuple(exclusions)

    async def add_exclusions(self, device_id: str, exclusions: Iterable[CycleExclusion]) -> int:
        """Store exclusions, replacing any earlier one for the same cycle."""
        current = index_exclusions(await self.get_exclusions(device_id))
        changed = 0
        for exclusion in exclusions:
            key = exclusion_key(exclusion.start_time)
            if current.get(key) != CycleExclusion(key, exclusion.reason):
                current[key] = CycleExclusion(key, exclusion.reason)
                changed += 1
        if changed:
            await self._write(device_id, current.values())
        return changed

    async def remove_exclusions(self, device_id: str, start_times: Iterable[datetime]) -> int:
        """Remove the exclusions of the cycles starting at the given times."""
        current = index_exclusions(await self.get_exclusions(device_id))
        removed = 0
        for start_time in start_times:
            if current.pop(exclusion_key(start_time), None) is not None:
                removed += 1
        if removed:
            await self._write(device_id, current.values())
        return removed

    async def prune_exclusions(self, device_id: str, before: datetime) -> int:
        """Remove the exclusions of cycles that started before a moment."""
        current = await self.get_exclusions(device_id)
        kept = [e for e in current if e.start_time >= exclusion_key(before)]
        removed = len(current) - len(kept)
        if removed:
            await self._write(device_id, kept)
            _LOGGER.debug("Pruned %d cycle exclusions of device %s", removed, device_id)
        return removed

    async def _write(self, device_id: str, exclusions: Iterable[CycleExclusion]) -> None:
        ordered = sorted(exclusions, key=lambda exclusion: exclusion.start_time)
        self._data[device_id] = [self._serialize(exclusion) for exclusion in ordered]
        await self._save_data()
        _LOGGER.debug("Stored %d cycle exclusions for device %s", len(ordered), device_id)

    def _serialize(self, exclusion: CycleExclusion) -> dict[str, str]:
        return {
            "start_time": self._serialize_datetime(exclusion.start_time),
            "reason": exclusion.reason.value,
        }

    def _deserialize(self, raw: dict[str, Any]) -> CycleExclusion:
        return CycleExclusion(
            start_time=self._parse_datetime(raw["start_time"]),
            reason=CycleExclusionReason(raw.get("reason", CycleExclusionReason.USER.value)),
        )
