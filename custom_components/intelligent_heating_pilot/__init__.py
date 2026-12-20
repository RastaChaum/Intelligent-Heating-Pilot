"""The Intelligent Heating Pilot integration - DDD Architecture.

This module sets up the integration using a clean DDD architecture:
- Domain: Pure business logic (entities, value objects, services)
- Infrastructure: HA adapters (readers, commanders, event bridge)
- Application: Use case orchestration

The coordinator here is reduced to a thin setup/teardown manager.
"""

from __future__ import annotations

import hashlib
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .const import CONF_IHP_ENABLED, DOMAIN
from .heating_application import HeatingApplication
from .infrastructure.adapters.central_entry import (
    applied_central_values,
    central_values_of,
    device_entries,
    ensure_central_entry,
    find_central_entry,
    is_central_entry,
    set_applied_central_values,
)
from .infrastructure.adapters.entry_changes import effective_values
from .infrastructure.frontend_registration import async_register_frontend
from .infrastructure.websocket_api import async_register_websocket_api
from .services import async_setup_services
from .utils.config_helpers import as_bool
from .view import async_register_http_views

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[str] = [Platform.SENSOR, Platform.SWITCH]

_STARTUP_UPDATE_BASE_DELAY_SECONDS = 5
_STARTUP_UPDATE_JITTER_SECONDS = 55
_STARTUP_EXTRACTION_BASE_DELAY_SECONDS = 120
_STARTUP_EXTRACTION_JITTER_SECONDS = 600


def _stable_jitter_seconds(seed: str, spread_seconds: int) -> int:
    """Return deterministic jitter in [0, spread_seconds] for a given seed."""
    if spread_seconds <= 0:
        return 0
    digest = hashlib.blake2s(seed.encode("utf-8"), digest_size=4).digest()
    value = int.from_bytes(digest, "big")
    return value % (spread_seconds + 1)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Set up the Intelligent Heating Pilot component."""
    hass.data.setdefault(DOMAIN, {})

    # Initialize shared recorder access queue (FIFO) for all IHP devices.
    # This must be created before any device entry setup to ensure all adapters
    # share the same queue and recorder access is serialized across instances.
    from .infrastructure.recorder_queue import get_recorder_queue

    get_recorder_queue(hass)

    # Store hass in http app context for REST API views to access it
    hass.http.app["hass"] = hass

    # Register HTTP views once at the integration level (not per device)
    await async_register_http_views(hass)

    # Services belong to the integration, not to its first device (#192)
    async_setup_services(hass)

    # What the Lovelace card reads and changes, and the card itself (#329)
    async_register_websocket_api(hass)
    await async_register_frontend(hass)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Intelligent Heating Pilot from a config entry.

    REFACTORED: Now uses HADeviceConfigReader to extract configuration
    and injects DeviceConfig into the Coordinator instead of passing
    config_entry directly.

    Args:
        hass: Home Assistant instance
        entry: Config entry to set up

    Returns:
        True if setup succeeded
    """
    _LOGGER.debug("Setting up IHP config entry: %s", entry.entry_id)

    hass.data.setdefault(DOMAIN, {})

    if is_central_entry(entry):
        # The central configuration holds values for the devices: no coordinator, no entity.
        # Keep the snapshot of what the devices run with: a central entry that is reloaded or
        # recreated must not hide changes that were saved and not applied yet.
        if applied_central_values(hass) is None:
            set_applied_central_values(hass, central_values_of(entry))
        return True

    # Every device needs the central configuration to exist (created with the first device, and
    # again after an upgrade or a deletion); the values it reads are the ones stored right now.
    ensure_central_entry(hass)
    central = find_central_entry(hass)
    if central is not None and applied_central_values(hass) is None:
        set_applied_central_values(hass, central_values_of(central))

    # ============================================================================
    # REFACTORING: Create device config reader and extract configuration
    # ============================================================================
    # Instead of passing config_entry to the Coordinator, we:
    # 1. Create HADeviceConfigReader (infrastructure adapter)
    # 2. Read DeviceConfig from config_entry (data + options)
    # 3. Inject DeviceConfig into Coordinator (dependency injection)

    from .infrastructure.adapters.device_config_reader import HADeviceConfigReader

    # Create device configuration reader (infrastructure layer)
    device_config_reader = HADeviceConfigReader(hass, entry)

    # Read complete device configuration (applies "options override data" logic)
    try:
        device_config = await device_config_reader.get_device_config(entry.entry_id)
    except ValueError as err:
        _LOGGER.error("Failed to load device configuration: %s", err)
        return False

    _LOGGER.debug(
        "Loaded device configuration: vtherm=%s, schedulers=%d, ihp_enabled=%s",
        device_config.climate_entity_id,
        len(device_config.scheduler_entities),
        device_config.ihp_enabled,
    )

    # ============================================================================
    # Create and load coordinator with injected configuration
    # ============================================================================
    # NEW: Coordinator ONLY receives device_config (pure DDD)
    # config_entry is passed later via setup_config_entry_access for options updates

    coordinator = HeatingApplication(hass, device_config)
    coordinator.setup_config_entry_access(entry)
    coordinator._options_snapshot = effective_values(entry)
    await coordinator.async_load()

    # Store coordinator
    hass.data[DOMAIN][entry.entry_id] = coordinator

    # Setup event listeners
    coordinator.setup_listeners()

    def _schedule_startup_work() -> None:
        """Schedule startup work with deterministic per-entry staggering.

        This avoids synchronized bursts when many IHP entries start together.
        """
        extraction_delay = _STARTUP_EXTRACTION_BASE_DELAY_SECONDS + _stable_jitter_seconds(
            f"{entry.entry_id}:extract", _STARTUP_EXTRACTION_JITTER_SECONDS
        )
        update_delay = _STARTUP_UPDATE_BASE_DELAY_SECONDS + _stable_jitter_seconds(
            f"{entry.entry_id}:update", _STARTUP_UPDATE_JITTER_SECONDS
        )

        @callback
        def _run_extraction(_now):
            hass.async_create_task(coordinator.async_initialize_cycle_extraction())

        @callback
        def _run_update(_now):
            coordinator.request_startup_publish()

        entry.async_on_unload(
            async_track_point_in_time(
                hass,
                _run_update,
                dt_util.now() + dt_util.dt.timedelta(seconds=update_delay),
            )
        )
        entry.async_on_unload(
            async_track_point_in_time(
                hass,
                _run_extraction,
                dt_util.now() + dt_util.dt.timedelta(seconds=extraction_delay),
            )
        )

        _LOGGER.info(
            "[%s] Startup workload staggered: update in %ss, extraction in %ss",
            entry.entry_id,
            update_delay,
            extraction_delay,
        )

    @callback
    def _ha_started(_hass: HomeAssistant) -> None:
        _LOGGER.info(
            "[%s] HA started, initializing cycle extraction and triggering updates", entry.entry_id
        )
        _schedule_startup_work()

    # Wait for HA to have started before the cycle extraction and first update, so that
    # entities are available. If it already has, this runs straight away: the work is
    # still scheduled, not awaited, to avoid blocking the config flow (HA watchdog restart).
    # An is_running check would not do: it is also true while HA is starting, and the
    # staggered update would then be dropped with no retry. The listener is cancelled if
    # the entry unloads first, so a reloaded or removed device schedules no work for its
    # old coordinator (#192).
    entry.async_on_unload(async_at_started(hass, _ha_started))

    # Register options update listener
    entry.async_on_unload(entry.add_update_listener(async_update_options))

    # Forward setup to platforms
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry.

    The central configuration has nothing to unload.

    The platforms are unloaded first: if that fails, the entry stays loaded and keeps a
    working coordinator instead of sensors bound to a cleaned-up one (#192).
    """
    if is_central_entry(entry):
        return True

    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False

    coordinator = hass.data[DOMAIN].pop(entry.entry_id, None)
    if coordinator:
        await coordinator.async_cleanup()

    return True


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Warn when the central configuration is removed while devices exist.

    An integration cannot refuse the removal of an entry: devices then fall back to their
    built-in defaults for what they inherit, and the entry is recreated at the next device setup
    (#302).
    """
    if is_central_entry(entry) and device_entries(hass):
        _LOGGER.warning(
            "The central configuration was removed while %d device(s) exist: they use the "
            "built-in defaults for the settings they do not override, until it is recreated "
            "at the next restart or device reload",
            len(device_entries(hass)),
        )


async def async_update_options(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """React to a write of the entry: only the live IHP toggle is applied here.

    Saving a theme of the options writes the entry but does not reload the device: the user
    reloads it with "Apply" (#302). The coordinator keeps a snapshot of what it was loaded with,
    so that the options menu can tell what is stored and not applied yet.
    """
    coordinator: HeatingApplication | None = hass.data[DOMAIN].get(entry.entry_id)
    if coordinator is None:
        return

    ihp_enabled = as_bool(entry.options.get(CONF_IHP_ENABLED), default=True)
    if ihp_enabled == coordinator.ihp_enabled_applied:
        _LOGGER.debug("[%s] Options updated, nothing to apply until reload", entry.entry_id)
        return

    _LOGGER.info("[%s] IHP enabled state changed to %s", entry.entry_id, ihp_enabled)
    coordinator.ihp_enabled_applied = ihp_enabled
    coordinator._ihp_enabled = ihp_enabled
    await coordinator.async_update()
