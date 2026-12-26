"""Home Assistant window history adapter (#332).

Versatile Thermostat publishes the open windows it detects, with a sensor or from a temperature
drop, as its own binary sensor, which the recorder keeps whatever the thermostat then does. Other
climate entities have no such sensor: nothing is known of their windows.
"""

from __future__ import annotations

import logging
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.helpers import entity_registry as er

from ...domain.interfaces.historical_data_adapter_interface import IHistoricalDataAdapter
from ...domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..recorder_queue import RecorderAccessQueue

_LOGGER = logging.getLogger(__name__)

VTHERM_PLATFORM = "versatile_thermostat"
BINARY_SENSOR_DOMAIN = "binary_sensor"
WINDOW_UNIQUE_ID_SUFFIX = "_window_state"


def find_window_sensor(hass: HomeAssistant, climate_entity_id: str) -> str | None:
    """Return the window binary sensor of a Versatile Thermostat, if it has an enabled one.

    Args:
        hass: Home Assistant instance.
        climate_entity_id: The climate entity.

    Returns:
        The entity ID of the sensor, None for any other climate or without window detection.
    """
    registry = er.async_get(hass)
    climate = registry.async_get(climate_entity_id)
    if climate is None or climate.platform != VTHERM_PLATFORM or climate.config_entry_id is None:
        return None
    for entry in er.async_entries_for_config_entry(registry, climate.config_entry_id):
        if (
            entry.domain == BINARY_SENSOR_DOMAIN
            and entry.disabled_by is None
            and entry.unique_id.endswith(WINDOW_UNIQUE_ID_SUFFIX)
        ):
            return entry.entity_id
    return None


class HAWindowHistoryReader(IHistoricalDataAdapter):
    """Reads when the windows of a room were open, as far as its thermostat tells.

    The windows are optional: a failed query yields no window history rather than failing the
    extraction of the period.
    """

    def __init__(self, hass: HomeAssistant, recorder_queue: RecorderAccessQueue) -> None:
        """Initialize the reader.

        Args:
            hass: Home Assistant instance.
            recorder_queue: Shared FIFO queue to serialize recorder access.
        """
        self._hass = hass
        self._recorder_queue = recorder_queue

    async def fetch_historical_data(
        self,
        entity_id: str,
        data_key: HistoricalDataKey,
        start_time: datetime,
        end_time: datetime,
    ) -> HistoricalDataSet:
        """Fetch when the windows were open.

        The sensor is looked up at each call: the thermostat may load after IHP.

        Args:
            entity_id: The climate entity.
            data_key: Only WINDOW_OPEN is answered.
            start_time: Start of the period.
            end_time: End of the period.

        Returns:
            The WINDOW_OPEN measurements, possibly none.
        """
        if data_key is not HistoricalDataKey.WINDOW_OPEN:
            return HistoricalDataSet(data={})
        sensor = find_window_sensor(self._hass, entity_id)
        if sensor is None:
            return HistoricalDataSet(data={})
        try:
            measurements = await self._read(sensor, start_time, end_time)
        except Exception as exc:  # noqa: BLE001
            _LOGGER.warning("Window history unavailable for %s: %s", sensor, exc)
            return HistoricalDataSet(data={})
        return HistoricalDataSet(data={data_key: measurements} if measurements else {})

    async def fetch_all_historical_data(
        self, entity_id: str, start_time: datetime, end_time: datetime
    ) -> HistoricalDataSet:
        """Fetch the window history, the only key of this adapter."""
        return await self.fetch_historical_data(
            entity_id, HistoricalDataKey.WINDOW_OPEN, start_time, end_time
        )

    async def _read(
        self, sensor: str, start_time: datetime, end_time: datetime
    ) -> list[HistoricalMeasurement]:
        from homeassistant.components.recorder import get_instance, history

        query = partial(
            history.get_significant_states,
            self._hass,
            start_time,
            end_time,
            entity_ids=[sensor],
            no_attributes=True,
        )
        async with self._recorder_queue.lock:
            states = await get_instance(self._hass).async_add_executor_job(query)
        # An unavailable sensor says nothing: it is left out, and the last known state holds
        return [
            HistoricalMeasurement(
                timestamp=state.last_updated,
                value=state.state == STATE_ON,
                attributes={},
                entity_id=sensor,
            )
            for state in states.get(sensor, [])
            if not isinstance(state, dict) and state.state in (STATE_ON, STATE_OFF)
        ]
