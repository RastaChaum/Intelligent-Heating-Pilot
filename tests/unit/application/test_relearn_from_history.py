"""Tests of explored days and of relearning from the recorder history (#352)."""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, time, timedelta
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

import pytest

from custom_components.intelligent_heating_pilot.application.heating_cycle_lifecycle_manager import (
    HeatingCycleLifecycleManager,
)
from custom_components.intelligent_heating_pilot.domain.interfaces.device_config_reader_interface import (
    DeviceConfig,
)
from custom_components.intelligent_heating_pilot.domain.interfaces.heating_cycle_service_interface import (
    MissingHistoryError,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating import HeatingCycle
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.heating_cycle_storage import (
    HAHeatingCycleStorage,
)

DEVICE_ID = "entry_mezzanine"
RETENTION_DAYS = 30
STORE = (
    "custom_components.intelligent_heating_pilot.infrastructure.adapters."
    "heating_cycle_storage.HeatingCycleStore"
)
QUEUE_YIELD = (
    "custom_components.intelligent_heating_pilot.infrastructure.adapters."
    "recording_extraction_queue.QUEUE_YIELD_SECONDS"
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


class _Recorder:
    """History adapter of a recorder that purged everything before a moment."""

    def __init__(self, oldest: datetime) -> None:
        self.oldest = oldest

    async def fetch_all_historical_data(
        self, entity_id: str, start_time: datetime, end_time: datetime
    ) -> HistoricalDataSet:
        first = max(start_time, self.oldest)
        if first > end_time:
            return HistoricalDataSet(data={})
        return HistoricalDataSet(
            data={
                key: [HistoricalMeasurement(first, value, {}, entity_id)]
                for key, value in (
                    (HistoricalDataKey.INDOOR_TEMP, 18.0),
                    (HistoricalDataKey.TARGET_TEMP, 20.0),
                    (HistoricalDataKey.HEATING_STATE, "off"),
                )
            }
        )


class TestRelearnFromHistory:
    """Every day is read again; only a cycle whose history still exists is replaced."""

    @pytest.fixture(autouse=True)
    def _no_pause(self) -> Iterator[None]:
        with patch(QUEUE_YIELD, 0):
            yield

    @pytest.fixture
    def recorder(self, manager: HeatingCycleLifecycleManager, today: date) -> _Recorder:
        """The recorder has ten days, the oldest one from noon."""
        recorder = _Recorder(datetime.combine(today - timedelta(days=10), time(12), tzinfo=UTC))
        manager._historical_adapters = [recorder]
        return recorder

    @staticmethod
    def _finds(detector: Mock, cycles: list[HeatingCycle]) -> None:
        async def extract(
            history_data_set: HistoricalDataSet,
            start_time: datetime,
            end_time: datetime,
            **_: Any,
        ) -> list[HeatingCycle]:
            if not history_data_set.data:
                raise MissingHistoryError("purged")
            return [c for c in cycles if start_time <= c.start_time <= end_time]

        detector.extract_heating_cycles.side_effect = extract

    @staticmethod
    async def _relearn(manager: HeatingCycleLifecycleManager) -> None:
        await manager.forget_explored_history()
        await manager.refresh_heating_cycle_cache(whole_history=True)
        await manager._extraction_task

    @pytest.mark.asyncio
    async def test_lost_cycles_come_back_and_older_ones_are_kept(
        self,
        manager: HeatingCycleLifecycleManager,
        storage: HAHeatingCycleStorage,
        recorder: _Recorder,
        detector: Mock,
        today: date,
    ) -> None:
        purged, half_purged, lost = (_cycle(today - timedelta(days=d)) for d in (20, 10, 5))
        every_day = [today - timedelta(days=d) for d in range(1, RETENTION_DAYS + 1)]
        await _store(storage, [purged, half_purged], every_day)
        self._finds(detector, [lost])

        await self._relearn(manager)

        assert [c.start_time for c in await _cycles(storage)] == [
            c.start_time for c in (purged, half_purged, lost)
        ]
        assert await _explored(storage) >= set(every_day)

    @pytest.mark.asyncio
    async def test_a_cycle_whose_history_was_read_again_is_replaced(
        self,
        manager: HeatingCycleLifecycleManager,
        storage: HAHeatingCycleStorage,
        recorder: _Recorder,
        detector: Mock,
        today: date,
    ) -> None:
        day = today - timedelta(days=3)
        await _store(storage, [_cycle(day, hour=7, hours=1)], [day])
        self._finds(detector, [_cycle(day, hour=8, hours=3)])

        await self._relearn(manager)

        assert [(c.start_time.hour, c.end_time.hour) for c in await _cycles(storage)] == [(8, 11)]

    @pytest.mark.asyncio
    async def test_a_failure_removes_no_cycle_and_is_retried(
        self,
        manager: HeatingCycleLifecycleManager,
        storage: HAHeatingCycleStorage,
        recorder: _Recorder,
        detector: Mock,
        today: date,
    ) -> None:
        day = today - timedelta(days=3)
        await _store(storage, [_cycle(day)], [day])
        detector.extract_heating_cycles.side_effect = RuntimeError("unexpected reading")

        await self._relearn(manager)

        assert len(await _cycles(storage)) == 1
        assert day not in await _explored(storage)

    @pytest.mark.asyncio
    async def test_the_deferred_startup_extraction_does_not_interrupt_it(
        self, manager: HeatingCycleLifecycleManager, recorder: _Recorder, detector: Mock
    ) -> None:
        await manager.refresh_heating_cycle_cache(whole_history=True)
        relearning = manager._extraction_task

        await manager.refresh_heating_cycle_cache()

        assert manager._extraction_task is relearning
        await relearning
