"""Tests for HACoolingSegmentStorage: the cooling segments of one IHP instance (#332)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from custom_components.intelligent_heating_pilot.infrastructure.adapters.cooling_segment_storage import (
    HACoolingSegmentStorage,
)
from tests.cooling_history import make_segment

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


def _storage() -> HACoolingSegmentStorage:
    return HACoolingSegmentStorage(Mock(), "entry_1")


async def test_segments_survive_a_restart_oldest_first() -> None:
    with_outdoor, without = make_segment(1), make_segment(0, hours=1, outdoor=None)

    await _storage().replace((with_outdoor, without))

    assert await _storage().load() == (without, with_outdoor)


async def test_nothing_is_stored_at_first() -> None:
    assert await _storage().load() == ()


async def test_an_unreadable_segment_is_skipped() -> None:
    await _storage().replace((make_segment(0), make_segment(1)))
    (stored,) = FakeStore.disk.values()
    stored["segments"][0]["end_reason"] = "something_else"

    assert await _storage().load() == (make_segment(1),)


async def test_a_failed_save_keeps_what_was_stored() -> None:
    storage = _storage()
    await storage.replace((make_segment(0),))

    with (
        patch.object(storage._store, "async_save", AsyncMock(side_effect=OSError)),
        pytest.raises(OSError),
    ):
        await storage.replace((make_segment(0), make_segment(1)))

    assert await storage.load() == (make_segment(0),)
