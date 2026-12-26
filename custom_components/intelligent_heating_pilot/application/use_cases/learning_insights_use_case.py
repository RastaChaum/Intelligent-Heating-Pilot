"""Read model of what an IHP instance learned and from which cycles (#329).

Read-only: nothing here queries the recorder or changes a learned value. The Lovelace card
and any custom dashboard read it through the WebSocket API.
"""

from __future__ import annotations

import logging
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from ...domain.constants import DEFAULT_LEARNED_SLOPE
from ...domain.services.contextual_lhs_calculator_service import ContextualLHSCalculatorService
from ...domain.services.cycle_exclusion_policy import exclusion_key, index_exclusions
from ...domain.services.cycle_record_format import (
    is_outdated_cycle_record,
    missing_cycle_information,
)
from ...domain.services.learning_cycle_filter import (
    CycleLearningVerdict,
    learning_verdict,
)
from ...domain.services.warming_anomaly import warming_limit
from ...domain.value_objects.contextual_lhs_by_hour import HOURS_PER_DAY
from ...domain.value_objects.cycle_detection_mode import CycleDetectionMode
from ...domain.value_objects.cycle_exclusion import CycleExclusion, CycleExclusionReason
from ...domain.value_objects.heating import HeatingCycle
from ...domain.value_objects.heating_rise import WarmingPeak
from ...domain.value_objects.preheat_arrival import PredictionConfidence, PreheatOutcome
from ...domain.value_objects.preheat_record import PreheatRecord

if TYPE_CHECKING:
    from ...domain.interfaces import ICycleExclusionStorage, IPreheatRecordStore
    from ..heating_cycle_lifecycle_manager import HeatingCycleLifecycleManager
    from ..lhs_lifecycle_manager import LhsLifecycleManager
    from .track_preheat_arrival_use_case import TrackPreheatArrivalUseCase

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class CycleInsight:
    """A stored cycle, with what learning makes of it.

    Attributes:
        cycle: The stored cycle, with the user's exclusion applied.
        contextual_hour: Hour (0-23) the cycle is learned under.
        verdict: Whether the cycle is learned from, and if not, why.
        exclusion_reason: Why the user excluded the cycle, None if it is not excluded.
        outdated_format: Whether the cycle was stored in an older format.
        missing_information: What the cycle misses because of that format.
    """

    cycle: HeatingCycle
    contextual_hour: int
    verdict: CycleLearningVerdict
    exclusion_reason: CycleExclusionReason | None
    outdated_format: bool
    missing_information: tuple[str, ...]


@dataclass(frozen=True)
class CyclesInsight:
    """Every stored cycle of an instance.

    Attributes:
        retention_days: How many days cycles are kept.
        cycles: The cycles, oldest first.
        warming_limit_per_hour: Peak warming in °C/h above which a cycle of the room is
            abnormal (#310), None until enough cycles tell what is usual.
    """

    retention_days: int
    cycles: tuple[CycleInsight, ...]
    warming_limit_per_hour: float | None = None

    def count(self, verdict: CycleLearningVerdict) -> int:
        """Return how many cycles have a verdict."""
        return sum(1 for insight in self.cycles if insight.verdict is verdict)

    @property
    def outdated_count(self) -> int:
        """Return how many cycles were stored in an older format."""
        return sum(1 for insight in self.cycles if insight.outdated_format)


@dataclass(frozen=True)
class HourSlopeInsight:
    """The learned slope of one hour and the cycles behind it.

    Attributes:
        hour: Hour of day (0-23).
        learned_lhs: Slope stored for the hour, the one anticipation reads; None if the
            hour falls back to the global slope.
        cycles: Stored cycles learned under the hour, used or not.
        learnable_cycles: Those of them learning uses.
        rejected: Whether the hour heated without any learnable cycle.
    """

    hour: int
    learned_lhs: float | None
    cycles: int
    learnable_cycles: int
    rejected: bool


@dataclass(frozen=True)
class SlopesInsight:
    """The learned slopes of an instance.

    Attributes:
        global_lhs: Global learned slope in °C/h.
        default_lhs: Slope used before anything is learned.
        hours: One entry per hour, 0 to 23.
    """

    global_lhs: float
    default_lhs: float
    hours: tuple[HourSlopeInsight, ...]


class LearningInsightsUseCase:
    """Tell what an instance learned, from which cycles, and why some are left out."""

    def __init__(
        self,
        device_id: str,
        heating_cycle_manager: HeatingCycleLifecycleManager,
        lhs_manager: LhsLifecycleManager,
        contextual_lhs_calculator: ContextualLHSCalculatorService,
        exclusion_storage: ICycleExclusionStorage,
        record_store: IPreheatRecordStore,
        arrival_tracker: TrackPreheatArrivalUseCase | None = None,
    ) -> None:
        """Initialize the use case.

        Args:
            device_id: Identifier the cycles and exclusions are stored under.
            heating_cycle_manager: Gives the stored cycles with exclusions applied, and how
                long they are kept.
            lhs_manager: Gives the learned global and hourly slopes.
            contextual_lhs_calculator: Files cycles under the hour learning uses.
            exclusion_storage: Tells why a cycle was excluded.
            record_store: Gives the stored preheat record.
            arrival_tracker: Gives the measured arrivals of driven preheats (#301).
        """
        self._device_id = device_id
        self._heating_cycle_manager = heating_cycle_manager
        self._lhs_manager = lhs_manager
        self._calculator = contextual_lhs_calculator
        self._exclusion_storage = exclusion_storage
        self._record_store = record_store
        self._arrival_tracker = arrival_tracker

    async def get_cycles(self) -> CyclesInsight:
        """Return every stored cycle with its learning verdict.

        Returns:
            The cycles, oldest first.
        """
        _LOGGER.debug("Entering LearningInsightsUseCase.get_cycles")
        cycles = await self._heating_cycle_manager.get_stored_cycles()
        exclusions = index_exclusions(await self._exclusion_storage.get_exclusions(self._device_id))
        insights = tuple(
            CycleInsight(
                cycle=cycle,
                contextual_hour=self._calculator.extract_hour_from_cycle(cycle),
                verdict=learning_verdict(cycle),
                exclusion_reason=self._exclusion_reason(cycle, exclusions),
                outdated_format=is_outdated_cycle_record(cycle),
                missing_information=missing_cycle_information(cycle),
            )
            for cycle in cycles
        )
        limit = warming_limit(cycles)
        _LOGGER.debug("Exiting LearningInsightsUseCase.get_cycles: %d cycles", len(insights))
        return CyclesInsight(
            retention_days=self._heating_cycle_manager.retention_days,
            cycles=insights,
            warming_limit_per_hour=(
                WarmingPeak(gain=limit, sensor_step=0.0).per_hour if limit is not None else None
            ),
        )

    @staticmethod
    def _exclusion_reason(
        cycle: HeatingCycle, exclusions: dict[datetime, CycleExclusion]
    ) -> CycleExclusionReason | None:
        """Return why a cycle is excluded, None if it is learned from or rejected otherwise."""
        exclusion = exclusions.get(exclusion_key(cycle.start_time))
        return exclusion.reason if cycle.excluded and exclusion is not None else None

    async def get_slopes(self) -> SlopesInsight:
        """Return the global slope and, for each hour, its slope and the cycles behind it.

        Returns:
            The learned slopes.
        """
        _LOGGER.debug("Entering LearningInsightsUseCase.get_slopes")
        cycles = await self._heating_cycle_manager.get_stored_cycles()
        by_hour = self._calculator.calculate_contextual_lhs_by_hour(cycles)
        hours_of_cycles = Counter(self._calculator.extract_hour_from_cycle(c) for c in cycles)
        learnable_hours = Counter(
            self._calculator.extract_hour_from_cycle(c)
            for c in cycles
            if learning_verdict(c) is CycleLearningVerdict.USED
        )
        hours = []
        for hour in range(HOURS_PER_DAY):
            hours.append(
                HourSlopeInsight(
                    hour=hour,
                    learned_lhs=await self._lhs_manager.get_learned_contextual_lhs(hour),
                    cycles=hours_of_cycles[hour],
                    learnable_cycles=learnable_hours[hour],
                    rejected=hour in by_hour.rejected_hours,
                )
            )
        return SlopesInsight(
            global_lhs=await self._lhs_manager.get_global_lhs(),
            default_lhs=DEFAULT_LEARNED_SLOPE,
            hours=tuple(hours),
        )

    async def get_preheat_records(self) -> tuple[PreheatRecord, ...]:
        """Return the preheats IHP is driving or drove last, newest first.

        IHP keeps one record per instance, cleared once the preheat is over.

        Returns:
            The stored record, if any.
        """
        record = await self._record_store.load()
        return (record,) if record is not None else ()

    async def get_preheat_outcomes(self) -> tuple[PreheatOutcome, ...]:
        """Return the measured arrivals of driven preheats, newest first (#301).

        Returns:
            The measured preheats kept within the retention; none without a tracker.
        """
        if self._arrival_tracker is None:
            return ()
        return await self._arrival_tracker.get_outcomes()

    async def get_prediction_confidence(self) -> PredictionConfidence | None:
        """Return the prediction confidence derived from those arrivals, None without a tracker."""
        if self._arrival_tracker is None:
            return None
        return await self._arrival_tracker.get_confidence()

    async def get_confidence_by_mode(self) -> dict[CycleDetectionMode, PredictionConfidence]:
        """Return the confidence of the preheats driven under each learning mode (#351)."""
        if self._arrival_tracker is None:
            return {}
        return await self._arrival_tracker.get_confidence_by_mode()
