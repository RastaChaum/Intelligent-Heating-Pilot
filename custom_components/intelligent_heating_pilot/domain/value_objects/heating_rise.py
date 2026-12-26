"""Value objects of a heating rise identified from the temperature response (#351)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from ..constants import WARMING_PEAK_WINDOW_MINUTES


class AnchorKind(Enum):
    """The control event a rise is anchored on: when the heating demand started."""

    SETPOINT_STEP_UP = "setpoint_step_up"
    HEATING_MODE_ON = "heating_mode_on"
    HEATING_RESUMED = "heating_resumed"


class RiseEnd(Enum):
    """Why a rise stopped being followed."""

    TARGET_REACHED = "target_reached"
    SETPOINT_LOWERED = "setpoint_lowered"
    MODE_OFF = "mode_off"
    LOAD_SHEDDING = "load_shedding"
    HORIZON = "horizon"
    DATA_END = "data_end"


# Ends that interrupt the demand before the room reached its target
ABORTING_ENDS = frozenset({RiseEnd.SETPOINT_LOWERED, RiseEnd.MODE_OFF, RiseEnd.LOAD_SHEDDING})

# A period during which the thermostat was not heating, from its start to its end
Interval = tuple[datetime, datetime]


class RiseVerdict(Enum):
    """Whether a rise can be learned from, and if not, the one reason why."""

    LEARNABLE = "learnable"
    DISTURBED = "disturbed"
    NOT_IDENTIFIABLE = "not_identifiable"
    IMPLAUSIBLE_SLOPE = "implausible_slope"


@dataclass(frozen=True)
class RiseSegment:
    """The part of the history a rise covers, before it is fitted.

    Attributes:
        anchor_time: When the heating demand started.
        anchor_kind: The control event the rise is anchored on.
        end_time: When the rise stopped being followed.
        end_reason: Why it stopped.
        target_temp: Target of the demand, raised by any setpoint step during the rise.
        sheddings: Load sheddings bridged within the rise, in time order. The thermostat did
            not heat during them, so they are left out of the heating time.
    """

    anchor_time: datetime
    anchor_kind: AnchorKind
    end_time: datetime
    end_reason: RiseEnd
    target_temp: float
    sheddings: tuple[Interval, ...] = ()

    def wall_time(self, heating_minutes: float) -> datetime:
        """The time at which the given heating minutes after the anchor have elapsed.

        Heating time stops during the bridged sheddings: a hinge fitted 30 heating minutes
        after the anchor, with a 10-minute shedding before it, is 40 minutes after it.
        """
        elapsed, remaining = self.anchor_time, timedelta(minutes=heating_minutes)
        for start, end in self.sheddings:
            if elapsed + remaining <= start:
                break
            remaining -= start - elapsed
            elapsed = end
        return elapsed + remaining


@dataclass(frozen=True)
class RiseFit:
    """A continuous piecewise-linear model fitted on a rise, and its quality.

    The model is a first piece from the anchor to the hinge (flat, or sloped down for a room
    that keeps cooling while the heat propagates), a rising ramp from the hinge, then an
    optional flat plateau where the room settles below its target.

    Attributes:
        dead_time_minutes: Heating minutes from the anchor to the hinge, where the room starts
            warming. Bridged load sheddings are not counted (see ``RiseSegment.wall_time``).
        slope_per_hour: Slope of the ramp, in °C/h: the heating slope.
        pre_slope_per_hour: Slope of the first piece, in °C/h (0 or negative).
        plateau_minutes: From the anchor to the start of the plateau, if one was fitted.
        start_level: Fitted temperature at the anchor.
        rmse: Root mean square of the residuals, in °C.
        r_squared: Share of the variation the model explains.
        grid_points: Number of resampled points the model was fitted on.
        span_minutes: From the anchor to the last resampled point.
    """

    dead_time_minutes: float
    slope_per_hour: float
    pre_slope_per_hour: float
    plateau_minutes: float | None
    start_level: float
    rmse: float
    r_squared: float
    grid_points: int
    span_minutes: float

    @property
    def ramp_minutes(self) -> float:
        """Length of the ramp; it ends at the plateau, else at the last resampled point."""
        end = self.plateau_minutes if self.plateau_minutes is not None else self.span_minutes
        return max(end - self.dead_time_minutes, 0.0)

    def temperature_at(self, heating_minutes: float) -> float:
        """Fitted temperature the given heating minutes after the anchor."""
        dead_time = min(heating_minutes, self.dead_time_minutes)
        ramp = min(max(heating_minutes - self.dead_time_minutes, 0.0), self.ramp_minutes)
        return (
            self.start_level
            + self.pre_slope_per_hour * dead_time / 60.0
            + self.slope_per_hour * ramp / 60.0
        )

    @property
    def amplitude(self) -> float:
        """Temperature gained along the ramp, in °C."""
        return self.slope_per_hour * self.ramp_minutes / 60.0


@dataclass(frozen=True)
class WarmingPeak:
    """The fastest warming of a rise (#310).

    Attributes:
        gain: Most the room gained within ``WARMING_PEAK_WINDOW_MINUTES``, in °C.
        sensor_step: Smallest change between two readings of the rise, in °C: how coarsely
            the gain is known.
    """

    gain: float
    sensor_step: float

    @property
    def per_hour(self) -> float:
        """The gain as a speed, in °C/h."""
        return self.gain * 60.0 / WARMING_PEAK_WINDOW_MINUTES


@dataclass(frozen=True)
class HeatingRise:
    """A rise of the room temperature anchored on a heating demand, and its identification.

    Attributes:
        device_id: Device the rise belongs to.
        segment: Anchor and end of the rise.
        start_temp: Indoor temperature at the anchor (last reading at or before it).
        end_temp: Indoor temperature at the end.
        readings: Number of indoor readings after the anchor, up to the end.
        fit: The fitted model, or None when the rise could not be fitted.
        disturbed: Whether VTherm recorded safety mode, or a load shedding too long to be
            bridged, during the rise.
        verdict: Whether the rise can be learned from.
        warming_peak: Its fastest warming, or None when the room never warmed.
    """

    device_id: str
    segment: RiseSegment
    start_temp: float | None
    end_temp: float | None
    readings: int
    fit: RiseFit | None
    disturbed: bool
    verdict: RiseVerdict
    warming_peak: WarmingPeak | None = None

    @property
    def anchor_time(self) -> datetime:
        """When the heating demand started."""
        return self.segment.anchor_time

    @property
    def end_time(self) -> datetime:
        """When the rise stopped being followed."""
        return self.segment.end_time

    @property
    def aborted(self) -> bool:
        """Whether the demand was interrupted before the room reached its target."""
        return self.segment.end_reason in ABORTING_ENDS

    @property
    def learnable(self) -> bool:
        """Whether the rise can be learned from."""
        return self.verdict is RiseVerdict.LEARNABLE

    @property
    def heating_phase_start_time(self) -> datetime | None:
        """Where the fit puts the hinge: the end of the dead time."""
        if self.fit is None:
            return None
        return self.segment.wall_time(self.fit.dead_time_minutes)

    @property
    def plateau_start_time(self) -> datetime | None:
        """Where the fit puts the start of the plateau, if any."""
        if self.fit is None or self.fit.plateau_minutes is None:
            return None
        return self.segment.wall_time(self.fit.plateau_minutes)
