"""Unit tests for TrackPreheatArrivalUseCase: one observation per driven preheat (#301)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from custom_components.intelligent_heating_pilot.application.use_cases import (
    TrackPreheatArrivalUseCase,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import (
    ArrivalExclusionReason,
    ScheduledTimeslot,
)
from tests.arrival_store import InMemoryArrivalStore
from tests.unit.domain.fixtures import make_preheat_outcome

SLOT = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)
SLOT_ID = "schedule.living_07:00"
OTHER_ID = "schedule.living_18:00"


def _slot(timeslot_id: str = SLOT_ID, at: datetime = SLOT) -> ScheduledTimeslot:
    return ScheduledTimeslot(
        target_time=at, target_temp=20.0, timeslot_id=timeslot_id, scheduler_entity="schedule.x"
    )


class Clock:
    """A settable clock, relative to the slot."""

    def __init__(self) -> None:
        self.now = SLOT - timedelta(hours=2)

    def at(self, minutes: float) -> None:
        self.now = SLOT + timedelta(minutes=minutes)

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def store() -> InMemoryArrivalStore:
    return InMemoryArrivalStore()


@pytest.fixture
def reader() -> Mock:
    reader = Mock()
    reader.is_heating_disturbed.return_value = False
    return reader


@pytest.fixture
def tracker(store: InMemoryArrivalStore, reader: Mock, clock: Clock) -> TrackPreheatArrivalUseCase:
    return TrackPreheatArrivalUseCase(
        store=store, climate_reader=reader, now=clock, retention_days=30
    )


async def _cycle(
    tracker: TrackPreheatArrivalUseCase,
    reader: Mock,
    clock: Clock,
    minutes: float,
    temp: float | None,
    driven: bool = True,
    next_id: str | None = SLOT_ID,
    ihp_enabled: bool = True,
) -> None:
    """Run one anticipation cycle, the room sensor reading ``temp``."""
    clock.at(minutes)
    reader.get_measured_temperature.return_value = temp
    await tracker.follow(
        driven_slot=_slot() if driven else None,
        next_slot_id=next_id,
        slope=1.0,
        ihp_enabled=ihp_enabled,
    )


@pytest.mark.asyncio
async def test_a_driven_preheat_arriving_early_is_recorded_at_its_slot(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0)
    await _cycle(tracker, reader, clock, -10, 20.0)
    assert store.outcomes == []

    await _cycle(tracker, reader, clock, 0, 20.0, driven=False, next_id=OTHER_ID)

    (outcome,) = store.outcomes
    assert outcome.reached
    assert outcome.error_minutes == pytest.approx(-10.0)
    assert store.observation is None


@pytest.mark.asyncio
async def test_the_arrival_is_read_from_the_room_sensor(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    """06/12: the sensor read 20.0 at 09:09:33 for a 09:15 slot, the smoothed value 19.8 (#359)."""
    await _cycle(tracker, reader, clock, -30, 19.8)
    await _cycle(tracker, reader, clock, -5.45, 20.0)
    await _cycle(tracker, reader, clock, 0, 20.0, driven=False, next_id=OTHER_ID)

    (outcome,) = store.outcomes
    assert outcome.reached
    assert outcome.error_minutes == pytest.approx(-5.45)
    assert outcome.gap_at_slot_c == 0.0


@pytest.mark.asyncio
async def test_a_late_room_is_watched_after_its_slot(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0)
    await _cycle(tracker, reader, clock, 1, 19.5, driven=False, next_id=OTHER_ID)
    assert store.outcomes == []

    await _cycle(tracker, reader, clock, 25, 19.9, driven=False, next_id=OTHER_ID)

    (outcome,) = store.outcomes
    assert outcome.error_minutes == pytest.approx(25.0)


@pytest.mark.asyncio
async def test_a_compute_only_preheat_is_not_measured(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0, driven=False)
    await _cycle(tracker, reader, clock, 90, 20.0, driven=False, next_id=OTHER_ID)

    assert store.outcomes == []
    assert store.observation is None


@pytest.mark.asyncio
async def test_a_slot_no_longer_next_before_its_time_records_nothing(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0)

    await _cycle(tracker, reader, clock, -50, 19.2, driven=False, next_id=OTHER_ID)

    assert store.observation is None
    await _cycle(tracker, reader, clock, 90, 20.0, driven=False, next_id=OTHER_ID)
    assert store.outcomes == []


@pytest.mark.asyncio
async def test_switching_ihp_off_before_the_slot_records_nothing(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0)

    await _cycle(tracker, reader, clock, -50, 19.2, driven=False, ihp_enabled=False)

    assert store.observation is None


@pytest.mark.asyncio
async def test_a_postponed_preheat_goes_on_being_measured(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -90, 19.0)
    await _cycle(tracker, reader, clock, -60, 19.5, driven=False)  # postponed: still the next slot
    await _cycle(tracker, reader, clock, -20, 19.6)  # started again
    await _cycle(tracker, reader, clock, 0, 20.0, driven=False, next_id=OTHER_ID)

    (outcome,) = store.outcomes
    assert outcome.started_at == SLOT - timedelta(minutes=90)


@pytest.mark.asyncio
async def test_a_user_change_before_arrival_leaves_the_preheat_out(
    tracker: TrackPreheatArrivalUseCase,
    store: InMemoryArrivalStore,
    clock: Clock,
    caplog,
    reader: Mock,
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0)

    tracker.note_user_change()
    with caplog.at_level(logging.INFO):
        await _cycle(tracker, reader, clock, -30, 19.4)
    await _cycle(tracker, reader, clock, 0, 20.0, driven=False, next_id=OTHER_ID)

    (outcome,) = store.outcomes
    assert outcome.exclusion is ArrivalExclusionReason.USER_CHANGE
    assert "changed by a user" in caplog.text
    assert (await tracker.get_confidence()).preheats_count == 0


@pytest.mark.asyncio
async def test_a_user_change_after_arrival_does_not_count(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 20.0)

    tracker.note_user_change()
    await _cycle(tracker, reader, clock, -30, 20.1)
    await _cycle(tracker, reader, clock, 0, 20.1, driven=False, next_id=OTHER_ID)

    assert store.outcomes[0].counts


@pytest.mark.asyncio
async def test_a_disturbance_before_arrival_leaves_the_preheat_out(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0)
    reader.is_heating_disturbed.return_value = True
    await _cycle(tracker, reader, clock, -40, 18.8)
    reader.is_heating_disturbed.return_value = False
    await _cycle(tracker, reader, clock, 0, 20.0, driven=False, next_id=OTHER_ID)

    assert store.outcomes[0].exclusion is ArrivalExclusionReason.DISTURBANCE


@pytest.mark.asyncio
async def test_a_new_preheat_measures_the_one_still_watched(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0)
    await _cycle(tracker, reader, clock, 10, 19.5, driven=False, next_id=OTHER_ID)

    clock.at(20)
    reader.get_measured_temperature.return_value = 19.6
    await tracker.follow(_slot(OTHER_ID, SLOT + timedelta(hours=1)), OTHER_ID, 1.0, True)

    (outcome,) = store.outcomes
    assert not outcome.reached
    # 19.0 was in force at the slot: 0.9 °C to the level at 1 °C/h, more than the 20 min watched
    assert outcome.error_minutes == pytest.approx(54.0)
    assert store.observation is not None
    assert store.observation.timeslot_id == OTHER_ID


@pytest.mark.asyncio
async def test_a_moved_slot_keeps_its_readings(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0)

    clock.at(-30)
    moved = _slot(at=SLOT + timedelta(minutes=15))
    reader.get_measured_temperature.return_value = 19.5
    await tracker.follow(moved, SLOT_ID, 1.0, True)

    assert store.observation is not None
    assert store.observation.slot_time == moved.target_time
    assert len(store.observation.readings) == 2


@pytest.mark.asyncio
async def test_an_unchanged_reading_is_not_saved_again(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, 19.0)
    saves = store.saves

    await _cycle(tracker, reader, clock, -55, 19.0)

    assert store.saves == saves


@pytest.mark.asyncio
async def test_no_reading_records_nothing(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock, reader: Mock
) -> None:
    await _cycle(tracker, reader, clock, -60, None)
    await _cycle(tracker, reader, clock, 61, None, driven=False, next_id=OTHER_ID)

    assert store.outcomes == []
    assert store.observation is None


@pytest.mark.asyncio
async def test_old_outcomes_are_not_reported_and_reset_clears_everything(
    store: InMemoryArrivalStore, reader: Mock, clock: Clock
) -> None:
    clock.at(0)
    store.outcomes = [
        make_preheat_outcome(0.0, days_ago=40, now=clock.now),
        make_preheat_outcome(5.0, days_ago=1, now=clock.now),
    ]
    tracker = TrackPreheatArrivalUseCase(store, reader, clock, retention_days=30)

    outcomes = await tracker.get_outcomes()
    confidence = await tracker.get_confidence()

    assert [o.error_minutes for o in outcomes] == [5.0]
    assert confidence.preheats_count == 1
    await tracker.reset()
    assert store.outcomes == []
    assert (await tracker.get_confidence()).confidence is None


# ---------------------------------------------------------------------------
# Learning modes compared on arrivals (#351)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_preheat_counts_for_the_mode_it_started_under(
    store: InMemoryArrivalStore, reader: Mock, clock: Clock
) -> None:
    from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
        CycleDetectionMode,
    )

    mode = {"now": CycleDetectionMode.RISE_FIT}
    tracker = TrackPreheatArrivalUseCase(
        store=store,
        climate_reader=reader,
        now=clock,
        retention_days=30,
        learning_mode=lambda: mode["now"],
    )
    await _cycle(tracker, reader, clock, -60, 19.0)
    mode["now"] = CycleDetectionMode.THRESHOLDS
    await _cycle(tracker, reader, clock, -10, 20.0)
    await _cycle(tracker, reader, clock, 0, 20.0, driven=False, next_id=OTHER_ID)

    (outcome,) = store.outcomes
    assert outcome.learning_mode is CycleDetectionMode.RISE_FIT


@pytest.mark.asyncio
async def test_the_confidence_is_given_per_learning_mode(
    tracker: TrackPreheatArrivalUseCase, store: InMemoryArrivalStore, clock: Clock
) -> None:
    from dataclasses import replace

    from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
        CycleDetectionMode,
    )

    clock.at(0)
    now = clock()
    store.outcomes = [
        make_preheat_outcome(2.0, days_ago=3, now=now),
        make_preheat_outcome(40.0, days_ago=2, now=now),
        replace(
            make_preheat_outcome(-1.0, days_ago=1, now=now),
            learning_mode=CycleDetectionMode.RISE_FIT,
        ),
    ]

    by_mode = await tracker.get_confidence_by_mode()

    assert set(by_mode) == {CycleDetectionMode.THRESHOLDS, CycleDetectionMode.RISE_FIT}
    assert by_mode[CycleDetectionMode.THRESHOLDS].preheats_count == 2
    assert by_mode[CycleDetectionMode.RISE_FIT].preheats_count == 1
    assert by_mode[CycleDetectionMode.THRESHOLDS].median_error_minutes == pytest.approx(21.0)
    assert by_mode[CycleDetectionMode.RISE_FIT].median_error_minutes == pytest.approx(-1.0)
