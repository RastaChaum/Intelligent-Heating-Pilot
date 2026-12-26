"""Tests for HACycleExclusionStorage: the cycles excluded from learning (#329)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from unittest.mock import Mock, patch

import pytest

from custom_components.intelligent_heating_pilot.domain.value_objects import (
    CycleExclusion,
    CycleExclusionReason,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.cycle_exclusion_storage import (
    HACycleExclusionStorage,
)

STORE = "custom_components.intelligent_heating_pilot.infrastructure.adapters.base_ha_storage.Store"
START = datetime(2026, 11, 30, 5, 0, tzinfo=UTC)
DEVICE = "entry_bedroom"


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


def _storage() -> HACycleExclusionStorage:
    return HACycleExclusionStorage(Mock(), DEVICE)


async def test_exclusions_survive_a_restart() -> None:
    await _storage().add_exclusions(
        DEVICE,
        [
            CycleExclusion(START),
            CycleExclusion(START + timedelta(days=1), CycleExclusionReason.OUTDATED_FORMAT),
        ],
    )

    stored = await _storage().get_exclusions(DEVICE)

    assert set(stored) == {
        CycleExclusion(START),
        CycleExclusion(START + timedelta(days=1), CycleExclusionReason.OUTDATED_FORMAT),
    }


async def test_same_cycle_in_another_timezone_is_one_exclusion() -> None:
    storage = _storage()
    paris = START.astimezone(timezone(timedelta(hours=1)))

    assert await storage.add_exclusions(DEVICE, [CycleExclusion(START)]) == 1
    assert await storage.add_exclusions(DEVICE, [CycleExclusion(paris)]) == 0
    assert len(await storage.get_exclusions(DEVICE)) == 1


async def test_a_kept_cycle_survives_a_restart() -> None:
    kept = CycleExclusion(START, CycleExclusionReason.KEPT)
    await _storage().add_exclusions(DEVICE, [kept])

    assert await _storage().get_exclusions(DEVICE) == (kept,)


async def test_adding_again_with_another_reason_replaces_it() -> None:
    storage = _storage()
    await storage.add_exclusions(
        DEVICE, [CycleExclusion(START, CycleExclusionReason.OUTDATED_FORMAT)]
    )

    assert await storage.add_exclusions(DEVICE, [CycleExclusion(START)]) == 1
    assert await storage.get_exclusions(DEVICE) == (CycleExclusion(START),)


async def test_remove_counts_only_existing_exclusions() -> None:
    storage = _storage()
    await storage.add_exclusions(DEVICE, [CycleExclusion(START)])

    removed = await storage.remove_exclusions(DEVICE, [START, START + timedelta(days=3)])

    assert removed == 1
    assert await storage.get_exclusions(DEVICE) == ()


async def test_devices_are_kept_apart() -> None:
    storage = _storage()
    await storage.add_exclusions(DEVICE, [CycleExclusion(START)])

    assert await storage.get_exclusions("other") == ()


async def test_unreadable_entry_is_skipped() -> None:
    FakeStore.disk[f"intelligent_heating_pilot_cycle_exclusions_{DEVICE}"] = {
        DEVICE: [
            {"start_time": "garbage"},
            {"start_time": START.isoformat(), "reason": "unknown"},
            {"start_time": START.isoformat()},
        ]
    }

    assert await _storage().get_exclusions(DEVICE) == (CycleExclusion(START),)


async def test_nothing_changed_writes_nothing() -> None:
    storage = _storage()

    assert await storage.remove_exclusions(DEVICE, [START]) == 0
    assert FakeStore.disk == {}


async def test_prune_removes_only_exclusions_of_older_cycles() -> None:
    storage = _storage()
    await storage.add_exclusions(
        DEVICE, [CycleExclusion(START - timedelta(days=40)), CycleExclusion(START)]
    )

    removed = await storage.prune_exclusions(DEVICE, START - timedelta(days=30))

    assert removed == 1
    assert await _storage().get_exclusions(DEVICE) == (CycleExclusion(START),)


async def test_prune_without_old_exclusion_writes_nothing() -> None:
    storage = _storage()

    assert await storage.prune_exclusions(DEVICE, START) == 0
    assert FakeStore.disk == {}
