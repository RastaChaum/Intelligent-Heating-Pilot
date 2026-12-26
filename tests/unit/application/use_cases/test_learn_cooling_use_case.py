"""Unit tests for learning the cooling of a room from its history (#332)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import timedelta

import pytest

from custom_components.intelligent_heating_pilot.application.use_cases import LearnCoolingUseCase
from custom_components.intelligent_heating_pilot.application.use_cases.learn_cooling_use_case import (
    merge_segments,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cooling import CoolingStatus
from tests.cooling_history import (
    STOP,
    FakeSunReader,
    InMemorySegmentStore,
    RoomHistory,
    make_segment,
)


class Room:
    """A use case over an in-memory store, with a clock."""

    def __init__(self, store: InMemorySegmentStore | None = None, retention: int = 30) -> None:
        self.store = store or InMemorySegmentStore()
        self.now = STOP + timedelta(days=5)
        self.announced = 0
        self.cooling = LearnCoolingUseCase(
            device_id="entry",
            store=self.store,
            sun_reader=FakeSunReader(),
            now=lambda: self.now,
            retention_days=lambda: retention,
            on_learned=self._announce,
        )

    def _announce(self) -> None:
        self.announced += 1

    async def read(self, history: RoomHistory, first: int, last: int) -> None:
        midnight = STOP.replace(hour=0)
        await self.cooling.learn_from_history(
            history.build(),
            midnight + timedelta(days=first),
            midnight + timedelta(days=last + 1) - timedelta(microseconds=1),
        )


def three_nights() -> RoomHistory:
    return RoomHistory().night(0).night(1).night(2)


async def test_three_nights_are_learned_and_announced() -> None:
    room = Room()

    await room.read(three_nights(), 0, 3)

    assert room.cooling.report.status is CoolingStatus.LEARNED
    assert room.cooling.report.segments_count == 3
    assert room.cooling.model is not None
    assert room.announced == 1


async def test_reading_the_same_history_again_changes_nothing() -> None:
    room = Room()
    await room.read(three_nights(), 0, 3)

    await room.read(three_nights(), 0, 3)

    assert room.store.saves == 1
    assert room.announced == 1


async def test_a_day_read_alone_does_not_shorten_a_known_night() -> None:
    room = Room()
    await room.read(RoomHistory().night(0), 0, 1)
    known = room.store.segments

    # The day alone holds the first two hours of the night
    await room.read(RoomHistory().night(0, hours=2, resume=False), 0, 0)

    assert room.store.segments == known


def test_the_longest_of_two_segments_is_kept_and_an_equal_one_replaced() -> None:
    short, long = make_segment(hours=2), make_segment(hours=6)
    again = replace(long, start_temp=20.1)

    assert merge_segments([short], [long]) == (long,)
    assert merge_segments([long], [short]) == (long,)
    assert merge_segments([long], [again]) == (again,)


async def test_the_night_under_way_is_completed_later() -> None:
    room = Room()
    room.now = STOP + timedelta(hours=2)
    await room.read(RoomHistory().night(0, hours=2, resume=False), 0, 0)
    # The clock is at midnight: the day read does not go further
    assert room.store.segments[0].duration_minutes == pytest.approx(120, abs=0.1)

    room.now = STOP + timedelta(days=1)
    await room.read(RoomHistory().night(0), 0, 1)

    (segment,) = room.store.segments
    assert segment.duration_minutes == 240


async def test_a_period_in_the_future_is_ignored() -> None:
    room = Room()
    room.now = STOP - timedelta(days=3)

    await room.read(three_nights(), 0, 3)

    assert room.store.segments == ()


async def test_segments_leave_with_the_retention() -> None:
    old = make_segment(night=-40)
    room = Room(InMemorySegmentStore([old]))

    await room.cooling.restore()
    assert room.cooling.report.segments_count == 0

    await room.read(RoomHistory().night(0), 0, 1)
    assert old not in room.store.segments


async def test_a_restart_learns_from_the_stored_segments() -> None:
    room = Room(InMemorySegmentStore([make_segment(n) for n in range(3)]))

    await room.cooling.restore()

    assert room.cooling.report.status is CoolingStatus.LEARNED


async def test_a_reset_forgets_the_segments() -> None:
    room = Room()
    await room.read(three_nights(), 0, 3)

    await room.cooling.reset()

    assert room.store.segments == ()
    assert room.cooling.model is None
    assert room.cooling.report.status is CoolingStatus.NO_SEGMENT
    assert room.announced == 2


async def test_a_failed_save_is_raised_and_leaves_the_model_alone() -> None:
    room = Room()
    room.store.fails = True

    with pytest.raises(OSError, match="No space"):
        await room.read(three_nights(), 0, 3)

    assert room.cooling.model is None


async def test_periods_extracted_together_do_not_lose_each_other() -> None:
    class SlowStore(InMemorySegmentStore):
        async def load(self):  # type: ignore[no-untyped-def]
            segments = await super().load()
            await asyncio.sleep(0)
            return segments

    room = Room(SlowStore())
    await asyncio.gather(*(room.read(RoomHistory().night(n), n, n + 1) for n in range(3)))

    assert len(room.store.segments) == 3
