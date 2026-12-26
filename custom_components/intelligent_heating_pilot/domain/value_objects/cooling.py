"""Value objects of the cooling of a room once its heater stopped (#332)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from ..constants import COOLING_MIN_GAP_C


class CoolingSegmentEnd(Enum):
    """Why a cooling segment stopped being followed."""

    HEATING_RESUMED = "heating_resumed"
    # The thermostat went to a mode that is neither heating nor free cooling, or to safety
    NOT_FREE_COOLING = "not_free_cooling"
    WINDOW_OPEN = "window_open"
    SUNRISE = "sunrise"
    OTHER_HEAT_SOURCE = "other_heat_source"
    DATA_END = "data_end"


class CoolingRejection(Enum):
    """Why nothing is learned from a stop of the heater."""

    DAYLIGHT = "daylight"
    WINDOW_OPEN = "window_open"
    TOO_SHORT = "too_short"


@dataclass(frozen=True)
class CoolingSample:
    """What was measured a given time after the heater stopped.

    Attributes:
        minutes: Time since the heater stopped.
        indoor_temp: Last temperature the room sensor reported by then, in °C.
        avg_outdoor_temp: Time-weighted outdoor temperature since the stop, in °C, if known.
    """

    minutes: int
    indoor_temp: float
    avg_outdoor_temp: float | None = None


@dataclass(frozen=True)
class CoolingSegment:
    """A period without heating, in the dark, with no known open window.

    Attributes:
        start_time: When the heater stopped.
        start_temp: Room temperature at that time, in °C.
        duration_minutes: How long the room was followed.
        end_reason: Why it stopped being followed.
        samples: Temperatures at the fixed durations the segment reached, in time order.
    """

    start_time: datetime
    start_temp: float
    duration_minutes: float
    end_reason: CoolingSegmentEnd
    samples: tuple[CoolingSample, ...]

    def gap_at_start(self, sample: CoolingSample) -> float | None:
        """Gap between the room at the stop and the outside until the sample, in °C.

        Returns:
            The gap, or None if the outdoor temperature is unknown or the gap is too small,
            at the stop or at the sample, to tell how the room cools.
        """
        if sample.avg_outdoor_temp is None:
            return None
        gap = self.start_temp - sample.avg_outdoor_temp
        if min(gap, sample.indoor_temp - sample.avg_outdoor_temp) < COOLING_MIN_GAP_C:
            return None
        return gap

    @property
    def has_outdoor_temp(self) -> bool:
        """Whether the outdoor temperature is known for any sample."""
        return any(sample.avg_outdoor_temp is not None for sample in self.samples)


@dataclass(frozen=True)
class CoolingDetection:
    """What a history says about the cooling of a room.

    Attributes:
        segments: The periods to learn from, in time order.
        rejections: Why the other stops of the heater are not, in time order.
    """

    segments: tuple[CoolingSegment, ...]
    rejections: tuple[CoolingRejection, ...]


@dataclass(frozen=True)
class CoolingModel:
    """How a room cools: ``rate * hours ** shape``, whose meaning depends on ``uses_outdoor``.

    With an outdoor temperature, the share of the indoor-outdoor gap left after some time is
    ``exp(-(rate * hours ** shape))``: Newton's law when the shape is 1. Without one, the
    expression is the drop itself, in °C, whatever the weather.

    Attributes:
        rate: Learned coefficient, 0 for a room that does not cool.
        shape: Learned shape: near 1 the drop is nearly a straight line, below 1 it is fast at
            first then slows down, above 1 it starts late.
        uses_outdoor: Whether the drop depends on the outdoor temperature.
        max_minutes: Longest duration learned, beyond which nothing is predicted.
        segments_count: Number of segments the model was fitted on.
        usual_gap: Median indoor-outdoor gap of these segments, in °C, None without outdoor.
    """

    rate: float
    shape: float
    uses_outdoor: bool
    max_minutes: int
    segments_count: int
    usual_gap: float | None = None

    @property
    def speed_hours(self) -> float | None:
        """Hours after which 37 % of the gap is left; None for the model in °C or no cooling."""
        if not self.uses_outdoor or self.rate <= 0:
            return None
        return math.exp(-math.log(self.rate) / self.shape)


class ForecastOutcome(Enum):
    """Whether a question about the cooling of a room could be answered."""

    KNOWN = "known"
    NOT_LEARNED = "not_learned"
    NO_OUTDOOR_TEMP = "no_outdoor_temp"
    BEYOND_LEARNED_RANGE = "beyond_learned_range"


@dataclass(frozen=True)
class CoolingForecast:
    """The answer to a question about the cooling of a room.

    Attributes:
        outcome: Whether the answer is known, else why not.
        value: The temperature in °C or the duration in minutes, only when known.
        at_least_minutes: For a time to cool beyond the learned range, how long the room is
            known to stay above the floor.
    """

    outcome: ForecastOutcome
    value: float | None = None
    at_least_minutes: float | None = None


class CoolingStatus(Enum):
    """How far the learning of a room's cooling went."""

    NO_SEGMENT = "no_segment"
    LEARNING = "learning"
    LEARNED = "learned"


@dataclass(frozen=True)
class CoolingReport:
    """What the sensor shows of the cooling of a room.

    Attributes:
        status: How far the learning went.
        lost_in_display_time: °C lost in the first hour, for the usual gap; None until learned.
        lost_by_minutes: °C lost at each learned duration, for the usual gap.
        segments_count: Number of stored segments.
        model: The learned model, None until enough segments.
    """

    status: CoolingStatus
    lost_in_display_time: float | None
    lost_by_minutes: tuple[tuple[int, float], ...]
    segments_count: int
    model: CoolingModel | None
