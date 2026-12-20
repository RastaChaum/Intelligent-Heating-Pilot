"""Tests for HAPreheatArrivalStorage: the arrivals of driven preheats per IHP instance (#301)."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import Mock, patch

import pytest

from custom_components.intelligent_heating_pilot.domain.value_objects import (
    ArrivalExclusionReason,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.preheat_arrival_storage import (
    HAPreheatArrivalStorage,
)
from tests.unit.domain.fixtures import (
    ARRIVAL_SLOT_TIME,
    make_arrival_observation,
    make_preheat_outcome,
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


def _storage() -> HAPreheatArrivalStorage:
    return HAPreheatArrivalStorage(Mock(), "entry_1")


@pytest.mark.asyncio
async def test_a_new_store_is_empty() -> None:
    storage = _storage()

    assert await storage.load_observation() is None
    assert await storage.load_outcomes() == ()


@pytest.mark.asyncio
async def test_the_observation_survives_a_restart() -> None:
    observation = make_arrival_observation(
        [(-60, 19.0), (-30, 19.6)], exclusion=ArrivalExclusionReason.DISTURBANCE
    )
    await _storage().save_observation(observation)

    assert await _storage().load_observation() == observation


@pytest.mark.asyncio
async def test_clearing_the_observation_keeps_the_outcomes() -> None:
    storage = _storage()
    await storage.save_observation(make_arrival_observation([(-60, 19.0)]))
    await storage.add_outcome(make_preheat_outcome(5.0), keep_after=ARRIVAL_SLOT_TIME)

    await storage.clear_observation()

    assert await _storage().load_observation() is None
    assert len(await _storage().load_outcomes()) == 1


@pytest.mark.asyncio
async def test_outcomes_survive_a_restart_and_old_ones_are_pruned() -> None:
    storage = _storage()
    old = make_preheat_outcome(0.0, days_ago=40)
    recent = make_preheat_outcome(-7.5, days_ago=2, exclusion=ArrivalExclusionReason.USER_CHANGE)
    await storage.add_outcome(old, keep_after=ARRIVAL_SLOT_TIME - timedelta(days=60))
    await storage.add_outcome(recent, keep_after=ARRIVAL_SLOT_TIME - timedelta(days=30))

    assert await _storage().load_outcomes() == (recent,)


@pytest.mark.asyncio
async def test_unreadable_entries_are_skipped() -> None:
    storage = _storage()
    await storage.add_outcome(make_preheat_outcome(3.0), keep_after=ARRIVAL_SLOT_TIME)
    key = next(iter(FakeStore.disk))
    FakeStore.disk[key]["outcomes"].append({"slot_time": "not a date"})
    FakeStore.disk[key]["observation"] = {"timeslot_id": "x"}

    reloaded = _storage()

    assert await reloaded.load_observation() is None
    assert len(await reloaded.load_outcomes()) == 1


@pytest.mark.asyncio
async def test_clearing_outcomes_forgets_them() -> None:
    storage = _storage()
    await storage.add_outcome(make_preheat_outcome(3.0), keep_after=ARRIVAL_SLOT_TIME)

    await storage.clear_outcomes()

    assert await _storage().load_outcomes() == ()


@pytest.mark.asyncio
async def test_the_learning_mode_of_a_preheat_survives_a_restart() -> None:
    """Each preheat keeps the mode learning used, to compare the modes on arrivals (#351)."""
    from dataclasses import replace

    from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
        CycleDetectionMode,
    )

    observation = replace(
        make_arrival_observation([(-60, 19.0)]), learning_mode=CycleDetectionMode.RISE_FIT
    )
    outcome = replace(make_preheat_outcome(5.0), learning_mode=CycleDetectionMode.RISE_FIT)
    await _storage().save_observation(observation)
    await _storage().add_outcome(outcome, keep_after=ARRIVAL_SLOT_TIME - timedelta(days=30))

    assert (await _storage().load_observation()).learning_mode is CycleDetectionMode.RISE_FIT
    (loaded,) = await _storage().load_outcomes()
    assert loaded.learning_mode is CycleDetectionMode.RISE_FIT


@pytest.mark.asyncio
async def test_a_preheat_stored_before_modes_were_chosen_was_driven_by_the_thresholds() -> None:
    from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
        CycleDetectionMode,
    )

    await _storage().add_outcome(
        make_preheat_outcome(5.0), keep_after=ARRIVAL_SLOT_TIME - timedelta(days=30)
    )
    raw = next(iter(FakeStore.disk.values()))
    for stored in raw["outcomes"]:
        stored.pop("learning_mode")

    (loaded,) = await _storage().load_outcomes()

    assert loaded.learning_mode is CycleDetectionMode.THRESHOLDS
