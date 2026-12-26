"""Heating decision value object."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import Enum

from ..constants import DEAD_TIME_TEMP_RISE_C
from .heating_rise import RiseFit, RiseVerdict, WarmingPeak


class HeatingAction(Enum):
    """Types of heating actions that can be taken."""

    START_HEATING = "start_heating"
    STOP_HEATING = "stop_heating"
    SET_TEMPERATURE = "set_temperature"
    NO_ACTION = "no_action"


@dataclass(frozen=True)
class HeatingDecision:
    """Represents a decision about heating control.

    This value object encapsulates what action should be taken and why.

    Attributes:
        action: The type of action to take
        target_temp: Target temperature if starting heating (None otherwise)
        reason: Human-readable explanation for the decision
    """

    action: HeatingAction
    target_temp: float | None = None
    reason: str = ""

    def __post_init__(self) -> None:
        """Validate the heating decision data."""
        if self.action == HeatingAction.START_HEATING and self.target_temp is None:
            raise ValueError("START_HEATING action requires a target temperature")

        if self.action == HeatingAction.SET_TEMPERATURE and self.target_temp is None:
            raise ValueError("SET_TEMPERATURE action requires a target temperature")


@dataclass(frozen=True)
class TariffPeriodDetail:
    """Represents energy consumption and cost details for a specific tariff period."""

    tariff_price_eur_per_kwh: float
    energy_kwh: float
    heating_duration_minutes: float
    cost_euro: float


@dataclass(frozen=True)
class HeatingCycle:
    """Represents a single heating cycle, encapsulating all its relevant data.

    This value object provides a complete and immutable snapshot of a heating period,
    including its duration, temperature changes, and energy consumption details.

    Attributes:
        start_time: The exact datetime when the heating cycle started.
        end_time: The exact datetime when the heating cycle ended.
        target_temp: The target temperature set for this heating cycle.
        end_temp: The actual temperature reached at the end of the heating cycle.
        start_temp: The temperature at the beginning of the heating cycle.
        tariff_details: A list of TariffDetail objects, breaking down energy, duration,
                        and cost by specific TariffPeriodDetail periods within the cycle.
        dead_time_cycle_minutes: Dead time for this specific cycle in minutes. Time from
                                 cycle start until the indoor temperature has risen by
                                 DEAD_TIME_TEMP_RISE_C. None if cannot be determined.
        min_effective_duration_minutes: Minimum effective heating duration (in minutes) required
                                        to compute a valid slope. Effective duration is
                                        total_duration − dead_time. Cycles whose effective window
                                        is shorter than this threshold return 0.0 for
                                        ``avg_heating_slope`` to prevent aberrant values caused by
                                        near-zero denominators. Defaults to 5.0 minutes.
        avg_outdoor_temp: Time-weighted average outdoor temperature (°C) during the cycle.
                          None when no outdoor source is configured or has no history.
                          Recorded so the slope can later be related to the weather it was
                          learned in, instead of assuming a fixed reference.
        dead_time_end_temp: Indoor temperature (°C) of the reading that ended the dead time.
                            The heating slope is measured from it. None without a dead time,
                            and for cycles cached before it was recorded.
        disturbed: Whether the thermostat reported load shedding or safety mode during the
                   cycle. Such a cycle says nothing about how the room heats. None for
                   cycles cached before it was recorded.
        heating_phase_observed: Whether the room gained DEAD_TIME_TEMP_RISE_C within the
                                cycle. Without it, the dead time is unknown and there is no
                                heating phase to measure a slope on. Sub-cycles carry the
                                value of their cycle. None for cycles cached before it was
                                recorded.
        scheduled_slot_time: When the slot this cycle was heating for came due, if it came
                             due during the cycle: the cycle is then a late preheat of that
                             slot. Sub-cycles carry the slot of their cycle. None for cycles
                             no slot came due during, and for cycles cached before it was
                             recorded.
        plateau_start_time: When the room stopped warming within the cycle: the first
                            reading of the heating phase after which it gained less than
                            PLATEAU_RISE_TOLERANCE_C for PLATEAU_MIN_DURATION_MINUTES. The
                            heating phase, and the slope, end there (#267). None when the
                            room kept warming, for sub-cycles, and for cycles cached before
                            it was recorded.
        plateau_start_temp: Indoor temperature of that reading. None with
                            ``plateau_start_time``.
        fit: The model fitted on the rise, for a cycle detected from the temperature
             response (#351): its slope is the heating slope. None for a cycle measured with
             thresholds.
        identification_verdict: Whether that rise can be learned from. None for a cycle
            measured with thresholds.
        warming_peak: Fastest warming of that rise (#310). None for a cycle measured with
            thresholds, and for cycles cached before it was recorded.
        abnormal_warming: Whether the room warmed far faster than in its other cycles: heat
            the heater did not make (#310). Like ``excluded``, it is not stored: it depends
            on the other cycles, so it is set whenever cycles are handed to learning.
        warming_kept: Whether the user learns from the cycle however fast it warmed (#310).
            Kept with the exclusions, not with the cycle.
        excluded: Whether the user excluded the cycle from learning (#329). It is not part
                  of the measured record and is not stored with it: exclusions are kept
                  apart, so they outlive a re-extraction, and applied whenever cycles are
                  handed to learning.
    """

    device_id: str
    start_time: datetime
    end_time: datetime
    target_temp: float
    end_temp: float
    start_temp: float
    tariff_details: list[TariffPeriodDetail] | None = None
    dead_time_cycle_minutes: float | None = None
    min_effective_duration_minutes: float = 5.0
    avg_outdoor_temp: float | None = None
    dead_time_end_temp: float | None = None
    disturbed: bool | None = None
    heating_phase_observed: bool | None = None
    scheduled_slot_time: datetime | None = None
    plateau_start_time: datetime | None = None
    plateau_start_temp: float | None = None
    fit: RiseFit | None = None
    identification_verdict: RiseVerdict | None = None
    warming_peak: WarmingPeak | None = None
    abnormal_warming: bool = False
    warming_kept: bool = False
    excluded: bool = False

    @property
    def has_learning_status(self) -> bool:
        """Whether the cycle was extracted with its disturbance and heating phase recorded."""
        return self.disturbed is not None and self.heating_phase_observed is not None

    @property
    def has_dead_time(self) -> bool:
        """Whether a positive dead time was measured for this cycle."""
        return self.dead_time_cycle_minutes is not None and self.dead_time_cycle_minutes > 0

    @property
    def heating_phase_start_time(self) -> datetime:
        """When the room starts heating: the end of the dead time, else the cycle start."""
        if self.has_dead_time:
            return self.start_time + timedelta(minutes=self.dead_time_cycle_minutes or 0.0)
        return self.start_time

    @property
    def heating_phase_start_temp(self) -> float:
        """Indoor temperature when the room starts heating.

        Cycles cached before the temperature at the end of the dead time was recorded
        fall back to the definition of the dead time: it ends once the room has gained
        DEAD_TIME_TEMP_RISE_C over its start temperature.
        """
        if not self.has_dead_time:
            return self.start_temp
        if self.dead_time_end_temp is not None:
            return self.dead_time_end_temp
        return self.start_temp + DEAD_TIME_TEMP_RISE_C

    @property
    def heating_phase_end_time(self) -> datetime:
        """When the room stops warming: the start of its plateau, else the cycle end."""
        if self.plateau_start_time is not None and self.plateau_start_temp is not None:
            return self.plateau_start_time
        return self.end_time

    @property
    def heating_phase_end_temp(self) -> float:
        """Indoor temperature where the heating phase ends."""
        if self.plateau_start_time is not None and self.plateau_start_temp is not None:
            return self.plateau_start_temp
        return self.end_temp

    @property
    def avg_heating_slope(self) -> float:
        """Calculates the average heating slope in °C/hour for the heating cycle.

        Measured over the heating phase only, from the end of the dead time: the rise
        (or fall) during the dead time belongs to the dead time. Counting it in a window
        that excludes the dead time overestimated the slope (#245). The heating phase
        ends where the room stops warming: a plateau below the target is waiting time,
        not heating, and counting it lowered the slope at every preheat (#267).

        Returns 0.0 when the effective heating duration (after subtracting dead_time) is shorter
        than ``min_effective_duration_minutes``. This guards against aberrant slope values that
        arise when dead_time ≈ total_duration, leaving an effective duration of only a few
        microseconds and producing slopes in the range of 100 000–200 000 °C/h.

        A cycle detected from the temperature response has the slope of its fitted ramp, in
        heating time (bridged load sheddings left out).
        """
        if self.fit is not None:
            return self.fit.slope_per_hour
        duration_hours = (
            self.heating_phase_end_time - self.heating_phase_start_time
        ).total_seconds() / 3600

        if duration_hours <= 0:
            return 0.0

        # Guard: reject cycles whose effective heating window is too narrow.
        # When dead_time ≈ total_duration the slope formula amplifies noise by orders of magnitude.
        effective_duration_minutes = duration_hours * 60.0
        if effective_duration_minutes < self.min_effective_duration_minutes:
            return 0.0

        temp_increase = self.heating_phase_end_temp - self.heating_phase_start_temp
        return temp_increase / duration_hours

    @property
    def indoor_outdoor_delta(self) -> float | None:
        """Average indoor minus outdoor temperature during the cycle, in °C.

        Heat loss, and therefore the heating rate, depends on this gap rather than on
        the outdoor temperature alone. The indoor side uses the cycle midpoint
        temperature. None when the outdoor temperature is unknown.
        """
        if self.avg_outdoor_temp is None:
            return None
        return (self.start_temp + self.end_temp) / 2 - self.avg_outdoor_temp

    @property
    def duration_minutes(self) -> float:
        """Calculates the total duration of the heating cycle in minutes."""
        return (self.end_time - self.start_time).total_seconds() / 60

    @property
    def temp_delta(self) -> float:
        """Calculates the difference between the target temperature and the end temperature."""
        return self.target_temp - self.end_temp

    @property
    def start_hour(self) -> int:
        """Returns the hour (0-23) when the heating cycle started."""
        return self.start_time.hour

    @property
    def end_hour(self) -> int:
        """Returns the hour (0-23) when the heating cycle ended."""
        return self.end_time.hour

    @property
    def start_weekday(self) -> int:
        """Returns the weekday (0=Monday, 6=Sunday) when the heating cycle started."""
        return self.start_time.weekday()

    @property
    def end_weekday(self) -> int:
        """Returns the weekday (0=Monday, 6=Sunday) when the heating cycle ended."""
        return self.end_time.weekday()

    @property
    def total_energy_kwh(self) -> float:
        """Calculates the total energy consumed during the cycle in kWh from tariff details."""
        return sum(detail.energy_kwh for detail in (self.tariff_details or []))

    @property
    def total_heating_duration_minutes(self) -> float:
        """Calculates the total heating duration in minutes from tariff details."""
        return sum(detail.heating_duration_minutes for detail in (self.tariff_details or []))

    @property
    def total_cost_euro(self) -> float:
        """Calculates the total cost in euros from tariff details."""
        return sum(detail.cost_euro for detail in (self.tariff_details or []))

    def __post_init__(self) -> None:
        """Validate the heating cycle data."""
        if self.start_time >= self.end_time:
            raise ValueError("Start time must be before end time for a heating cycle.")
