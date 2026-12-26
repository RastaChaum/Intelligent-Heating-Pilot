"""Home Assistant heating cycle storage adapter.

This adapter implements IHeatingCycleStorage by using Home Assistant's storage helper
to persist heating cycles with incremental update support.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from ...domain.interfaces import IHeatingCycleStorage
from ...domain.value_objects import HeatingCycleCacheData
from ...domain.value_objects.heating import HeatingCycle, TariffPeriodDetail
from ...domain.value_objects.heating_rise import RiseFit, RiseVerdict, WarmingPeak
from .base_ha_storage import STORAGE_VERSION, BaseHAStorageAdapter

if TYPE_CHECKING:
    pass

_LOGGER = logging.getLogger(__name__)

# Storage key
STORAGE_KEY = "intelligent_heating_pilot_heating_cycle"

# Default retention for cycles (days)
DEFAULT_RETENTION_DAYS = 30

# Minor version 2 (#367): days explored before the HVAC mode of a standard climate was
# read from its state found no cycle on such a climate, and are explored again once.
HEATING_CYCLE_STORAGE_MINOR_VERSION = 2


def forget_explored_days_without_cycles(data: dict[str, Any]) -> dict[str, Any]:
    """Forget the explored days of every device that has no stored cycle.

    Before #367 a standard climate, which keeps its HVAC mode in its state, was read as
    off: its history was explored and no cycle found. Forgetting those days has the next
    extractions read them again, as after a learning reset. A device with no cycle has
    nothing learned to lose; a device with cycles was read correctly and is left alone.

    Args:
        data: The stored data, per device id

    Returns:
        The data with an empty explored days list for each device without cycles
    """
    return {
        device_id: (
            {**device_data, "explored_dates": []}
            if isinstance(device_data, dict) and not device_data.get("cycles")
            else device_data
        )
        for device_id, device_data in data.items()
    }


class HeatingCycleStore(Store[dict[str, Any]]):
    """Store of the heating cycles, migrating the data saved by older versions."""

    def __init__(self, hass: HomeAssistant, key: str) -> None:
        """Create the store at the current minor version.

        Args:
            hass: Home Assistant instance
            key: The storage key, scoped to the config entry
        """
        super().__init__(
            hass, STORAGE_VERSION, key, minor_version=HEATING_CYCLE_STORAGE_MINOR_VERSION
        )

    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Migrate data saved by an older version; Home Assistant then saves the result.

        Args:
            old_major_version: Major version of the stored data
            old_minor_version: Minor version of the stored data
            old_data: The stored data, per device id

        Returns:
            The data in the current version
        """
        if old_minor_version < HEATING_CYCLE_STORAGE_MINOR_VERSION:
            _LOGGER.info("Reading again the history explored with no cycle found (#367)")
            return forget_explored_days_without_cycles(old_data)
        return old_data


class HAHeatingCycleStorage(BaseHAStorageAdapter[dict[str, Any]], IHeatingCycleStorage):
    """Home Assistant implementation of heating cycle storage.

    Uses Home Assistant's Store helper to persist heating cycles with
    metadata for incremental updates. Cycles are stored per device
    and automatically pruned based on retention settings.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        entry_id: str,
        retention_days: int = DEFAULT_RETENTION_DAYS,
    ) -> None:
        """Initialize the heating cycle storage adapter.

        Args:
            hass: Home Assistant instance
            entry_id: Config entry ID for scoped storage
            retention_days: Number of days to retain cycles (default: 30)
        """
        super().__init__(
            hass=hass,
            entry_id=entry_id,
            storage_key=STORAGE_KEY,
            retention_days=retention_days,
        )

        _LOGGER.debug(
            "Initializing HAHeatingCycleStorage with entry_id=%s, retention_days=%s",
            entry_id,
            retention_days,
        )

    def _create_store(self, key: str) -> Store[Any]:
        """Create the cycle store, which migrates the data saved by older versions.

        Args:
            key: The storage key, scoped to the config entry

        Returns:
            The heating cycle Store
        """
        return HeatingCycleStore(self._hass, key)

    def _get_default_data(self) -> dict[str, Any]:
        """Return default data structure for heating cycle storage.

        Returns:
            Empty dictionary for device cycle data
        """
        return {}

    async def get_cache_data(self, device_id: str) -> HeatingCycleCacheData | None:
        """Get cached cycle data for a device.

        Args:
            device_id: The device identifier

        Returns:
            HeatingCycleCacheData if cache exists, None otherwise
        """
        _LOGGER.debug("Entering HAHeatingCycleStorage.get_cache_data")
        _LOGGER.debug("Getting cache data for device_id=%s", device_id)

        await self._ensure_loaded()

        device_data = self._data.get(device_id)
        if not device_data:
            _LOGGER.debug("No cache found for device_id=%s", device_id)
            _LOGGER.debug("Exiting HAHeatingCycleStorage.get_cache_data")
            return None

        # Deserialize cycles
        cycles = self._deserialize_heating_cycles(device_data.get("cycles", []))
        last_search_time_str = device_data.get("last_search_time")

        if not last_search_time_str:
            _LOGGER.warning("Invalid last_search_time in cache for device %s", device_id)
            _LOGGER.debug("Exiting HAHeatingCycleStorage.get_cache_data")
            return None

        try:
            last_search_time = self._parse_datetime(last_search_time_str)
        except ValueError as e:
            _LOGGER.warning("Failed to parse last_search_time for device %s: %s", device_id, e)
            _LOGGER.debug("Exiting HAHeatingCycleStorage.get_cache_data")
            return None

        retention_days = device_data.get("retention_days", self._retention_days)

        # Deserialize explored_dates (list of ISO date strings)
        explored_dates_str = device_data.get("explored_dates", [])
        explored_dates = set()
        for date_str in explored_dates_str:
            try:
                explored_dates.add(datetime.fromisoformat(date_str).date())
            except (ValueError, TypeError):
                _LOGGER.warning("Failed to parse explored date: %s", date_str)

        cache_data = HeatingCycleCacheData(
            device_id=device_id,
            cycles=tuple(cycles),
            last_search_time=last_search_time,
            retention_days=retention_days,
            explored_dates=frozenset(explored_dates),
        )

        _LOGGER.debug(
            "Retrieved cache with %d cycles, last_search_time=%s",
            len(cycles),
            last_search_time,
        )
        _LOGGER.debug("Exiting HAHeatingCycleStorage.get_cache_data")

        return cache_data

    async def append_cycles(
        self,
        device_id: str,
        new_cycles: list[HeatingCycle],
        search_end_time: datetime,
        retention_days: int | None = None,
        replaced: Collection[HeatingCycle] = (),
    ) -> None:
        """Append new cycles to the cache and update search timestamp.

        Args:
            device_id: The device identifier
            new_cycles: List of new cycles to append
            search_end_time: Timestamp marking the end of this search period
            retention_days: Optional retention days to store with cache metadata
            replaced: Stored cycles to remove in the same save
        """
        _LOGGER.debug("Entering HAHeatingCycleStorage.append_cycles")
        _LOGGER.debug(
            "Appending %d cycles for device_id=%s, search_end_time=%s, retention_days=%s",
            len(new_cycles),
            device_id,
            search_end_time,
            retention_days,
        )

        await self._ensure_loaded()

        # Get existing cache or initialize
        existing_cache = await self.get_cache_data(device_id)

        replaced_starts = {cycle.start_time for cycle in replaced}
        existing_cycles = [
            cycle
            for cycle in (existing_cache.cycles if existing_cache else ())
            if cycle.start_time not in replaced_starts
        ]
        existing_explored_dates = set(existing_cache.explored_dates) if existing_cache else set()

        # Deduplicate: Use (start_time, device_id) as key
        existing_keys = {(cycle.start_time, cycle.device_id) for cycle in existing_cycles}

        # Add only new cycles
        unique_new_cycles = [
            cycle
            for cycle in new_cycles
            if (cycle.start_time, cycle.device_id) not in existing_keys
        ]

        # Combine and sort by start_time
        all_cycles = existing_cycles + unique_new_cycles
        all_cycles.sort(key=lambda c: c.start_time)

        # Use provided retention_days or fall back to instance default
        stored_retention_days = (
            retention_days if retention_days is not None else self._retention_days
        )

        # Serialize explored_dates as ISO date strings
        explored_dates_serialized = [d.isoformat() for d in existing_explored_dates]

        # Update storage
        self._data[device_id] = {
            "cycles": self._serialize_heating_cycles(all_cycles),
            "last_search_time": self._serialize_datetime(search_end_time),
            "retention_days": stored_retention_days,
            "explored_dates": explored_dates_serialized,
        }

        await self._save_data()

        _LOGGER.debug(
            "Appended %d unique cycles (total now: %d) for device %s",
            len(unique_new_cycles),
            len(all_cycles),
            device_id,
        )
        _LOGGER.debug("Exiting HAHeatingCycleStorage.append_cycles")

    async def append_explored_dates(
        self,
        device_id: str,
        explored_dates: set[date],
    ) -> None:
        """Mark dates as explored (even if no cycles were found).

        This prevents re-extracting empty days indefinitely.

        Args:
            device_id: The device identifier
            explored_dates: Set of dates to mark as explored
        """
        _LOGGER.debug("Entering HAHeatingCycleStorage.append_explored_dates")
        _LOGGER.debug(
            "Appending %d explored dates for device_id=%s",
            len(explored_dates),
            device_id,
        )

        await self._ensure_loaded()

        # Get existing cache
        cache_data = await self.get_cache_data(device_id)
        if cache_data is None:
            _LOGGER.debug(
                "No cache exists for device %s, creating initial cache entry for explored dates",
                device_id,
            )
            explored_dates_serialized = [d.isoformat() for d in explored_dates]
            self._data[device_id] = {
                "cycles": [],
                "last_search_time": self._serialize_datetime(datetime.utcnow()),
                "retention_days": self._retention_days,
                "explored_dates": explored_dates_serialized,
            }
            await self._save_data()
            _LOGGER.debug(
                "Initialized cache with %d explored dates for device %s",
                len(explored_dates),
                device_id,
            )
            _LOGGER.debug("Exiting HAHeatingCycleStorage.append_explored_dates")
            return

        # Merge explored dates
        merged_explored_dates = set(cache_data.explored_dates) | explored_dates
        explored_dates_serialized = [d.isoformat() for d in merged_explored_dates]

        # Update storage (keep existing cycles and last_search_time)
        self._data[device_id] = {
            "cycles": self._serialize_heating_cycles(list(cache_data.cycles)),
            "last_search_time": self._serialize_datetime(cache_data.last_search_time),
            "retention_days": cache_data.retention_days,
            "explored_dates": explored_dates_serialized,
        }

        await self._save_data()

        _LOGGER.debug(
            "Appended explored dates (total now: %d) for device %s",
            len(merged_explored_dates),
            device_id,
        )
        _LOGGER.debug("Exiting HAHeatingCycleStorage.append_explored_dates")

    async def forget_explored_dates(self, device_id: str) -> None:
        """Mark every day as not explored, so the history is extracted again.

        Args:
            device_id: The device identifier
        """
        _LOGGER.debug("Entering HAHeatingCycleStorage.forget_explored_dates")
        await self._ensure_loaded()
        if self._data.get(device_id, {}).get("explored_dates"):
            self._data[device_id] = {**self._data[device_id], "explored_dates": []}
            await self._save_data()
        _LOGGER.debug("Exiting HAHeatingCycleStorage.forget_explored_dates")

    async def prune_old_cycles(
        self,
        device_id: str,
        reference_time: datetime,
    ) -> bool:
        """Remove cycles older than the retention period.

        Args:
            device_id: The device identifier
            reference_time: Time to calculate retention from

        Returns:
            True if any cycles were actually removed, False otherwise
        """
        _LOGGER.debug("Entering HAHeatingCycleStorage.prune_old_cycles")
        _LOGGER.debug(
            "Pruning cycles for device_id=%s, reference_time=%s",
            device_id,
            reference_time,
        )

        await self._ensure_loaded()

        cache_data = await self.get_cache_data(device_id)
        if not cache_data:
            _LOGGER.debug("No cache to prune for device %s", device_id)
            _LOGGER.debug("Exiting HAHeatingCycleStorage.prune_old_cycles")
            return False

        cutoff_time = reference_time - timedelta(days=cache_data.retention_days)

        # Filter cycles within retention
        retained_cycles = [cycle for cycle in cache_data.cycles if cycle.start_time >= cutoff_time]

        removed_count = len(cache_data.cycles) - len(retained_cycles)

        if removed_count > 0:
            # Also prune explored_dates that are older than retention
            cutoff_date = cutoff_time.date()
            retained_explored_dates = {d for d in cache_data.explored_dates if d >= cutoff_date}
            explored_dates_serialized = [d.isoformat() for d in retained_explored_dates]

            # Update storage
            self._data[device_id] = {
                "cycles": self._serialize_heating_cycles(list(retained_cycles)),
                "last_search_time": self._serialize_datetime(cache_data.last_search_time),
                "retention_days": cache_data.retention_days,
                "explored_dates": explored_dates_serialized,
            }

            await self._save_data()

            _LOGGER.debug(
                "Pruned %d cycles older than %s (retained %d)",
                removed_count,
                cutoff_time,
                len(retained_cycles),
            )
            _LOGGER.debug("Exiting HAHeatingCycleStorage.prune_old_cycles")
            return True

        _LOGGER.debug("No cycles to prune for device %s", device_id)
        _LOGGER.debug("Exiting HAHeatingCycleStorage.prune_old_cycles")
        return False

    async def clear_cache(self, device_id: str) -> None:
        """Clear all cached cycles for a device.

        Args:
            device_id: The device identifier
        """
        _LOGGER.debug("Entering HAHeatingCycleStorage.clear_cache")
        _LOGGER.debug("Clearing cache for device_id=%s", device_id)

        await self._ensure_loaded()

        if device_id in self._data:
            del self._data[device_id]
            await self._save_data()
            _LOGGER.debug("Cleared cache for device %s", device_id)
        else:
            _LOGGER.debug("No cache to clear for device %s", device_id)

        _LOGGER.debug("Exiting HAHeatingCycleStorage.clear_cache")

    async def get_oldest_explored_date(self, device_id: str) -> date | None:
        """Return the oldest date in explored_dates for this device, or None.

        Used by the progressive backfill scheduler to know how far back
        extraction has reached so the next task_range_days step can be calculated.

        Args:
            device_id: The device identifier

        Returns:
            The oldest explored date, or None if explored_dates is empty
        """
        _LOGGER.debug("Entering HAHeatingCycleStorage.get_oldest_explored_date")
        cache_data = await self.get_cache_data(device_id)
        result = (
            min(cache_data.explored_dates) if cache_data and cache_data.explored_dates else None
        )
        _LOGGER.debug("Oldest explored date for device %s: %s", device_id, result)
        _LOGGER.debug("Exiting HAHeatingCycleStorage.get_oldest_explored_date")
        return result

    async def get_last_search_time(self, device_id: str) -> datetime | None:
        """Get the timestamp of the last cycle search.

        Args:
            device_id: The device identifier

        Returns:
            UTC timestamp of last search, or None if no cache exists
        """
        _LOGGER.debug("Entering HAHeatingCycleStorage.get_last_search_time")
        _LOGGER.debug("Getting last search time for device_id=%s", device_id)

        cache_data = await self.get_cache_data(device_id)

        result = cache_data.last_search_time if cache_data else None

        _LOGGER.debug("Last search time for device %s: %s", device_id, result)
        _LOGGER.debug("Exiting HAHeatingCycleStorage.get_last_search_time")

        return result

    def _serialize_heating_cycles(self, cycles: list[HeatingCycle]) -> list[dict[str, Any]]:
        """Serialize HeatingCycle objects to JSON-compatible dicts.

        Args:
            cycles: List of HeatingCycle objects

        Returns:
            List of serialized cycle dictionaries
        """
        return [self._serialize_heating_cycle(cycle) for cycle in cycles]

    def _serialize_heating_cycle(self, cycle: HeatingCycle) -> dict[str, Any]:
        """Serialize a single HeatingCycle to a JSON-compatible dict.

        Args:
            cycle: HeatingCycle object

        Returns:
            Serialized cycle dictionary
        """
        cycle_dict = {
            "device_id": cycle.device_id,
            "start_time": self._serialize_datetime(cycle.start_time),
            "end_time": self._serialize_datetime(cycle.end_time),
            "target_temp": cycle.target_temp,
            "end_temp": cycle.end_temp,
            "start_temp": cycle.start_temp,
            "tariff_details": None,
            "dead_time_cycle_minutes": cycle.dead_time_cycle_minutes,
            "avg_outdoor_temp": cycle.avg_outdoor_temp,
            "dead_time_end_temp": cycle.dead_time_end_temp,
            "disturbed": cycle.disturbed,
            "heating_phase_observed": cycle.heating_phase_observed,
            "scheduled_slot_time": (
                self._serialize_datetime(cycle.scheduled_slot_time)
                if cycle.scheduled_slot_time is not None
                else None
            ),
            "plateau_start_time": (
                self._serialize_datetime(cycle.plateau_start_time)
                if cycle.plateau_start_time is not None
                else None
            ),
            "plateau_start_temp": cycle.plateau_start_temp,
            "fit": _fit_to(cycle.fit),
            "identification_verdict": (
                cycle.identification_verdict.value if cycle.identification_verdict else None
            ),
            "warming_peak": _peak_to(cycle.warming_peak),
        }

        # Serialize tariff details if present
        if cycle.tariff_details:
            cycle_dict["tariff_details"] = [
                {
                    "tariff_price_eur_per_kwh": td.tariff_price_eur_per_kwh,
                    "energy_kwh": td.energy_kwh,
                    "heating_duration_minutes": td.heating_duration_minutes,
                    "cost_euro": td.cost_euro,
                }
                for td in cycle.tariff_details
            ]

        return cycle_dict

    def _deserialize_heating_cycles(self, cycle_dicts: list[dict[str, Any]]) -> list[HeatingCycle]:
        """Deserialize JSON-compatible dicts to HeatingCycle objects.

        Args:
            cycle_dicts: List of serialized cycle dictionaries

        Returns:
            List of HeatingCycle objects
        """
        cycles = []
        for cycle_dict in cycle_dicts:
            try:
                cycle = self._deserialize_heating_cycle(cycle_dict)
                cycles.append(cycle)
            except (KeyError, ValueError, TypeError) as exc:
                _LOGGER.warning("Failed to deserialize cycle: %s", exc)
                continue

        return cycles

    def _deserialize_heating_cycle(self, cycle_dict: dict[str, Any]) -> HeatingCycle:
        """Deserialize a single JSON-compatible dict to HeatingCycle object.

        Args:
            cycle_dict: Serialized cycle dictionary

        Returns:
            HeatingCycle object

        Raises:
            KeyError, ValueError, TypeError: If deserialization fails
        """
        # Deserialize tariff details if present
        tariff_details = None
        if cycle_dict.get("tariff_details"):
            tariff_details = [
                TariffPeriodDetail(
                    tariff_price_eur_per_kwh=td["tariff_price_eur_per_kwh"],
                    energy_kwh=td["energy_kwh"],
                    heating_duration_minutes=td["heating_duration_minutes"],
                    cost_euro=td["cost_euro"],
                )
                for td in cycle_dict["tariff_details"]
            ]

        return HeatingCycle(
            device_id=cycle_dict["device_id"],
            start_time=self._parse_datetime(cycle_dict["start_time"]),
            end_time=self._parse_datetime(cycle_dict["end_time"]),
            target_temp=cycle_dict["target_temp"],
            end_temp=cycle_dict["end_temp"],
            start_temp=cycle_dict["start_temp"],
            tariff_details=tariff_details,
            dead_time_cycle_minutes=cycle_dict.get("dead_time_cycle_minutes"),
            # Absent from cycles stored before outdoor temperature was recorded
            avg_outdoor_temp=cycle_dict.get("avg_outdoor_temp"),
            # Absent from cycles stored before it was recorded (#245)
            dead_time_end_temp=cycle_dict.get("dead_time_end_temp"),
            # Absent from cycles stored before they were recorded (#255): such cycles
            # keep the former learning rule
            disturbed=cycle_dict.get("disturbed"),
            heating_phase_observed=cycle_dict.get("heating_phase_observed"),
            # Absent from cycles stored before it was recorded (#254): such cycles keep
            # the hour nearest to their end
            scheduled_slot_time=self._parse_optional_datetime(
                cycle_dict.get("scheduled_slot_time")
            ),
            # Absent from cycles stored before it was recorded (#267): such cycles keep
            # their slope measured up to the cycle end
            plateau_start_time=self._parse_optional_datetime(cycle_dict.get("plateau_start_time")),
            plateau_start_temp=cycle_dict.get("plateau_start_temp"),
            # Only cycles detected from the temperature response carry them (#351)
            fit=_fit_from(cycle_dict.get("fit")),
            warming_peak=_peak_from(cycle_dict.get("warming_peak")),
            identification_verdict=(
                RiseVerdict(cycle_dict["identification_verdict"])
                if cycle_dict.get("identification_verdict")
                else None
            ),
        )

    def _parse_optional_datetime(self, dt_string: str | None) -> datetime | None:
        """Parse an optional ISO datetime string; None stays None."""
        return self._parse_datetime(dt_string) if dt_string else None


def _peak_to(peak: WarmingPeak | None) -> dict[str, float] | None:
    """The fastest warming of a rise-fit cycle, as stored (#310)."""
    if peak is None:
        return None
    return {"gain": peak.gain, "sensor_step": peak.sensor_step}


def _peak_from(raw: dict[str, Any] | None) -> WarmingPeak | None:
    """The fastest warming of a stored cycle; None when it was not recorded."""
    if not raw:
        return None
    return WarmingPeak(gain=float(raw["gain"]), sensor_step=float(raw["sensor_step"]))


def _fit_to(fit: RiseFit | None) -> dict[str, Any] | None:
    """The fitted model of a rise-fit cycle, as stored (#351)."""
    if fit is None:
        return None
    return {
        "dead_time_minutes": fit.dead_time_minutes,
        "slope_per_hour": fit.slope_per_hour,
        "pre_slope_per_hour": fit.pre_slope_per_hour,
        "plateau_minutes": fit.plateau_minutes,
        "start_level": fit.start_level,
        "rmse": fit.rmse,
        "r_squared": fit.r_squared,
        "grid_points": fit.grid_points,
        "span_minutes": fit.span_minutes,
    }


def _fit_from(raw: dict[str, Any] | None) -> RiseFit | None:
    """The fitted model of a stored rise-fit cycle; None for a threshold cycle."""
    if not raw:
        return None
    plateau = raw.get("plateau_minutes")
    return RiseFit(
        dead_time_minutes=float(raw["dead_time_minutes"]),
        slope_per_hour=float(raw["slope_per_hour"]),
        pre_slope_per_hour=float(raw["pre_slope_per_hour"]),
        plateau_minutes=float(plateau) if plateau is not None else None,
        start_level=float(raw["start_level"]),
        rmse=float(raw["rmse"]),
        r_squared=float(raw["r_squared"]),
        grid_points=int(raw["grid_points"]),
        span_minutes=float(raw["span_minutes"]),
    )
