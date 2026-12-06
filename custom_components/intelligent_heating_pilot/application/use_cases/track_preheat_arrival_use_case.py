"""Track when each driven preheat gets the room to its target, and derive the confidence (#301).

Called once per anticipation cycle, after scheduling. It compares what it observes with what
control and scheduling decided, so it needs no hook in the actuators: a preheat IHP drives
starts an observation, a slot that is no longer next before its time ends one without a
measurement, and an observation whose slot has passed is measured once the room arrived or
the watch after the slot is over.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from ...domain.services.arrival_measurement import ArrivalMeasurementService
from ...domain.services.prediction_confidence import PredictionConfidenceService
from ...domain.value_objects.cycle_detection_mode import (
    DEFAULT_LEARNING_DETECTION_MODE,
    CycleDetectionMode,
)
from ...domain.value_objects.preheat_arrival import (
    ArrivalExclusionReason,
    ArrivalObservation,
    ArrivalPriority,
    PredictionConfidence,
    PreheatOutcome,
    TemperatureReading,
)

if TYPE_CHECKING:
    from ...domain.interfaces import IClimateDataReader, IPreheatArrivalStore
    from ...domain.value_objects import ScheduledTimeslot

_LOGGER = logging.getLogger(__name__)


class TrackPreheatArrivalUseCase:
    """Measure the arrival of driven preheats and tell how often they were on time."""

    def __init__(
        self,
        store: IPreheatArrivalStore,
        climate_reader: IClimateDataReader,
        now: Callable[[], datetime],
        retention_days: int,
        measurement: ArrivalMeasurementService | None = None,
        confidence_service: PredictionConfidenceService | None = None,
        priority: ArrivalPriority = ArrivalPriority.COMFORT,
        learning_mode: Callable[[], CycleDetectionMode] | None = None,
    ) -> None:
        """Initialize the use case.

        Args:
            store: Keeps the observation in progress and the measured preheats.
            climate_reader: Gives the measured room temperature and tells whether the
                climate reports a disturbance.
            now: Current time, timezone-aware.
            retention_days: How long measured preheats are kept, like the device's cycles.
            measurement: Measures an observation (default service when omitted).
            confidence_service: Derives the confidence (default service when omitted).
            priority: Which miss the default confidence service punishes more; comfort until
                an economy mode exists.
            learning_mode: The cycle detection mode learning uses now; each preheat records
                the one it started under, so the modes can be compared on arrivals (#351).
        """
        self._store = store
        self._reader = climate_reader
        self._now = now
        self._retention = timedelta(days=max(1, retention_days))
        self._measurement = measurement or ArrivalMeasurementService()
        self._confidence = confidence_service or PredictionConfidenceService(priority)
        self._learning_mode = learning_mode or (lambda: DEFAULT_LEARNING_DETECTION_MODE)
        # Set by the state listener, applied at the recalculation it requests
        self._user_change_pending = False

    def note_user_change(self) -> None:
        """Remember that a user changed the thermostat; the next ``follow`` applies it.

        The state listener that notices it is synchronous; it requests a recalculation, which
        calls ``follow`` right after.
        """
        self._user_change_pending = True

    async def follow(
        self,
        driven_slot: ScheduledTimeslot | None,
        next_slot_id: str | None,
        slope: float | None,
        ihp_enabled: bool,
    ) -> None:
        """Advance the measurement by one anticipation cycle.

        The room temperature is the climate's measured one, read here: the anticipation's is
        smoothed, and lagged the arrival by tens of minutes on a slow room (#359).

        Args:
            driven_slot: The slot of the preheat IHP drives now, None when it drives none.
            next_slot_id: Identity of the next slot of the anticipation, None without any.
            slope: Heating slope the anticipation uses, in °C/h.
            ihp_enabled: Whether IHP's switch is on.
        """
        now = self._now()
        current_temp = self._reader.get_measured_temperature()
        user_changed, self._user_change_pending = self._user_change_pending, False
        stored = await self._store.load_observation()
        observation = self._follow_moved_slot(stored, driven_slot)
        observation = await self._drop_if_cancelled(
            observation, driven_slot, next_slot_id, ihp_enabled, now
        )
        observation = await self._start_if_new(observation, driven_slot, slope, now)
        if observation is None:
            return
        observation = self._observe(observation, current_temp, user_changed, now)
        if self._measurement.is_settled(observation, now):
            await self._record(observation, now)
        elif observation != stored:
            await self._store.save_observation(observation)

    async def get_confidence(self) -> PredictionConfidence:
        """Return the confidence and statistics of the preheats measured within the retention."""
        now = self._now()
        return self._confidence.calculate(await self._kept_outcomes(now), now)

    async def get_confidence_by_mode(self) -> dict[CycleDetectionMode, PredictionConfidence]:
        """Return the confidence of the preheats driven under each learning mode (#351).

        Only the modes with at least one preheat measured within the retention are given.
        """
        now = self._now()
        outcomes = await self._kept_outcomes(now)
        return {
            mode: self._confidence.calculate([o for o in outcomes if o.learning_mode is mode], now)
            for mode in CycleDetectionMode
            if any(o.learning_mode is mode for o in outcomes)
        }

    async def get_outcomes(self) -> tuple[PreheatOutcome, ...]:
        """Return the preheats measured within the retention, newest first."""
        return tuple(reversed(await self._kept_outcomes(self._now())))

    async def reset(self) -> None:
        """Forget every measurement: they judged what was learned before a learning reset."""
        await self._store.clear_observation()
        await self._store.clear_outcomes()
        self._user_change_pending = False
        _LOGGER.info("Measured preheat arrivals cleared with the learning")

    async def _kept_outcomes(self, now: datetime) -> tuple[PreheatOutcome, ...]:
        keep_after = now - self._retention
        return tuple(o for o in await self._store.load_outcomes() if o.slot_time >= keep_after)

    @staticmethod
    def _follow_moved_slot(
        observation: ArrivalObservation | None, driven_slot: ScheduledTimeslot | None
    ) -> ArrivalObservation | None:
        """Follow a slot that moved but kept its identity (a snoozed wake-up)."""
        if (
            observation is not None
            and driven_slot is not None
            and observation.timeslot_id == driven_slot.timeslot_id
            and observation.slot_time != driven_slot.target_time
        ):
            return observation.moved_to(driven_slot.target_time)
        return observation

    async def _drop_if_cancelled(
        self,
        observation: ArrivalObservation | None,
        driven_slot: ScheduledTimeslot | None,
        next_slot_id: str | None,
        ihp_enabled: bool,
        now: datetime,
    ) -> ArrivalObservation | None:
        """Forget a preheat cancelled before its slot: IHP did not take it to the end.

        A postponed preheat keeps its slot as the next one and goes on being measured.
        """
        if observation is None or observation.slot_time <= now:
            return observation
        still_planned = observation.timeslot_id in (
            next_slot_id,
            driven_slot.timeslot_id if driven_slot is not None else None,
        )
        if ihp_enabled and still_planned:
            return observation
        _LOGGER.debug(
            "Preheat of %s not measured: cancelled before its slot (%s)",
            observation.timeslot_id,
            "IHP switched off" if not ihp_enabled else "slot no longer next",
        )
        await self._store.clear_observation()
        return None

    async def _start_if_new(
        self,
        observation: ArrivalObservation | None,
        driven_slot: ScheduledTimeslot | None,
        slope: float | None,
        now: datetime,
    ) -> ArrivalObservation | None:
        """Start measuring a newly driven slot; one still watched is measured first."""
        if driven_slot is None or (
            observation is not None and observation.timeslot_id == driven_slot.timeslot_id
        ):
            return observation
        if observation is not None:
            await self._record(observation, now)
        _LOGGER.debug("Measuring the arrival of the preheat of %s", driven_slot.timeslot_id)
        return ArrivalObservation(
            timeslot_id=driven_slot.timeslot_id,
            scheduler_entity=driven_slot.scheduler_entity,
            slot_time=driven_slot.target_time,
            target_temp=driven_slot.target_temp,
            slope=slope if slope is not None and slope > 0 else None,
            started_at=now,
            learning_mode=self._learning_mode(),
        )

    def _observe(
        self,
        observation: ArrivalObservation,
        current_temp: float | None,
        user_changed: bool,
        now: datetime,
    ) -> ArrivalObservation:
        """Add the reading, and leave the preheat out for a change it could not control.

        Only what happens before the room arrives matters: once there, the preheat did its job.
        """
        if current_temp is not None:
            observation = observation.with_reading(TemperatureReading(now, current_temp))
        if observation.exclusion is not None or self._measurement.has_arrived(observation):
            return observation
        if user_changed:
            _LOGGER.info(
                "Preheat of %s left out of the confidence: the thermostat was changed by a user",
                observation.timeslot_id,
            )
            return observation.excluded_for(ArrivalExclusionReason.USER_CHANGE)
        if self._reader.is_heating_disturbed():
            _LOGGER.info(
                "Preheat of %s left out of the confidence: the thermostat reports load "
                "shedding, safety mode or an open window",
                observation.timeslot_id,
            )
            return observation.excluded_for(ArrivalExclusionReason.DISTURBANCE)
        return observation

    async def _record(self, observation: ArrivalObservation, now: datetime) -> None:
        """Measure an observation, keep the result, and forget the observation."""
        outcome = self._measurement.measure(observation, now)
        await self._store.clear_observation()
        if outcome is None:
            _LOGGER.debug(
                "Preheat of %s not measured: no room temperature was read",
                observation.timeslot_id,
            )
            return
        await self._store.add_outcome(outcome, keep_after=now - self._retention)
        left_out = f", left out: {outcome.exclusion.value}" if outcome.exclusion else ""
        _LOGGER.info(
            "Preheat for the slot at %s arrived %.0f min %s%s%s",
            outcome.slot_time.isoformat(),
            abs(outcome.error_minutes),
            "early" if outcome.error_minutes < 0 else "late",
            "" if outcome.reached else " (target not reached: estimated)",
            left_out,
        )
