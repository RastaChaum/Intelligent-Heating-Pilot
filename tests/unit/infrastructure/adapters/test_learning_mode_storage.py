"""Tests for HALearningModeStorage: the mode one IHP instance learns from (#351)."""

from __future__ import annotations

from typing import Any
from unittest.mock import Mock, patch

import pytest

from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
    CycleDetectionMode,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.learning_mode_storage import (
    HALearningModeStorage,
)

STORE = "custom_components.intelligent_heating_pilot.infrastructure.adapters.base_ha_storage.Store"


class FakeStore:
    """In-memory Store that keeps its data across instances, like the real one on disk."""

    disk: dict[str, Any] = {}

    def __init__(self, hass: Any, version: int, key: str) -> None:
        self._key = key

    async def async_load(self) -> Any:
        return FakeStore.disk.get(self._key)

    async def async_save(self, data: Any) -> None:
        FakeStore.disk[self._key] = data


@pytest.fixture(autouse=True)
def fake_disk():
    FakeStore.disk = {}
    with patch(STORE, FakeStore):
        yield


def _storage() -> HALearningModeStorage:
    return HALearningModeStorage(Mock(), "entry_1")


async def test_no_mode_is_chosen_at_first() -> None:
    assert await _storage().load() is None


async def test_the_chosen_mode_survives_a_restart() -> None:
    await _storage().save(CycleDetectionMode.RISE_FIT)

    assert await _storage().load() is CycleDetectionMode.RISE_FIT


async def test_a_mode_no_longer_known_is_ignored() -> None:
    await _storage().save(CycleDetectionMode.RISE_FIT)
    for data in FakeStore.disk.values():
        data["mode"] = "retired_mode"

    assert await _storage().load() is None
