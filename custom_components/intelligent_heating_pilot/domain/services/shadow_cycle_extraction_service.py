"""Run the rise identification in shadow mode next to the cycle extraction (#351).

The identification of rises from the temperature response is meant to replace the threshold
rules of ``HeatingCycleService``. Before it does, it runs on the same history as the current
extraction, on real installations, and both results are logged side by side. The cycles handed
to learning, storage and the card are those of the current extraction, unchanged: the switch is
decided on the logs, once the identifier is at least as good on every observed case.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime

from ..interfaces.cycle_identifier_interface import ICycleIdentifier
from ..interfaces.heating_cycle_service_interface import IHeatingCycleService
from ..value_objects.heating import HeatingCycle
from ..value_objects.heating_rise import HeatingRise
from ..value_objects.historical_data import HistoricalDataSet
from .learning_cycle_filter import is_learnable_cycle, learning_verdict
from .rise_learnability import flag_implausible_slopes, reference_slope

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class RiseComparison:
    """An identified rise and the current cycles that overlap it.

    Attributes:
        rise: The identified rise.
        cycles: Current cycles whose time range overlaps the rise, in time order.
    """

    rise: HeatingRise
    cycles: tuple[HeatingCycle, ...]


def _overlaps(rise: HeatingRise, cycle: HeatingCycle) -> bool:
    """Whether a cycle and a rise share some time."""
    return cycle.start_time < rise.end_time and rise.anchor_time < cycle.end_time


def compare_rises_with_cycles(
    rises: list[HeatingRise], cycles: list[HeatingCycle]
) -> tuple[list[RiseComparison], list[HeatingCycle]]:
    """Pair each rise with the current cycles it overlaps.

    Args:
        rises: Identified rises.
        cycles: Cycles of the current extraction on the same history.

    Returns:
        One comparison per rise, and the cycles no rise overlaps.
    """
    ordered = sorted(cycles, key=lambda cycle: cycle.start_time)
    comparisons = [
        RiseComparison(rise, tuple(cycle for cycle in ordered if _overlaps(rise, cycle)))
        for rise in rises
    ]
    paired = {id(cycle) for comparison in comparisons for cycle in comparison.cycles}
    return comparisons, [cycle for cycle in ordered if id(cycle) not in paired]


def describe_rise(rise: HeatingRise) -> str:
    """One-line description of a rise for the shadow logs."""
    fit = rise.fit
    measured = (
        f"dead time {fit.dead_time_minutes:.0f} min, slope {fit.slope_per_hour:.2f} °C/h, "
        f"pre-slope {fit.pre_slope_per_hour:.2f} °C/h, "
        f"plateau {'none' if rise.plateau_start_time is None else rise.plateau_start_time}, "
        f"RMSE {fit.rmse:.3f} °C, R² {fit.r_squared:.2f}"
        if fit is not None
        else "no fit"
    )
    return (
        f"rise anchored {rise.anchor_time} ({rise.segment.anchor_kind.value}) to "
        f"{rise.end_time} ({rise.segment.end_reason.value}), target "
        f"{rise.segment.target_temp:.1f} °C, {rise.readings} readings: {measured} "
        f"-> {rise.verdict.value}"
    )


def describe_cycle(cycle: HeatingCycle) -> str:
    """One-line description of a current cycle for the shadow logs."""
    dead_time = (
        f"{cycle.dead_time_cycle_minutes:.0f} min"
        if cycle.dead_time_cycle_minutes is not None
        else "none"
    )
    return (
        f"cycle {cycle.start_time} to {cycle.end_time}, dead time {dead_time}, slope "
        f"{cycle.avg_heating_slope:.2f} °C/h -> {learning_verdict(cycle).value}"
    )


class ShadowCycleExtractionService(IHeatingCycleService):
    """Extracts cycles with the current service and logs the identified rises next to them."""

    def __init__(self, primary: IHeatingCycleService, identifier: ICycleIdentifier) -> None:
        """Initialize the service.

        Args:
            primary: The current extraction, whose cycles are returned.
            identifier: The rise identification, run in shadow mode.
        """
        self._primary = primary
        self._identifier = identifier

    async def extract_heating_cycles(
        self,
        device_id: str,
        history_data_set: HistoricalDataSet,
        start_time: datetime,
        end_time: datetime,
        cycle_split_duration_minutes: int | None = 0,
    ) -> list[HeatingCycle]:
        """Extract cycles with the current service, then log the shadow identification.

        The shadow identification never changes the result: its errors are logged and
        swallowed. See ``IHeatingCycleService`` for the arguments.
        """
        cycles = await self._primary.extract_heating_cycles(
            device_id, history_data_set, start_time, end_time, cycle_split_duration_minutes
        )
        try:
            await self._log_shadow(device_id, history_data_set, start_time, end_time, cycles)
        except Exception:  # noqa: BLE001 - the shadow mode must never break the extraction
            _LOGGER.warning(
                "Shadow identification of the heating rises of %s from %s to %s failed; "
                "the extracted cycles are not affected",
                device_id,
                start_time,
                end_time,
                exc_info=True,
            )
        return cycles

    async def _log_shadow(
        self,
        device_id: str,
        history_data_set: HistoricalDataSet,
        start_time: datetime,
        end_time: datetime,
        cycles: list[HeatingCycle],
    ) -> None:
        """Identify the rises of the same history and log them next to the cycles."""
        rises = await self._identifier.identify_rises(
            device_id, history_data_set, start_time, end_time
        )
        rises = flag_implausible_slopes(rises, reference_slope(rises))
        comparisons, unpaired = compare_rises_with_cycles(rises, cycles)
        _LOGGER.info(
            "Shadow cycle identification of %s from %s to %s: %d rises (%d learnable) "
            "vs %d current cycles (%d learnable)",
            device_id,
            start_time,
            end_time,
            len(rises),
            sum(rise.learnable for rise in rises),
            len(cycles),
            sum(is_learnable_cycle(cycle) for cycle in cycles),
        )
        for comparison in comparisons:
            _LOGGER.debug(
                "Shadow %s | current: %s",
                describe_rise(comparison.rise),
                "; ".join(describe_cycle(cycle) for cycle in comparison.cycles) or "no cycle",
            )
        for cycle in unpaired:
            _LOGGER.debug("Shadow: no rise for current %s", describe_cycle(cycle))
