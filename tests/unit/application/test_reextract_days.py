"""Tests of explored days and of their re-extraction on request (#352)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from custom_components.intelligent_heating_pilot.application.heating_cycle_lifecycle_manager import (
    MAX_REEXTRACTED_DAYS,
    HeatingCycleLifecycleManager,
)
from custom_components.intelligent_heating_pilot.domain.interfaces.device_config_reader_interface import (
    DeviceConfig,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating import HeatingCycle
from custom_components.intelligent_heating_pilot.infrastructure.adapters.heating_cycle_storage import (
    HAHeatingCycleStorage,
)

DEVICE_ID = "entry_mezzanine"
RETENTION_DAYS = 30
STORE = (
    "custom_components.intelligent_heating_pilot.infrastructure.adapters."
    "heating_cycle_storage.HeatingCycleStore"
)


def _cycle(day: date, hour: int = 8, hours: float = 2) -> HeatingCycle:
    start = datetime.combine(day, time(hour), tzinfo=UTC)
    return HeatingCycle(
        device_id=DEVICE_ID,
        start_time=start,
        end_time=start + timedelta(hours=hours),
        target_temp=20.5,
        start_temp=18.3,
        end_temp=20.3,
    )


@pytest.fixture
def store() -> Mock:
    return Mock(async_load=AsyncMock(return_value=None), async_save=AsyncMock())


@pytest.fixture
def storage(store: Mock) -> HAHeatingCycleStorage:
    """The real storage adapter, over a store in memory."""
    with patch(STORE, return_value=store):
        return HAHeatingCycleStorage(Mock(), DEVICE_ID, RETENTION_DAYS)


@pytest.fixture
def detector() -> Mock:
    return Mock(extract_heating_cycles=AsyncMock(return_value=[]))


@pytest.fixture
def manager(storage: HAHeatingCycleStorage, detector: Mock) -> HeatingCycleLifecycleManager:
    return HeatingCycleLifecycleManager(
        device_config=DeviceConfig(
            device_id=DEVICE_ID,
            climate_entity_id="climate.mezzanine",
            scheduler_entities=["schedule.heating"],
            lhs_retention_days=RETENTION_DAYS,
        ),
        heating_cycle_service=detector,
        historical_adapters=[],
        heating_cycle_storage=storage,
        timer_scheduler=None,
        lhs_storage=None,
        lhs_lifecycle_manager=None,
    )


@pytest.fixture
def today(manager: HeatingCycleLifecycleManager) -> date:
    return manager._get_current_time_for_extraction(None).date()


async def _explored(storage: HAHeatingCycleStorage) -> set[date]:
    data = await storage.get_cache_data(DEVICE_ID)
    return set(data.explored_dates) if data else set()


async def _cycles(storage: HAHeatingCycleStorage) -> list[HeatingCycle]:
    data = await storage.get_cache_data(DEVICE_ID)
    return list(data.cycles) if data else []


async def _store(
    storage: HAHeatingCycleStorage, cycles: list[HeatingCycle], explored: Iterable[date]
) -> None:
    if cycles:
        await storage.append_cycles(DEVICE_ID, cycles, cycles[-1].end_time)
    await storage.append_explored_dates(DEVICE_ID, set(explored))


class TestExploredDays:
    @pytest.mark.asyncio
    async def test_today_is_never_explored(
        self, manager: HeatingCycleLifecycleManager, storage: HAHeatingCycleStorage, today: date
    ) -> None:
        """The daily refresh reads today too, but its evening is still to come."""
        yesterday = today - timedelta(days=1)

        await manager._on_period_explored(yesterday, today)
        await manager._on_period_explored(today, today + timedelta(days=1))

        assert await _explored(storage) == {yesterday}

    @pytest.mark.asyncio
    async def test_cycles_that_cannot_be_saved_leave_their_days_unexplored(
        self,
        manager: HeatingCycleLifecycleManager,
        storage: HAHeatingCycleStorage,
        store: Mock,
        detector: Mock,
        today: date,
    ) -> None:
        """The failure reaches the queue; the days are extracted by the next launch."""
        day = today - timedelta(days=2)
        detector.extract_heating_cycles.return_value = [_cycle(day)]
        store.async_save.side_effect = [OSError("disk full"), None, None]

        await manager._launch_extraction_for_ranges([(day, day)])
        await manager._extraction_task
        assert await _explored(storage) == set()

        await manager._launch_extraction_for_ranges([(day, day)])
        await manager._extraction_task
        assert await _explored(storage) == {day}
        assert len(await _cycles(storage)) == 1

    @pytest.mark.asyncio
    async def test_a_learning_failure_keeps_the_saved_cycles(
        self, manager: HeatingCycleLifecycleManager, storage: HAHeatingCycleStorage, today: date
    ) -> None:
        manager._trigger_lhs_cascade = AsyncMock(side_effect=RuntimeError("cascade"))

        await manager._on_cycles_extracted([_cycle(today - timedelta(days=1))])

        assert len(await _cycles(storage)) == 1


class TestReextractDays:
    @pytest.mark.asyncio
    async def test_the_lost_cycles_of_explored_days_are_recovered(
        self,
        manager: HeatingCycleLifecycleManager,
        storage: HAHeatingCycleStorage,
        detector: Mock,
        today: date,
    ) -> None:
        days = [today - timedelta(days=offset) for offset in (4, 3, 2)]
        before = _cycle(today - timedelta(days=5))
        await _store(storage, [before], [today - timedelta(days=5), *days])
        detector.extract_heating_cycles.return_value = [_cycle(d) for d in days[1:]]

        report = await manager.reextract_days(days[0], days[-1])

        assert (report.cycles_found, report.cycles_added, report.failed_days) == (2, 2, ())
        assert [c.start_time.date() for c in await _cycles(storage)] == [
            before.start_time.date(),
            *days[1:],
        ]
        assert await _explored(storage) == {today - timedelta(days=5), *days}

    @pytest.mark.asyncio
    async def test_a_stored_cycle_wins_over_one_found_again(
        self,
        manager: HeatingCycleLifecycleManager,
        storage: HAHeatingCycleStorage,
        detector: Mock,
        today: date,
    ) -> None:
        """Read alone, a day starts with the tail of the cycle that ran over midnight."""
        day = today - timedelta(days=2)
        overnight = _cycle(day - timedelta(days=1), hour=23, hours=3)
        morning = _cycle(day, hour=6)
        await _store(storage, [overnight, morning], [day])
        detector.extract_heating_cycles.return_value = [
            _cycle(day, hour=0),
            _cycle(day, hour=6),
            _cycle(day, hour=17),
        ]

        report = await manager.reextract_days(day, day)

        assert (report.cycles_found, report.cycles_added) == (3, 1)
        assert [c.start_time.hour for c in await _cycles(storage)] == [23, 6, 17]

    @pytest.mark.asyncio
    async def test_a_day_that_fails_is_reported_and_left_to_the_next_refresh(
        self,
        manager: HeatingCycleLifecycleManager,
        storage: HAHeatingCycleStorage,
        detector: Mock,
        today: date,
    ) -> None:
        good, bad = today - timedelta(days=3), today - timedelta(days=2)
        kept = _cycle(bad)
        await _store(storage, [kept], [good, bad])

        async def extract(start_time: datetime, end_time: datetime, **_: Any) -> list:
            if start_time.date() <= bad <= end_time.date():
                raise RuntimeError("unexpected reading")
            return []

        detector.extract_heating_cycles.side_effect = extract

        report = await manager.reextract_days(good, bad)

        assert report.failed_days == (bad,)
        assert await _explored(storage) == {good}
        assert len(await _cycles(storage)) == 1

    @pytest.mark.asyncio
    async def test_a_learning_reset_interrupts_it(
        self, manager: HeatingCycleLifecycleManager, detector: Mock, today: date
    ) -> None:
        """Otherwise it would store cycles right after the reset cleared them."""
        started = asyncio.Event()

        async def hang(**_: Any) -> list:
            started.set()
            await asyncio.Event().wait()
            return []

        detector.extract_heating_cycles.side_effect = hang
        day = today - timedelta(days=1)
        request = asyncio.create_task(manager.reextract_days(day, day))
        await started.wait()

        async with manager.pause_learning():
            pass

        with pytest.raises(RuntimeError, match="interrupted"):
            await request

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("first", "last", "message"),
        [
            (1, 2, "must not be after"),
            (1, 0, "Only finished days"),
            (MAX_REEXTRACTED_DAYS + 1, 1, "At most 14 days"),
            (RETENTION_DAYS + 1, RETENTION_DAYS, "Cycles are kept 30 days"),
        ],
    )
    async def test_periods_that_cannot_be_read_again(
        self,
        manager: HeatingCycleLifecycleManager,
        detector: Mock,
        today: date,
        first: int,
        last: int,
        message: str,
    ) -> None:
        with pytest.raises(ValueError, match=message):
            await manager.reextract_days(
                today - timedelta(days=first), today - timedelta(days=last)
            )
        detector.extract_heating_cycles.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_the_longest_period_is_accepted(
        self, manager: HeatingCycleLifecycleManager, storage: HAHeatingCycleStorage, today: date
    ) -> None:
        await manager.reextract_days(
            today - timedelta(days=MAX_REEXTRACTED_DAYS), today - timedelta(days=1)
        )

        assert len(await _explored(storage)) == MAX_REEXTRACTED_DAYS

    @pytest.mark.asyncio
    async def test_it_needs_a_storage(
        self, manager: HeatingCycleLifecycleManager, today: date
    ) -> None:
        manager._heating_cycle_storage = None
        day = today - timedelta(days=1)

        with pytest.raises(RuntimeError, match="not stored"):
            await manager.reextract_days(day, day)
