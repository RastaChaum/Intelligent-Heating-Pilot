"""Measure when a driven preheat got the room to its target, compared with its slot (#301)."""

from __future__ import annotations

from datetime import datetime, timedelta

from ..constants import (
    ARRIVAL_ERROR_LIMIT_MINUTES,
    ARRIVAL_OBSERVATION_AFTER_SLOT_MINUTES,
    ARRIVAL_SENSOR_STEP_C,
    ARRIVAL_TOLERANCE_MINUTES,
    DISTURBANCE_PRESETS,
    TEMP_FLOAT_TOLERANCE_C,
)
from ..value_objects.preheat_arrival import (
    ArrivalObservation,
    PreheatOutcome,
    TemperatureReading,
)

_SECONDS_PER_MINUTE = 60.0
_MINUTES_PER_HOUR = 60.0
_HVAC_OFF = "off"


def climate_reports_disturbance(
    visible_hvac_mode: str, visible_preset: str | None, requested_hvac_mode: str | None
) -> bool:
    """Tell whether a climate's visible state shows it cannot heat as asked.

    VTherm shows load shedding and safety mode as presets, and turns itself off while a
    window is open although its requested mode stays on. The cycle extraction uses the same
    presets (#255).

    Args:
        visible_hvac_mode: The HVAC mode the climate shows.
        visible_preset: The preset the climate shows, if any.
        requested_hvac_mode: The HVAC mode a user or scheduler asked for, when published.

    Returns:
        True while such a disturbance shows.
    """
    if visible_preset in DISTURBANCE_PRESETS:
        return True
    return (
        visible_hvac_mode == _HVAC_OFF
        and requested_hvac_mode is not None
        and requested_hvac_mode != _HVAC_OFF
    )


class ArrivalMeasurementService:
    """Turn the readings of a driven preheat into its arrival error.

    The room arrives when it first comes within one sensor step of its target. The time is
    interpolated between the last reading below that level and the first one at or above it:
    with a sensor that reports hourly, taking the reading's own time would add up to an hour.
    A room not arrived within the observation is late by at least the time it was watched
    after its slot; when the gap at the slot divided by the slope in effect says more, that
    figure is used. Stateless: every rule is a function of the observation and the time.
    """

    def arrival_level(self, observation: ArrivalObservation) -> float:
        """Return the temperature at which the room counts as arrived."""
        return observation.target_temp - ARRIVAL_SENSOR_STEP_C

    def arrival_time(self, observation: ArrivalObservation) -> datetime | None:
        """Return when the room first came within one step of its target, None if it did not.

        Args:
            observation: The preheat being measured.

        Returns:
            The interpolated arrival; the first reading's time when the room was already there.
        """
        level = self.arrival_level(observation)
        previous: TemperatureReading | None = None
        for reading in observation.readings:
            if reading.temperature >= level - TEMP_FLOAT_TOLERANCE_C:
                return self._interpolate(previous, reading, level)
            previous = reading
        return None

    def has_arrived(self, observation: ArrivalObservation) -> bool:
        """Tell whether the room has arrived at its target."""
        return self.arrival_time(observation) is not None

    def is_settled(self, observation: ArrivalObservation, now: datetime) -> bool:
        """Tell whether the arrival error is known: the slot has passed and the room arrived,
        or the observation after the slot is over.

        Args:
            observation: The preheat being measured.
            now: Current time (timezone-aware).

        Returns:
            True when ``measure`` would not change any more.
        """
        if now < observation.slot_time:
            return False
        return self.has_arrived(observation) or now >= self._observation_end(observation)

    def measure(self, observation: ArrivalObservation, now: datetime) -> PreheatOutcome | None:
        """Return the arrival error of a preheat, as far as it is known now.

        Called once the observation is settled, or earlier when another preheat starts: the
        room is then judged on what was seen until now.

        Args:
            observation: The preheat being measured.
            now: Current time (timezone-aware).

        Returns:
            The outcome; None when no room temperature was seen at all.
        """
        if not observation.readings:
            return None
        arrival = self.arrival_time(observation)
        observed_until = min(now, self._observation_end(observation))
        reached = arrival is not None and arrival <= observed_until
        if reached and arrival is not None:
            error = self._minutes(arrival - observation.slot_time)
        else:
            error = self._late_estimate(observation, observed_until)
        temp_at_slot = self._temperature_at(observation, observation.slot_time)
        return PreheatOutcome(
            timeslot_id=observation.timeslot_id,
            scheduler_entity=observation.scheduler_entity,
            slot_time=observation.slot_time,
            target_temp=observation.target_temp,
            started_at=observation.started_at,
            error_minutes=max(
                -ARRIVAL_ERROR_LIMIT_MINUTES, min(ARRIVAL_ERROR_LIMIT_MINUTES, error)
            ),
            reached=reached,
            gap_at_slot_c=(
                round(observation.target_temp - temp_at_slot, 2)
                if temp_at_slot is not None
                else None
            ),
            slope=observation.slope,
            tolerance_minutes=self.tolerance_for(observation.slope),
            exclusion=observation.exclusion,
            learning_mode=observation.learning_mode,
        )

    @staticmethod
    def tolerance_for(slope: float | None) -> float:
        """Return the tolerance of a preheat: the nominal one, or one sensor step at its slope.

        Args:
            slope: Heating slope in effect, in °C/h.

        Returns:
            The tolerance in minutes.
        """
        if slope is None or slope <= 0:
            return ARRIVAL_TOLERANCE_MINUTES
        step_minutes = ARRIVAL_SENSOR_STEP_C / slope * _MINUTES_PER_HOUR
        return max(ARRIVAL_TOLERANCE_MINUTES, round(step_minutes, 1))

    def _late_estimate(self, observation: ArrivalObservation, observed_until: datetime) -> float:
        """Estimate the delay of a room not arrived: what was watched, or more by the slope."""
        watched_after_slot = max(0.0, self._minutes(observed_until - observation.slot_time))
        temp_at_slot = self._temperature_at(observation, observation.slot_time)
        slope = observation.slope
        if temp_at_slot is None or slope is None or slope <= 0:
            return watched_after_slot
        gap = self.arrival_level(observation) - temp_at_slot
        projected = max(0.0, gap) / slope * _MINUTES_PER_HOUR
        return max(watched_after_slot, projected)

    @staticmethod
    def _temperature_at(observation: ArrivalObservation, moment: datetime) -> float | None:
        """Return the room temperature in force at a moment: the last reading by then.

        Readings all after the moment give the first one, the closest known.
        """
        readings = observation.readings
        if not readings:
            return None
        earlier = [r for r in readings if r.time <= moment]
        return (earlier[-1] if earlier else readings[0]).temperature

    @staticmethod
    def _observation_end(observation: ArrivalObservation) -> datetime:
        return observation.slot_time + timedelta(minutes=ARRIVAL_OBSERVATION_AFTER_SLOT_MINUTES)

    @staticmethod
    def _interpolate(
        previous: TemperatureReading | None, reading: TemperatureReading, level: float
    ) -> datetime:
        """Return when the room crossed the level, linearly between two readings."""
        if previous is None or reading.temperature <= previous.temperature:
            return reading.time
        share = (level - previous.temperature) / (reading.temperature - previous.temperature)
        share = max(0.0, min(1.0, share))
        return previous.time + (reading.time - previous.time) * share

    @staticmethod
    def _minutes(delta: timedelta) -> float:
        return delta.total_seconds() / _SECONDS_PER_MINUTE
