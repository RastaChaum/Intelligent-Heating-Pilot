"""Learning stack of one IHP device over in-memory storage, for the card's read model (#329).

The lifecycle managers, calculators and use cases are the real ones; only the storage is
replaced, so tests see what learning really makes of stored cycles and exclusions.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock, Mock

from custom_components.intelligent_heating_pilot.application.heating_cycle_lifecycle_manager import (
    HeatingCycleLifecycleManager,
)
from custom_components.intelligent_heating_pilot.application.lhs_lifecycle_manager import (
    LhsLifecycleManager,
)
from custom_components.intelligent_heating_pilot.application.use_cases import (
    LearningInsightsUseCase,
    ManageCycleExclusionsUseCase,
    TrackPreheatArrivalUseCase,
)
from custom_components.intelligent_heating_pilot.domain.interfaces import ICycleExclusionStorage
from custom_components.intelligent_heating_pilot.domain.interfaces.device_config_reader_interface import (
    DeviceConfig,
)
from custom_components.intelligent_heating_pilot.domain.services import (
    ContextualLHSCalculatorService,
    GlobalLHSCalculatorService,
)
from custom_components.intelligent_heating_pilot.domain.services.cycle_exclusion_policy import (
    exclusion_key,
    index_exclusions,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import (
    CycleExclusion,
    HeatingCycle,
    HeatingCycleCacheData,
    PreheatOutcome,
    PreheatRecord,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.lhs_cache_entry import (
    LHSCacheEntry,
)
from tests.arrival_store import InMemoryArrivalStore

DEVICE_ID = "entry_bedroom"
RETENTION_DAYS = 30
# "Now" of the arrival measurements of the stack
STACK_NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


class InMemoryCycleStorage:
    """The stored cycles of one device; re-extraction replaces them like the real store."""

    def __init__(self, cycles: Iterable[HeatingCycle] = ()) -> None:
        self.cycles: list[HeatingCycle] = list(cycles)

    async def get_cache_data(self, device_id: str) -> HeatingCycleCacheData | None:
        return HeatingCycleCacheData(
            device_id=device_id,
            cycles=tuple(self.cycles),
            last_search_time=datetime(2026, 12, 1, tzinfo=UTC),
            retention_days=RETENTION_DAYS,
        )

    async def prune_old_cycles(self, device_id: str, reference_time: datetime) -> bool:
        return False

    async def append_explored_dates(self, device_id: str, explored_dates: set[date]) -> None:
        return None


class InMemoryExclusionStorage(ICycleExclusionStorage):
    """Exclusions kept in a dict, with the matching rules of the real store."""

    def __init__(self) -> None:
        self.by_device: dict[str, dict[datetime, CycleExclusion]] = {}

    async def get_exclusions(self, device_id: str) -> tuple[CycleExclusion, ...]:
        return tuple(self.by_device.get(device_id, {}).values())

    async def add_exclusions(self, device_id: str, exclusions: Iterable[CycleExclusion]) -> int:
        current = self.by_device.setdefault(device_id, {})
        changed = 0
        for exclusion in exclusions:
            key = exclusion_key(exclusion.start_time)
            if current.get(key) != CycleExclusion(key, exclusion.reason):
                current[key] = CycleExclusion(key, exclusion.reason)
                changed += 1
        return changed

    async def remove_exclusions(self, device_id: str, start_times: Iterable[datetime]) -> int:
        current = index_exclusions(await self.get_exclusions(device_id))
        removed = sum(1 for t in start_times if current.pop(exclusion_key(t), None))
        self.by_device[device_id] = current
        return removed

    async def prune_exclusions(self, device_id: str, before: datetime) -> int:
        current = self.by_device.get(device_id, {})
        kept = {k: e for k, e in current.items() if k >= exclusion_key(before)}
        self.by_device[device_id] = kept
        return len(current) - len(kept)


class InMemoryLhsStorage:
    """Learned slopes and dead time kept in memory."""

    def __init__(self) -> None:
        self.global_lhs: LHSCacheEntry | None = None
        self.contextual: dict[int, LHSCacheEntry] = {}
        self.dead_time: float | None = None

    async def get_cached_global_lhs(self) -> LHSCacheEntry | None:
        return self.global_lhs

    async def set_cached_global_lhs(self, value: float, updated_at: datetime) -> None:
        self.global_lhs = LHSCacheEntry(value=value, updated_at=updated_at)

    async def get_cached_contextual_lhs(self, hour: int) -> LHSCacheEntry | None:
        return self.contextual.get(hour)

    async def set_cached_contextual_lhs(
        self, hour: int, value: float, updated_at: datetime
    ) -> None:
        self.contextual[hour] = LHSCacheEntry(value=value, updated_at=updated_at, hour=hour)

    async def delete_cached_contextual_lhs(self, hour: int) -> None:
        self.contextual.pop(hour, None)

    async def get_learned_dead_time(self) -> float | None:
        return self.dead_time

    async def set_learned_dead_time(self, dead_time: float | None) -> None:
        self.dead_time = dead_time


class InMemoryRecordStore:
    """The preheat record of one device."""

    def __init__(self, record: PreheatRecord | None = None) -> None:
        self.record = record

    async def load(self) -> PreheatRecord | None:
        return self.record


@dataclass
class LearningStack:
    """A device's learning, read model and exclusions, wired like HeatingApplication does."""

    cycle_storage: InMemoryCycleStorage
    exclusion_storage: InMemoryExclusionStorage
    lhs_storage: InMemoryLhsStorage
    record_store: InMemoryRecordStore
    arrival_store: InMemoryArrivalStore
    heating_cycle_manager: HeatingCycleLifecycleManager
    lhs_manager: LhsLifecycleManager
    insights: LearningInsightsUseCase
    exclusions: ManageCycleExclusionsUseCase
    on_learning_changed: AsyncMock = field(default_factory=AsyncMock)

    async def relearn(self) -> None:
        """Learn from the stored cycles, as an extraction does."""
        await self.heating_cycle_manager.relearn_from_stored_cycles()


def build_learning_stack(
    cycles: Iterable[HeatingCycle] = (),
    record: PreheatRecord | None = None,
    outcomes: Iterable[PreheatOutcome] = (),
) -> LearningStack:
    """Wire the real managers and use cases over in-memory storage."""
    arrival_store = InMemoryArrivalStore(outcomes)
    arrival_tracker = TrackPreheatArrivalUseCase(
        store=arrival_store,
        climate_reader=Mock(),
        now=lambda: STACK_NOW,
        retention_days=RETENTION_DAYS,
    )
    cycle_storage = InMemoryCycleStorage(cycles)
    exclusion_storage = InMemoryExclusionStorage()
    lhs_storage = InMemoryLhsStorage()
    record_store = InMemoryRecordStore(record)
    calculator = ContextualLHSCalculatorService(local_tz=UTC)
    lhs_manager = LhsLifecycleManager(
        model_storage=lhs_storage,  # type: ignore[arg-type]
        global_lhs_calculator=GlobalLHSCalculatorService(),
        contextual_lhs_calculator=calculator,
    )
    config = DeviceConfig(
        device_id=DEVICE_ID,
        climate_entity_id="climate.bedroom",
        scheduler_entities=["switch.schedule_bedroom"],
        lhs_retention_days=RETENTION_DAYS,
        auto_learning=True,
    )
    manager = HeatingCycleLifecycleManager(
        device_config=config,
        heating_cycle_service=AsyncMock(),
        historical_adapters=[],
        heating_cycle_storage=cycle_storage,  # type: ignore[arg-type]
        timer_scheduler=None,
        lhs_storage=lhs_storage,  # type: ignore[arg-type]
        lhs_lifecycle_manager=lhs_manager,
        cycle_exclusion_storage=exclusion_storage,
    )
    on_changed = AsyncMock()
    return LearningStack(
        cycle_storage=cycle_storage,
        exclusion_storage=exclusion_storage,
        lhs_storage=lhs_storage,
        record_store=record_store,
        arrival_store=arrival_store,
        heating_cycle_manager=manager,
        lhs_manager=lhs_manager,
        insights=LearningInsightsUseCase(
            device_id=DEVICE_ID,
            heating_cycle_manager=manager,
            lhs_manager=lhs_manager,
            contextual_lhs_calculator=calculator,
            exclusion_storage=exclusion_storage,
            record_store=record_store,  # type: ignore[arg-type]
            arrival_tracker=arrival_tracker,
        ),
        exclusions=ManageCycleExclusionsUseCase(
            device_id=DEVICE_ID,
            exclusion_storage=exclusion_storage,
            heating_cycle_manager=manager,
            on_learning_changed=on_changed,
        ),
        on_learning_changed=on_changed,
    )
