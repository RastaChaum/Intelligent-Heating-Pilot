"""Value objects of the arrival of a driven preheat (#301).

IHP measures, for each preheat it drove, when the room arrived compared with the slot. The
prediction confidence is derived from these measurements, not from the slope value.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Any

from ..constants import ARRIVAL_MAX_READINGS
from .cycle_detection_mode import DEFAULT_LEARNING_DETECTION_MODE, CycleDetectionMode


def _require_aware(*moments: datetime) -> None:
    """Raise when a datetime has no timezone: arrivals are compared across restarts."""
    if any(moment.tzinfo is None for moment in moments):
        raise ValueError("Arrival datetimes must carry a timezone")


@dataclass(frozen=True)
class TemperatureReading:
    """A room temperature and when IHP saw it.

    Attributes:
        time: When IHP read the value (timezone-aware).
        temperature: Room temperature in °C.
    """

    time: datetime
    temperature: float

    def __post_init__(self) -> None:
        """Validate the reading.

        Raises:
            ValueError: If the time has no timezone or the temperature is not finite.
        """
        _require_aware(self.time)
        if not math.isfinite(self.temperature):
            raise ValueError("A temperature reading must be finite")


class ArrivalPriority(Enum):
    """Which miss the prediction confidence punishes more.

    Comfort first (the default): arriving late leaves the room cold, so lateness costs more.
    Economy first: arriving early heats for nothing, so earliness costs more.
    """

    COMFORT = "comfort"
    ECONOMY = "economy"


class ArrivalExclusionReason(Enum):
    """Why a measured preheat is left out of the confidence.

    IHP cannot be judged on a preheat it did not control to the end.
    """

    USER_CHANGE = "user_change"
    DISTURBANCE = "disturbance"


@dataclass(frozen=True)
class ArrivalObservation:
    """The driven preheat being measured, from its start until the room arrives.

    It outlives the preheat itself: a room late at its slot is still watched for a while, so
    that a late arrival is measured rather than guessed.

    Attributes:
        timeslot_id: Identity of the slot the preheat heads for.
        scheduler_entity: Entity id of the scheduler that owns the slot.
        slot_time: When the slot starts (timezone-aware).
        target_temp: Temperature the room must reach by the slot, in °C.
        slope: Heating slope the anticipation used, in °C/h; None when unknown.
        started_at: When IHP started driving the preheat (timezone-aware).
        readings: Room temperatures seen since the start, oldest first, one per change.
        exclusion: Why the preheat will not count, None while it does.
        learning_mode: The cycle detection mode learning used when the preheat started, so the
            modes can be compared on arrivals (#351).
    """

    timeslot_id: str
    scheduler_entity: str
    slot_time: datetime
    target_temp: float
    slope: float | None
    started_at: datetime
    readings: tuple[TemperatureReading, ...] = ()
    exclusion: ArrivalExclusionReason | None = None
    learning_mode: CycleDetectionMode = DEFAULT_LEARNING_DETECTION_MODE

    def __post_init__(self) -> None:
        """Validate the observation.

        Raises:
            ValueError: If an identifier is blank or a datetime has no timezone.
        """
        if not self.timeslot_id:
            raise ValueError("An arrival observation needs a timeslot_id")
        _require_aware(self.slot_time, self.started_at)

    def with_reading(self, reading: TemperatureReading) -> ArrivalObservation:
        """Return the observation with a new reading, unless the temperature did not change.

        A recalculation that is not due to the room temperature reads the same value again:
        it says nothing new, and keeping it would date the value later than it was seen.

        Args:
            reading: The temperature just read.

        Returns:
            The same observation when the value did not change, else a new one.
        """
        if self.readings and self.readings[-1].temperature == reading.temperature:
            return self
        readings = (*self.readings, reading)[-ARRIVAL_MAX_READINGS:]
        return replace(self, readings=readings)

    def excluded_for(self, reason: ArrivalExclusionReason) -> ArrivalObservation:
        """Return the observation left out for a reason; the first reason is kept."""
        if self.exclusion is not None:
            return self
        return replace(self, exclusion=reason)

    def moved_to(self, slot_time: datetime) -> ArrivalObservation:
        """Return the observation of the same slot, moved to a new time (a snoozed alarm)."""
        return replace(self, slot_time=slot_time)


@dataclass(frozen=True)
class PreheatOutcome:
    """A measured driven preheat.

    Attributes:
        timeslot_id: Identity of the slot.
        scheduler_entity: Entity id of the scheduler that owns the slot.
        slot_time: When the slot started (timezone-aware).
        target_temp: Temperature the room had to reach, in °C.
        started_at: When IHP started driving the preheat (timezone-aware).
        error_minutes: Arrival minus slot time, in minutes: positive is late, negative early.
        reached: Whether the room arrived within the observation; when False the error is an
            estimate, at least the time the room was watched after its slot.
        gap_at_slot_c: Target minus the room temperature at the slot, in °C; None without
            any reading by then.
        slope: Heating slope the anticipation used, in °C/h; None when unknown.
        tolerance_minutes: Error within which the arrival counts as on time.
        exclusion: Why the preheat is left out of the confidence, None when it counts.
        learning_mode: The cycle detection mode learning used when the preheat started (#351).
            Preheats measured before modes could be chosen were driven by the thresholds.
    """

    timeslot_id: str
    scheduler_entity: str
    slot_time: datetime
    target_temp: float
    started_at: datetime
    error_minutes: float
    reached: bool
    gap_at_slot_c: float | None
    slope: float | None
    tolerance_minutes: float
    exclusion: ArrivalExclusionReason | None = None
    learning_mode: CycleDetectionMode = DEFAULT_LEARNING_DETECTION_MODE

    def __post_init__(self) -> None:
        """Validate the outcome.

        Raises:
            ValueError: If a datetime has no timezone, or the error or tolerance is invalid.
        """
        _require_aware(self.slot_time, self.started_at)
        if not math.isfinite(self.error_minutes):
            raise ValueError("An arrival error must be finite")
        if self.tolerance_minutes <= 0:
            raise ValueError("An arrival tolerance must be positive")

    @property
    def counts(self) -> bool:
        """Whether the preheat counts in the confidence."""
        return self.exclusion is None

    @property
    def within_tolerance(self) -> bool:
        """Whether the room arrived on time, within the tolerance of this preheat."""
        return abs(self.error_minutes) <= self.tolerance_minutes


@dataclass(frozen=True)
class PredictionConfidence:
    """How often IHP got the room to its target on time, and by how much it missed.

    Attributes:
        confidence: Share of on-time arrivals, between 0.0 and 1.0, weighted towards recent
            preheats and scaled down while few are measured; None when none is.
        preheats_count: Measured preheats that count.
        within_tolerance_count: Those of them that arrived on time.
        median_error_minutes: Typical arrival error, robust to one odd morning.
        mean_error_minutes: Average arrival error: a systematic bias shows here.
        mean_absolute_error_minutes: Average size of the error, early or late.
        last_error_minutes: Error of the latest measured preheat that counts.
        tolerance_minutes: Nominal tolerance (slow rooms get a wider one per preheat).
        priority: Which miss the confidence punishes more.
    """

    confidence: float | None
    preheats_count: int
    within_tolerance_count: int
    median_error_minutes: float | None
    mean_error_minutes: float | None
    mean_absolute_error_minutes: float | None
    last_error_minutes: float | None
    tolerance_minutes: float
    priority: ArrivalPriority = ArrivalPriority.COMFORT

    def __post_init__(self) -> None:
        """Validate the confidence.

        Raises:
            ValueError: If the confidence is outside 0-1 or the counts are inconsistent.
        """
        if self.confidence is not None and not 0.0 <= self.confidence <= 1.0:
            raise ValueError(f"Confidence must be between 0 and 1, got {self.confidence}")
        if not 0 <= self.within_tolerance_count <= self.preheats_count:
            raise ValueError("Within-tolerance count must be between 0 and the preheats count")

    def as_attributes(self) -> dict[str, Any]:
        """Return the statistics as sensor attributes, errors rounded to 0.1 min."""
        return {
            "preheats_count": self.preheats_count,
            "within_tolerance_count": self.within_tolerance_count,
            "median_error_minutes": _rounded(self.median_error_minutes),
            "mean_error_minutes": _rounded(self.mean_error_minutes),
            "mean_absolute_error_minutes": _rounded(self.mean_absolute_error_minutes),
            "last_error_minutes": _rounded(self.last_error_minutes),
            "tolerance_minutes": self.tolerance_minutes,
            "priority": self.priority.value,
        }


def _rounded(value: float | None) -> float | None:
    return round(value, 1) if value is not None else None
