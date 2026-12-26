"""Heating cycles detected from the temperature response of the room (#351).

The ``rise_fit`` detection mode: rises are anchored on the heating demand, followed to the
target and fitted as a whole (``RiseIdentificationService``), then handed out as the same
``HeatingCycle`` value objects as the threshold mode, so the card, the read model and later
learning can use either mode.
"""

from __future__ import annotations

import logging
from datetime import datetime

from ..interfaces.cycle_identifier_interface import ICycleIdentifier
from ..interfaces.heating_cycle_service_interface import IHeatingCycleService
from ..value_objects.heating import HeatingCycle
from ..value_objects.heating_rise import HeatingRise
from ..value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from .cycle_context import average_outdoor_temp
from .rise_learnability import flag_implausible_slopes, reference_slope
from .scheduled_slot import scheduled_slot_of_cycle

_LOGGER = logging.getLogger(__name__)

SECONDS_PER_MINUTE = 60.0


def rise_to_cycle(
    rise: HeatingRise, data: dict[HistoricalDataKey, list[HistoricalMeasurement]]
) -> HeatingCycle | None:
    """The heating cycle of an identified rise, with the context recorded with every cycle.

    The dead time is given in clock minutes, so the heating phase starts where the fit puts
    the hinge; the slope is the fitted one, in heating time.

    Args:
        rise: The identified rise.
        data: The history it was identified in, for the outdoor temperature and the slot.

    Returns:
        The cycle, or None when the rise has no indoor reading at all.
    """
    start_temp = rise.start_temp if rise.start_temp is not None else rise.end_temp
    end_temp = rise.end_temp if rise.end_temp is not None else start_temp
    if start_temp is None or end_temp is None or rise.end_time <= rise.anchor_time:
        return None
    fit = rise.fit
    hinge = rise.heating_phase_start_time
    plateau = rise.plateau_start_time
    target = rise.segment.target_temp
    return HeatingCycle(
        device_id=rise.device_id,
        start_time=rise.anchor_time,
        end_time=rise.end_time,
        target_temp=target,
        end_temp=end_temp,
        start_temp=start_temp,
        dead_time_cycle_minutes=(
            (hinge - rise.anchor_time).total_seconds() / SECONDS_PER_MINUTE
            if hinge is not None
            else None
        ),
        avg_outdoor_temp=average_outdoor_temp(data, rise.anchor_time, rise.end_time),
        dead_time_end_temp=fit.temperature_at(fit.dead_time_minutes) if fit else None,
        disturbed=rise.disturbed,
        heating_phase_observed=fit is not None,
        scheduled_slot_time=scheduled_slot_of_cycle(
            data.get(HistoricalDataKey.SCHEDULED_SLOT, []), rise.anchor_time, rise.end_time, target
        ),
        plateau_start_time=plateau,
        plateau_start_temp=(
            fit.temperature_at(fit.plateau_minutes)
            if fit is not None and fit.plateau_minutes is not None
            else None
        ),
        fit=fit,
        identification_verdict=rise.verdict,
        warming_peak=rise.warming_peak,
    )


class RiseCycleExtractionService(IHeatingCycleService):
    """Detects heating cycles by identifying the rises of the room (``rise_fit`` mode)."""

    def __init__(self, identifier: ICycleIdentifier) -> None:
        """Initialize the service.

        Args:
            identifier: Anchors, follows and fits the rises.
        """
        self._identifier = identifier

    async def extract_heating_cycles(
        self,
        device_id: str,
        history_data_set: HistoricalDataSet,
        start_time: datetime,
        end_time: datetime,
        cycle_split_duration_minutes: int | None = 0,
    ) -> list[HeatingCycle]:
        """Extract the cycles of the rises anchored within a time range.

        Implausible slopes are flagged against the median slope of the learnable rises of
        the same range. A rise is fitted as a whole, so ``cycle_split_duration_minutes`` is
        ignored. See ``IHeatingCycleService`` for the arguments.
        """
        rises = await self._identifier.identify_rises(
            device_id, history_data_set, start_time, end_time
        )
        rises = flag_implausible_slopes(rises, reference_slope(rises))
        cycles = [
            cycle
            for rise in rises
            if (cycle := rise_to_cycle(rise, history_data_set.data)) is not None
        ]
        _LOGGER.debug(
            "Detected %d cycles of %s from their rises, %s to %s",
            len(cycles),
            device_id,
            start_time,
            end_time,
        )
        return cycles
