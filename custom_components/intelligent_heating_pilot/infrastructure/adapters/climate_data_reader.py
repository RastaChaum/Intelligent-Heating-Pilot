"""Home Assistant climate data reader adapter.

Unified adapter combining real-time state reading and historical data access
for VTherm climate entities. Merges the former ClimateDataAdapter (historical)
and HAClimateDataReader (real-time) into a single cohesive adapter.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.core import Event, EventStateChangedData, callback
from homeassistant.helpers.event import async_track_state_change_event

from ...domain.interfaces.climate_data_reader_interface import IClimateDataReader
from ...domain.interfaces.historical_data_adapter_interface import IHistoricalDataAdapter
from ...domain.services.arrival_measurement import climate_reports_disturbance
from ...domain.value_objects import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from ...domain.value_objects.climate_snapshot import ClimateSnapshot
from ...domain.value_objects.entity_attribute_mapping import AttributeConcept
from ..climate_attributes import get_climate_attribute
from .entity_attribute_mapper_registry import EntityAttributeMapperRegistry

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from ..recorder_queue import RecorderAccessQueue

_LOGGER = logging.getLogger(__name__)

# Mapping from HistoricalDataKey to the corresponding domain concept
DATA_KEY_TO_CONCEPT: dict[HistoricalDataKey, AttributeConcept] = {
    HistoricalDataKey.INDOOR_TEMP: AttributeConcept.CURRENT_TEMPERATURE,
    HistoricalDataKey.TARGET_TEMP: AttributeConcept.TARGET_TEMPERATURE,
    HistoricalDataKey.HEATING_STATE: AttributeConcept.HVAC_ACTION,
    HistoricalDataKey.INDOOR_HUMIDITY: AttributeConcept.INDOOR_HUMIDITY,
    HistoricalDataKey.OUTDOOR_TEMP: AttributeConcept.OUTDOOR_TEMPERATURE,
    HistoricalDataKey.OUTDOOR_HUMIDITY: AttributeConcept.OUTDOOR_HUMIDITY,
    HistoricalDataKey.CLOUD_COVERAGE: AttributeConcept.CLOUD_COVERAGE,
}

# Attributes the heating cycle extraction reads on each historical record, kept when
# the Recorder states are trimmed to save memory. The preset is the only recorded trace
# of VTherm load shedding and safety mode (#255).
CYCLE_ATTRIBUTE_KEYS: tuple[str, ...] = ("hvac_action", "hvac_mode", "preset_mode")

# Attributes kept from each Recorder state: the cycle attributes, plus the values the
# attribute mappers extract.
_RECORDED_ATTRIBUTE_KEYS: tuple[str, ...] = (
    *CYCLE_ATTRIBUTE_KEYS,
    "current_temperature",
    "temperature",
    "target_temperature",
    "humidity",
)


# VTherm's requested-state attribute (what a user or scheduler asked for, not the visible state)
ATTR_REQUESTED_STATE = "requested_state"
_UNAVAILABLE_STATES = frozenset({"unavailable", "unknown"})


class HAClimateDataReader(IClimateDataReader, IHistoricalDataAdapter):
    """Unified adapter for VTherm climate data (real-time + historical).

    Combines the responsibilities of:
    - Real-time state reading (IClimateDataReader): entity_id, slope, heating_active
    - Historical data access (IHistoricalDataAdapter): fetch_historical_data

    Uses RecorderAccessQueue (MANDATORY) to serialize database access and prevent
    Home Assistant performance degradation when multiple IHP instances query
    historical data simultaneously.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        recorder_queue: RecorderAccessQueue,
        climate_entity_id: str,
    ) -> None:
        """Initialize the climate data reader.

        Args:
            hass: Home Assistant instance
            recorder_queue: Shared FIFO queue to serialize recorder access (MANDATORY)
            climate_entity_id: Climate entity ID
                (e.g., ``"climate.living_room_vtherm"``).
        """
        self._hass = hass
        self._recorder_queue = recorder_queue
        self._climate_entity_id = climate_entity_id
        self._mapper_registry = EntityAttributeMapperRegistry(hass)
        _LOGGER.debug(
            "Initialized HAClimateDataReader for %s with mandatory RecorderAccessQueue",
            climate_entity_id,
        )

    # ------------------------------------------------------------------
    # IClimateDataReader implementation (real-time state)
    # ------------------------------------------------------------------

    def get_climate_entity_id(self) -> str:
        """Return the climate entity ID."""
        return self._climate_entity_id

    def is_heating_active(self) -> bool:
        """Check if heating is currently active.

        Reads real-time state (does NOT use RecorderAccessQueue).

        Heating is active when:
        1. ``hvac_mode == "heat"``
        2. ``current_temperature < target_temperature``

        Returns:
            ``True`` when actively heating, ``False`` otherwise.
        """
        vtherm_state = self._hass.states.get(self._climate_entity_id)
        if not vtherm_state:
            return False

        hvac_mode = vtherm_state.state
        if hvac_mode != "heat":
            return False

        current_temp = get_climate_attribute(vtherm_state, "current_temperature")
        target_temp = get_climate_attribute(vtherm_state, "temperature")

        if current_temp is None or target_temp is None:
            return False

        try:
            return float(current_temp) < float(target_temp)
        except (ValueError, TypeError):
            return False

    def get_target_temperature(self) -> float | None:
        """Get the VTherm's current target temperature.

        Reads real-time state (does NOT use RecorderAccessQueue).

        Returns:
            Current target temperature in Celsius, or ``None`` if the VTherm
            entity is unavailable or its target temperature cannot be read.
        """
        vtherm_state = self._hass.states.get(self._climate_entity_id)
        if not vtherm_state:
            return None

        target_temp = get_climate_attribute(vtherm_state, "temperature")
        if target_temp is None:
            return None

        try:
            return float(target_temp)
        except (ValueError, TypeError):
            return None

    def get_measured_temperature(self) -> float | None:
        """Get the climate's ``current_temperature``, the raw sensor reading.

        Reads real-time state (does NOT use RecorderAccessQueue).

        Returns:
            The measured room temperature in Celsius, or ``None`` when the climate entity
            is unavailable or its reading is missing or not a number.
        """
        state = self._hass.states.get(self._climate_entity_id)
        if state is None or state.state in _UNAVAILABLE_STATES:
            return None
        return self._safe_float(get_climate_attribute(state, "current_temperature"))

    def read_climate_snapshot(self) -> ClimateSnapshot | None:
        """Read the climate's requested state now.

        Versatile Thermostat publishes the state that was *requested* (by a user or a
        scheduler) apart from the visible one, which safety, load shedding, window or presence
        handling can alter. Where that attribute exists it is used; any other climate falls
        back to the standard attributes.

        Returns:
            The snapshot, or ``None`` when the climate entity is unavailable.
        """
        state = self._hass.states.get(self._climate_entity_id)
        if state is None or state.state in _UNAVAILABLE_STATES:
            return None
        requested = get_climate_attribute(state, ATTR_REQUESTED_STATE)
        if isinstance(requested, dict):
            hvac_mode = str(requested.get("hvac_mode") or state.state)
            preset = requested.get("preset")
            temperature = self._safe_float(requested.get("target_temperature"))
        else:
            hvac_mode = state.state
            preset = state.attributes.get("preset_mode")
            temperature = self._safe_float(state.attributes.get("temperature"))
        return ClimateSnapshot(
            hvac_mode=hvac_mode,
            preset=str(preset) if preset is not None else None,
            temperature=temperature,
            available_presets=tuple(str(p) for p in state.attributes.get("preset_modes") or ()),
        )

    def is_heating_disturbed(self) -> bool:
        """Tell whether the climate shows load shedding, safety mode or an open window now.

        Reads the visible preset and HVAC mode, and VTherm's requested HVAC mode; the domain
        decides what they mean.

        Returns:
            ``True`` while a disturbance shows; ``False`` when the climate is unavailable.
        """
        state = self._hass.states.get(self._climate_entity_id)
        if state is None or state.state in _UNAVAILABLE_STATES:
            return False
        requested = get_climate_attribute(state, ATTR_REQUESTED_STATE)
        requested_mode = requested.get("hvac_mode") if isinstance(requested, dict) else None
        preset = state.attributes.get("preset_mode")
        return climate_reports_disturbance(
            visible_hvac_mode=state.state,
            visible_preset=str(preset) if preset is not None else None,
            requested_hvac_mode=str(requested_mode) if requested_mode is not None else None,
        )

    async def wait_for_state_change(self, timeout_seconds: float) -> bool:
        """Wait for the next state change of the VTherm entity.

        Listens to the VTherm's state change events; the listener is removed
        however the wait ends (change, timeout or cancellation).

        Args:
            timeout_seconds: Longest time to wait, in seconds.

        Returns:
            ``True`` when the VTherm state changed before the timeout,
            ``False`` when the timeout elapsed first.
        """
        changed = asyncio.Event()

        @callback
        def _on_state_change(_event: Event[EventStateChangedData]) -> None:
            changed.set()

        unsubscribe = async_track_state_change_event(
            self._hass, [self._climate_entity_id], _on_state_change
        )
        try:
            async with asyncio.timeout(timeout_seconds):
                await changed.wait()
        except TimeoutError:
            return False
        finally:
            unsubscribe()
        return True

    # ------------------------------------------------------------------
    # IHistoricalDataAdapter implementation (historical data)
    # ------------------------------------------------------------------

    async def fetch_historical_data(
        self,
        entity_id: str,
        data_key: HistoricalDataKey,
        start_time: datetime,
        end_time: datetime,
    ) -> HistoricalDataSet:
        """Fetch historical data for a climate entity.

        Uses flexible attribute mapping to extract the requested data
        from the entity's attributes, regardless of entity type.

        USES RecorderAccessQueue to serialize database access.

        Args:
            entity_id: The climate entity ID (e.g., "climate.living_room")
            data_key: The HistoricalDataKey to use (INDOOR_TEMP, TARGET_TEMP, HEATING_STATE)
            start_time: Start of historical period
            end_time: End of historical period

        Returns:
            HistoricalDataSet with extracted climate data

        Raises:
            ValueError: If entity_id is invalid or has missing required attributes
        """
        _LOGGER.debug(
            "Fetching climate history for %s (data_key: %s) from %s to %s",
            entity_id,
            data_key.value,
            start_time,
            end_time,
        )

        # Get mapper for this entity
        try:
            mapper = self._mapper_registry.get_mapper_for_entity(entity_id)
            _LOGGER.debug("Using mapper: %s", type(mapper).__name__)
        except ValueError as err:
            _LOGGER.warning(
                "Cannot fetch historical data for %s: %s. Entity may not exist or may not be configured.",
                entity_id,
                err,
            )
            raise

        # Map the data_key to a domain concept
        concept = DATA_KEY_TO_CONCEPT.get(data_key)
        if not concept:
            _LOGGER.debug(
                "No concept mapping for data_key %s, skipping",
                data_key.value,
            )
            return HistoricalDataSet(data={})

        # Check if mapper supports this concept before fetching history
        supported_concepts = mapper.get_supported_concepts()
        if concept not in supported_concepts:
            _LOGGER.debug(
                "Mapper %s does not support concept %s for data_key %s, skipping",
                type(mapper).__name__,
                concept.value,
                data_key.value,
            )
            return HistoricalDataSet(data={})

        # Get historical data from Home Assistant
        try:
            historical_records = await self._fetch_history(
                entity_id,
                start_time,
                end_time,
            )
        except asyncio.CancelledError:
            # Shutdown in progress: let the cancellation reach the extraction, which must
            # stop without treating the interrupted period as read
            _LOGGER.debug("History fetch cancelled (shutdown in progress) for %s", entity_id)
            raise
        except TimeoutError:
            # Timeout waiting for database - likely DB is shutdown
            _LOGGER.error("Timeout fetching history for %s (DB may be shutdown)", entity_id)
            raise ValueError(f"Cannot fetch history for entity {entity_id}") from None
        except Exception as exc:
            _LOGGER.error("Failed to fetch history for %s: %s", entity_id, exc)
            raise ValueError(f"Cannot fetch history for entity {entity_id}") from exc

        if not historical_records:
            _LOGGER.warning("No history found for %s", entity_id)
            return HistoricalDataSet(data={})

        measurements: list[HistoricalMeasurement] = []

        for record in historical_records:
            timestamp = self._parse_timestamp(record)
            attributes = record.get("attributes", {})
            entity_id_from_record = record.get("entity_id", entity_id)

            # Extract value using the flexible mapper
            try:
                value = mapper.extract_attribute_value(attributes, concept)
            except ValueError:
                _LOGGER.debug("Could not extract %s from attributes", concept.value)
                value = None

            # Add measurement if value was extracted
            if value is not None:
                # For float concepts, ensure we have a numeric value
                if concept in [
                    AttributeConcept.CURRENT_TEMPERATURE,
                    AttributeConcept.TARGET_TEMPERATURE,
                ]:
                    value = self._safe_float(value)
                    if value is None:
                        continue

                measurements.append(
                    HistoricalMeasurement(
                        timestamp=timestamp,
                        value=value,
                        attributes=self._with_hvac_mode_fallback(
                            attributes, record, entity_id_from_record
                        ),
                        entity_id=entity_id_from_record,
                    )
                )

        # Build result
        data: dict[HistoricalDataKey, list[HistoricalMeasurement]] = {}
        if measurements:
            data[data_key] = measurements

        _LOGGER.debug(
            "Extracted %d measurements for %s with key %s using %s",
            len(measurements),
            entity_id,
            data_key.value,
            type(mapper).__name__,
        )

        return HistoricalDataSet(data=data)

    async def fetch_all_historical_data(
        self,
        entity_id: str,
        start_time: datetime,
        end_time: datetime,
    ) -> HistoricalDataSet:
        """Fetch historical data for all supported keys in a single recorder query.

        Overrides the default implementation to fetch raw history ONCE and extract
        all supported HistoricalDataKey values from the single result, avoiding
        redundant recorder queries.

        Args:
            entity_id: The climate entity ID (e.g., "climate.living_room")
            start_time: Start of historical period
            end_time: End of historical period

        Returns:
            HistoricalDataSet with measurements for all supported data keys

        Raises:
            ValueError: If entity_id is invalid or history cannot be retrieved
        """
        _LOGGER.debug(
            "Fetching all climate history for %s from %s to %s (single recorder query)",
            entity_id,
            start_time,
            end_time,
        )

        # Get mapper for this entity
        try:
            mapper = self._mapper_registry.get_mapper_for_entity(entity_id)
            _LOGGER.debug("Using mapper: %s", type(mapper).__name__)
        except ValueError as err:
            _LOGGER.error("Cannot select mapper for %s: %s", entity_id, err)
            raise

        # Fetch raw history ONCE from the recorder
        try:
            historical_records = await self._fetch_history(entity_id, start_time, end_time)
        except asyncio.CancelledError:
            _LOGGER.debug("History fetch cancelled (shutdown in progress) for %s", entity_id)
            raise
        except TimeoutError:
            _LOGGER.error("Timeout fetching history for %s (DB may be shutdown)", entity_id)
            raise ValueError(f"Cannot fetch history for entity {entity_id}") from None
        except Exception as exc:
            _LOGGER.error("Failed to fetch history for %s: %s", entity_id, exc)
            raise ValueError(f"Cannot fetch history for entity {entity_id}") from exc

        if not historical_records:
            _LOGGER.debug("No history found for %s", entity_id)
            return HistoricalDataSet(data={})

        supported_concepts = mapper.get_supported_concepts()
        data: dict[HistoricalDataKey, list[HistoricalMeasurement]] = {}

        # Extract all supported data keys from the single set of records
        for data_key, concept in DATA_KEY_TO_CONCEPT.items():
            if concept not in supported_concepts:
                continue

            measurements: list[HistoricalMeasurement] = []
            for record in historical_records:
                timestamp = self._parse_timestamp(record)
                full_attributes = record.get("attributes", {})
                entity_id_from_record = record.get("entity_id", entity_id)

                try:
                    value = mapper.extract_attribute_value(full_attributes, concept)
                except ValueError:
                    value = None

                if value is not None:
                    if concept in [
                        AttributeConcept.CURRENT_TEMPERATURE,
                        AttributeConcept.TARGET_TEMPERATURE,
                    ]:
                        value = self._safe_float(value)
                        if value is None:
                            continue

                    # Only keep essential attributes to avoid holding the full
                    # HA State attribute blob in memory (OOM prevention).
                    slim_attributes = {
                        k: full_attributes[k] for k in CYCLE_ATTRIBUTE_KEYS if k in full_attributes
                    }

                    measurements.append(
                        HistoricalMeasurement(
                            timestamp=timestamp,
                            value=value,
                            attributes=self._with_hvac_mode_fallback(
                                slim_attributes, record, entity_id_from_record
                            ),
                            entity_id=entity_id_from_record,
                        )
                    )

            if measurements:
                data[data_key] = measurements

        # Release the raw recorder data now that extraction is complete
        del historical_records

        total = sum(len(v) for v in data.values())
        _LOGGER.debug(
            "Extracted %d total measurements for %s across %d keys using %s",
            total,
            entity_id,
            len(data),
            type(mapper).__name__,
        )

        return HistoricalDataSet(data=data)

    # ------------------------------------------------------------------
    # Private helper methods
    # ------------------------------------------------------------------

    @staticmethod
    def _with_hvac_mode_fallback(
        attributes: dict[str, Any],
        record: dict[str, Any],
        entity_id: str,
    ) -> dict[str, Any]:
        """Populate hvac_mode from record['state'] for standard climate entities.

        A standard climate keeps its HVAC mode in its state; only Versatile Thermostat also
        publishes it as an attribute. Without it the cycle extraction reads the mode as off
        and finds no cycle (#367). The attribute is tested on its value, as the extraction
        reads it: a record kept as a dict can hold it with no value.
        """
        if attributes.get("hvac_mode") or not entity_id.startswith("climate."):
            return attributes
        record_state = record.get("state")
        if isinstance(record_state, str) and record_state not in _UNAVAILABLE_STATES:
            return {**attributes, "hvac_mode": record_state}
        return attributes

    @staticmethod
    def _parse_timestamp(record: dict[str, Any]) -> datetime:
        """Parse timestamp from history record.

        Args:
            record: Historical record from Home Assistant

        Returns:
            Parsed datetime object
        """
        # Home Assistant provides ISO format string timestamps
        timestamp_str = record.get("last_updated", record.get("last_changed"))

        if isinstance(timestamp_str, str):
            # Parse ISO format string (e.g., "2024-01-15T12:00:00+00:00")
            # Remove timezone info for simplicity
            if "+" in timestamp_str:
                timestamp_str = timestamp_str.split("+")[0]
            elif "Z" in timestamp_str:
                timestamp_str = timestamp_str.replace("Z", "")

            return datetime.fromisoformat(timestamp_str)

        # If already a datetime, return as-is
        if isinstance(timestamp_str, datetime):
            return timestamp_str

        # Fallback: return current time if no timestamp found
        return datetime.now()

    @staticmethod
    def _safe_float(value: Any) -> float | None:
        """Safely convert value to float.

        Args:
            value: Value to convert

        Returns:
            Float value or None if conversion fails
        """
        try:
            return float(value)
        except (ValueError, TypeError):
            return None

    async def _fetch_history(
        self,
        entity_id: str,
        start_time: datetime,
        end_time: datetime,
    ) -> list[dict[str, Any]]:
        """Fetch historical data from Home Assistant Recorder.

        CRITICAL: Uses RecorderAccessQueue to serialize database access.
        This is a FIFO queue shared across all IHP instances to prevent
        overwhelming the recorder during startup or cache refresh.

        Memory optimization: converts State objects to lightweight dicts
        immediately and releases the original recorder result to prevent
        holding large HA State blobs in memory (OOM prevention for 8+ devices).

        Args:
            entity_id: The entity ID
            start_time: Start of historical period
            end_time: End of historical period

        Returns:
            List of historical records from Home Assistant
        """
        from functools import partial

        from homeassistant.components.recorder import get_instance, history

        # Use Home Assistant's get_significant_states function from recorder
        # Must run in recorder executor to avoid blocking and comply with HA best practices
        # Use partial to properly pass keyword arguments
        get_states_func = partial(
            history.get_significant_states,
            self._hass,
            start_time,
            end_time,
            entity_ids=[entity_id],
        )

        # Serialize recorder access via shared FIFO queue (MANDATORY)
        async with self._recorder_queue.lock:
            _LOGGER.debug("Acquired recorder lock for climate entity %s", entity_id)
            history_dict = await get_instance(self._hass).async_add_executor_job(get_states_func)

        # Extract records for our entity - returns list of State objects or dicts
        state_list = history_dict.get(entity_id, [])
        # Release the full history dict immediately to free memory
        del history_dict

        # Convert State objects to lightweight dicts, keeping only the
        # attributes that downstream code actually needs (the cycle
        # attributes and the mapper-extracted values).  This avoids
        # holding the full HA attribute blob (20-30 keys per VTherm state
        # change) in memory across 8 devices × 7 days of data.
        result = []
        for state in state_list:
            if isinstance(state, dict):
                result.append(state)
            else:
                # Extract only essential attributes from the State object
                raw_attrs = state.attributes
                slim_attrs = {}
                for key in _RECORDED_ATTRIBUTE_KEYS:
                    val = raw_attrs.get(key)
                    if val is not None:
                        slim_attrs[key] = val
                # VTherm specific_states may contain nested data we need
                specific = raw_attrs.get("specific_states")
                if specific is not None:
                    slim_attrs["specific_states"] = specific

                result.append(
                    {
                        "entity_id": state.entity_id,
                        "state": state.state,
                        "attributes": slim_attrs,
                        "last_changed": state.last_changed,
                        "last_updated": state.last_updated,
                    }
                )
        # Release the original state list to free LazyState objects
        del state_list
        return result
