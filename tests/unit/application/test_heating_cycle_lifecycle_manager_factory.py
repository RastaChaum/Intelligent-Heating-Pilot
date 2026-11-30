"""Unit tests for HeatingCycleLifecycleManagerFactory.

Each load of a device builds its own manager, wired to the storages and callbacks of that
load. A manager kept across a reload went on refreshing the unloaded application, so the
learning sensors stayed stale until Home Assistant restarted (#320).
"""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from custom_components.intelligent_heating_pilot.application.heating_cycle_lifecycle_manager_factory import (
    HeatingCycleLifecycleManagerFactory,
)
from custom_components.intelligent_heating_pilot.domain.interfaces.device_config_reader_interface import (
    DeviceConfig,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.scheduled_slot_history_reader import (
    HAScheduledSlotHistoryReader,
)


@pytest.fixture
def hass() -> Mock:
    """Mock Home Assistant instance."""
    mock = Mock()
    mock.data = {}
    return mock


@pytest.fixture
def device_config() -> DeviceConfig:
    """A device configuration keyed by its config entry id."""
    return DeviceConfig(
        device_id="entry123",
        climate_entity_id="climate.vtherm_1",
        scheduler_entities=["schedule.heating_1"],
        lhs_retention_days=30,
    )


def _load(hass: Mock, device_config: DeviceConfig, **dependencies):
    """Build a manager the way one load of the device does."""
    return HeatingCycleLifecycleManagerFactory.create(
        hass=hass,
        device_config=device_config,
        heating_cycle_service=Mock(),
        **dependencies,
    )


class TestReload:
    """A reload gets a manager of its own, not the one of the unloaded application."""

    def test_a_reload_builds_a_new_manager(self, hass, device_config) -> None:
        first = _load(hass, device_config)

        reloaded = _load(hass, device_config)

        assert reloaded is not first

    def test_the_new_manager_refreshes_the_reloaded_application(self, hass, device_config) -> None:
        _load(hass, device_config, on_extraction_complete_callback=Mock())
        reloaded_callback = Mock()

        reloaded = _load(hass, device_config, on_extraction_complete_callback=reloaded_callback)

        assert reloaded._on_extraction_complete_callback is reloaded_callback

    def test_the_new_manager_writes_to_the_reloaded_storages(self, hass, device_config) -> None:
        _load(hass, device_config, cycle_cache=Mock(), model_storage=Mock())
        cycle_cache, model_storage = Mock(), Mock()

        reloaded = _load(hass, device_config, cycle_cache=cycle_cache, model_storage=model_storage)

        assert reloaded._heating_cycle_storage is cycle_cache
        assert reloaded._lhs_storage is model_storage

    def test_the_new_manager_uses_the_reloaded_settings(self, hass, device_config) -> None:
        """A learning setting changed in the options applies at the reload, not the restart."""
        _load(hass, device_config)
        changed = DeviceConfig(
            device_id=device_config.device_id,
            climate_entity_id=device_config.climate_entity_id,
            scheduler_entities=device_config.scheduler_entities,
            lhs_retention_days=60,
        )

        reloaded = _load(hass, changed)

        assert reloaded._device_config is changed


class TestWiring:
    def test_all_dependencies_are_injected(self, hass, device_config) -> None:
        heating_cycle_service = Mock()
        cycle_cache = Mock()
        timer_scheduler = Mock()
        model_storage = Mock()
        lhs_lifecycle_manager = Mock()
        dead_time_updated_callback = Mock()
        on_extraction_complete_callback = Mock()

        manager = HeatingCycleLifecycleManagerFactory.create(
            hass=hass,
            device_config=device_config,
            heating_cycle_service=heating_cycle_service,
            cycle_cache=cycle_cache,
            timer_scheduler=timer_scheduler,
            model_storage=model_storage,
            lhs_lifecycle_manager=lhs_lifecycle_manager,
            dead_time_updated_callback=dead_time_updated_callback,
            on_extraction_complete_callback=on_extraction_complete_callback,
        )

        assert manager._device_config is device_config
        assert manager._heating_cycle_service is heating_cycle_service
        assert manager._heating_cycle_storage is cycle_cache
        assert manager._timer_scheduler is timer_scheduler
        assert manager._lhs_storage is model_storage
        assert manager._lhs_lifecycle_manager is lhs_lifecycle_manager
        assert manager._dead_time_updated_callback is dead_time_updated_callback
        assert manager._on_extraction_complete_callback is on_extraction_complete_callback

    def test_optional_dependencies_default_to_none(self, hass, device_config) -> None:
        manager = _load(hass, device_config)

        assert manager._heating_cycle_storage is None
        assert manager._timer_scheduler is None
        assert manager._lhs_storage is None
        assert manager._lhs_lifecycle_manager is None

    def test_each_device_gets_its_own_manager(self, hass, device_config) -> None:
        other = DeviceConfig(
            device_id="entry456",
            climate_entity_id="climate.vtherm_2",
            scheduler_entities=["schedule.heating_2"],
        )

        assert _load(hass, device_config)._device_config is device_config
        assert _load(hass, other)._device_config is other

    def test_extraction_reads_the_slot_history_of_the_device(self, hass, device_config) -> None:
        """Extraction reads which slots came due, to file late preheats under them (#254)."""
        manager = _load(hass, device_config)

        slot_readers = [
            adapter
            for adapter in manager._historical_adapters
            if isinstance(adapter, HAScheduledSlotHistoryReader)
        ]
        assert len(slot_readers) == 1
        assert slot_readers[0]._entry_id == device_config.device_id
