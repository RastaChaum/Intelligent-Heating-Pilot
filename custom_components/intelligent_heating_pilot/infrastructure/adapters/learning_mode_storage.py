"""Home Assistant storage adapter for the learning mode of a device (#351).

Kept in its own store file, apart from the learned data, so a learning reset keeps the choice.
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant

from ...domain.interfaces.learning_mode_store_interface import ILearningModeStore
from ...domain.value_objects.cycle_detection_mode import CycleDetectionMode
from .base_ha_storage import BaseHAStorageAdapter

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "intelligent_heating_pilot_learning_mode"
MODE_FIELD = "mode"


class HALearningModeStorage(BaseHAStorageAdapter[dict[str, Any]], ILearningModeStore):
    """Persists the cycle detection mode one IHP instance learns from."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the storage.

        Args:
            hass: Home Assistant instance.
            entry_id: Config entry id that scopes the stored file.
        """
        super().__init__(hass=hass, entry_id=entry_id, storage_key=STORAGE_KEY)

    def _get_default_data(self) -> dict[str, Any]:
        """Return the empty storage: no mode chosen."""
        return {MODE_FIELD: None}

    async def load(self) -> CycleDetectionMode | None:
        """Return the chosen mode; None when none was chosen or it is no longer known."""
        await self._ensure_loaded()
        raw = self._data.get(MODE_FIELD)
        if raw is None:
            return None
        try:
            return CycleDetectionMode(raw)
        except ValueError:
            _LOGGER.warning("Ignoring an unknown learning mode: %s", raw)
            return None

    async def save(self, mode: CycleDetectionMode) -> None:
        """Store the chosen mode.

        Args:
            mode: The mode the device learns from from now on.
        """
        await self._ensure_loaded()
        self._data[MODE_FIELD] = mode.value
        await self._save_data()
