"""Compare the cycle detection modes on any period of the recorder (#351).

The card asks which cycles each mode detects on the period it shows. The history is read
live from the recorder and every mode runs on the same data; nothing is stored and learning
is not changed. The mode IHP learns from has the user's exclusions applied, so its cycles read
as in the list of stored cycles.
"""

from __future__ import annotations

import logging
import statistics
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta

from ...domain.interfaces import ICycleExclusionStorage, IHeatingCycleService
from ...domain.services.contextual_lhs_calculator_service import ContextualLHSCalculatorService
from ...domain.services.cycle_exclusion_policy import apply_exclusions
from ...domain.services.learning_cycle_filter import CycleLearningVerdict, learning_verdict
from ...domain.services.warming_anomaly import mark_abnormal_warming, warming_limit
from ...domain.value_objects.cycle_detection_mode import CycleDetectionMode
from ...domain.value_objects.heating import HeatingCycle
from ...domain.value_objects.historical_data import HistoricalDataSet
from .learning_insights_use_case import CycleInsight

_LOGGER = logging.getLogger(__name__)

# Longest period compared at once: a recorder read of two weeks of one climate is what an
# extraction task reads at most with a long task range
MAX_COMPARED_DAYS = 14

HistoryReader = Callable[[datetime, datetime], Awaitable[HistoricalDataSet]]


@dataclass(frozen=True)
class DetectionSummary:
    """What one mode detects on the period, to compare the modes at a glance.

    Attributes:
        mode: The detection mode.
        total: Cycles detected.
        used: Those learning would use.
        median_slope: Median heating slope of the used cycles, in °C/h.
        median_dead_time_minutes: Median dead time of the used cycles.
        reasons: How many cycles have each learning verdict.
    """

    mode: CycleDetectionMode
    total: int
    used: int
    median_slope: float | None
    median_dead_time_minutes: float | None
    reasons: dict[str, int]


@dataclass(frozen=True)
class DetectionComparison:
    """The cycles one mode detects on a period, and a summary of every mode.

    Attributes:
        start_time: Start of the period.
        end_time: End of the period.
        mode: The mode whose cycles are listed.
        learning_mode: The mode IHP learns from.
        cycles: The cycles of ``mode``, oldest first, with their verdict.
        summaries: One summary per mode, in the order of ``CycleDetectionMode``.
    """

    start_time: datetime
    end_time: datetime
    mode: CycleDetectionMode
    learning_mode: CycleDetectionMode
    cycles: tuple[CycleInsight, ...]
    summaries: tuple[DetectionSummary, ...]


class CompareCycleDetectionUseCase:
    """Run every detection mode on a period of the recorder and compare what they find."""

    def __init__(
        self,
        device_id: str,
        read_history: HistoryReader,
        detectors: Mapping[CycleDetectionMode, IHeatingCycleService],
        learning_mode: Callable[[], CycleDetectionMode],
        contextual_lhs_calculator: ContextualLHSCalculatorService,
        exclusion_storage: ICycleExclusionStorage,
        stored_cycles: Callable[[], Awaitable[list[HeatingCycle]]] | None = None,
    ) -> None:
        """Initialize the use case.

        Args:
            device_id: Identifier the cycles and exclusions belong to.
            read_history: Reads the device's history of a period from the recorder.
            detectors: The detection modes that can be compared, by mode.
            learning_mode: The mode IHP learns from now; it can change at run time.
            contextual_lhs_calculator: Files cycles under the hour learning uses.
            exclusion_storage: The user's exclusions, applied to the learning mode.
            stored_cycles: The cycles IHP learned from, telling how fast the room usually
                warms (#310); a period alone is judged against itself.
        """
        self._device_id = device_id
        self._read_history = read_history
        self._detectors = dict(detectors)
        self._learning_mode = learning_mode
        self._calculator = contextual_lhs_calculator
        self._exclusion_storage = exclusion_storage
        self._stored_cycles = stored_cycles

    @property
    def modes(self) -> tuple[CycleDetectionMode, ...]:
        """The modes that can be compared."""
        return tuple(mode for mode in CycleDetectionMode if mode in self._detectors)

    @property
    def learning_mode(self) -> CycleDetectionMode:
        """The mode IHP learns from."""
        return self._learning_mode()

    async def compare(
        self, start_time: datetime, end_time: datetime, mode: CycleDetectionMode
    ) -> DetectionComparison:
        """Detect the cycles of a period with every mode.

        Args:
            start_time: Start of the period.
            end_time: End of the period, at most ``MAX_COMPARED_DAYS`` after its start.
            mode: The mode whose cycles are listed.

        Returns:
            The cycles of ``mode`` and a summary of every mode.

        Raises:
            ValueError: If the mode is unknown or the period is empty or too long.
        """
        self._check(start_time, end_time, mode)
        _LOGGER.debug(
            "Comparing cycle detection of %s from %s to %s", self._device_id, start_time, end_time
        )
        history = await self._read_history(start_time, end_time)
        detected = {
            candidate: await self._detect(candidate, history, start_time, end_time)
            for candidate in self.modes
        }
        return DetectionComparison(
            start_time=start_time,
            end_time=end_time,
            mode=mode,
            learning_mode=self.learning_mode,
            cycles=tuple(self._insight(cycle) for cycle in detected[mode]),
            summaries=tuple(_summary(candidate, detected[candidate]) for candidate in self.modes),
        )

    def _check(self, start_time: datetime, end_time: datetime, mode: CycleDetectionMode) -> None:
        if mode not in self._detectors:
            raise ValueError(f"Unknown cycle detection mode: {mode.value}")
        if end_time <= start_time:
            raise ValueError("The period must end after it starts")
        if end_time - start_time > timedelta(days=MAX_COMPARED_DAYS):
            raise ValueError(f"The period cannot be longer than {MAX_COMPARED_DAYS} days")

    async def _detect(
        self,
        mode: CycleDetectionMode,
        history: HistoricalDataSet,
        start_time: datetime,
        end_time: datetime,
    ) -> list[HeatingCycle]:
        """The cycles one mode detects, none when the history lacks what it needs."""
        try:
            cycles = await self._detectors[mode].extract_heating_cycles(
                self._device_id, history, start_time, end_time
            )
        except ValueError as err:
            _LOGGER.debug("No %s cycle for %s: %s", mode.value, self._device_id, err)
            return []
        if mode is self.learning_mode:
            cycles = apply_exclusions(
                cycles, await self._exclusion_storage.get_exclusions(self._device_id)
            )
        stored = await self._stored_cycles() if self._stored_cycles is not None else []
        references = stored if warming_limit(stored) is not None else cycles
        return sorted(mark_abnormal_warming(cycles, references), key=lambda cycle: cycle.start_time)

    def _insight(self, cycle: HeatingCycle) -> CycleInsight:
        return CycleInsight(
            cycle=cycle,
            contextual_hour=self._calculator.extract_hour_from_cycle(cycle),
            verdict=learning_verdict(cycle),
            exclusion_reason=None,
            outdated_format=False,
            missing_information=(),
        )


def _summary(mode: CycleDetectionMode, cycles: list[HeatingCycle]) -> DetectionSummary:
    """Counts and medians of the cycles a mode detects."""
    verdicts = [learning_verdict(cycle) for cycle in cycles]
    used = [c for c, v in zip(cycles, verdicts, strict=True) if v is CycleLearningVerdict.USED]
    dead_times = [c.dead_time_cycle_minutes for c in used if c.dead_time_cycle_minutes is not None]
    return DetectionSummary(
        mode=mode,
        total=len(cycles),
        used=len(used),
        median_slope=statistics.median(c.avg_heating_slope for c in used) if used else None,
        median_dead_time_minutes=statistics.median(dead_times) if dead_times else None,
        reasons=dict(Counter(verdict.value for verdict in verdicts)),
    )
