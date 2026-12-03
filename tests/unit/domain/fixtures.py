"""Centralized test fixtures for domain layer tests (DRY principle)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from custom_components.intelligent_heating_pilot.domain.value_objects.heating import HeatingCycle
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    AnchorKind,
    HeatingRise,
    RiseEnd,
    RiseFit,
    RiseSegment,
    RiseVerdict,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.preheat_arrival import (
    ArrivalExclusionReason,
    ArrivalObservation,
    PreheatOutcome,
    TemperatureReading,
)


def get_test_datetime() -> datetime:
    """Get a fixed datetime for testing.

    Returns:
        A datetime object representing 2024-01-15 12:00:00
    """
    return datetime(2024, 1, 15, 12, 0, 0)


def get_future_datetime(hours: int = 2) -> datetime:
    """Get a future datetime for testing.

    Args:
        hours: Number of hours in the future

    Returns:
        A datetime object in the future
    """
    return get_test_datetime() + timedelta(hours=hours)


def create_test_heating_cycle(
    device_id: str,
    start_time: datetime,
    duration_hours: float = 1.0,
    temp_increase: float = 2.0,
) -> HeatingCycle:
    """Create a test heating cycle with default values.

    Args:
        device_id: Device identifier for the cycle
        start_time: Cycle start time
        duration_hours: Duration in hours (default: 1.0)
        temp_increase: Temperature increase in °C (default: 2.0)

    Returns:
        HeatingCycle object for testing
    """
    end_time = start_time + timedelta(hours=duration_hours)
    start_temp = 18.0
    end_temp = start_temp + temp_increase
    target_temp = end_temp + 0.5

    return HeatingCycle(
        device_id=device_id,
        start_time=start_time,
        end_time=end_time,
        target_temp=target_temp,
        end_temp=end_temp,
        start_temp=start_temp,
        tariff_details=None,
    )


# Standard test values
TEST_CURRENT_TEMP = 18.0
TEST_TARGET_TEMP = 21.0
TEST_OUTDOOR_TEMP = 10.0
TEST_HUMIDITY = 50.0
TEST_LEARNED_SLOPE = 2.0
TEST_CLOUD_COVERAGE = 50.0

# Test timeslot ID
TEST_TIMESLOT_ID = "test_timeslot_1"

# Test device IDs
TEST_DEVICE_ID = "climate.test_vtherm"
TEST_ENTITY_ID = "climate.living_room"
TEST_SENSOR_ENTITY_ID = "sensor.indoor_temperature"
TEST_WEATHER_ENTITY_ID = "weather.home"

# Home Assistant historical data responses (mocked)
MOCK_CLIMATE_HISTORY_RESPONSE = [
    [
        {
            "entity_id": "climate.living_room",
            "state": "heat",
            "attributes": {
                "current_temperature": 18.0,
                "target_temperature": 21.0,
                "hvac_action": "heating",
            },
            "last_changed": "2024-01-15T12:00:00+00:00",
            "last_updated": "2024-01-15T12:00:00+00:00",
        },
        {
            "entity_id": "climate.living_room",
            "state": "heat",
            "attributes": {
                "current_temperature": 19.0,
                "target_temperature": 21.0,
                "hvac_action": "heating",
            },
            "last_changed": "2024-01-15T12:15:00+00:00",
            "last_updated": "2024-01-15T12:15:00+00:00",
        },
        {
            "entity_id": "climate.living_room",
            "state": "off",
            "attributes": {
                "current_temperature": 21.0,
                "target_temperature": 21.0,
                "hvac_action": "idle",
            },
            "last_changed": "2024-01-15T12:30:00+00:00",
            "last_updated": "2024-01-15T12:30:00+00:00",
        },
    ]
]

MOCK_SENSOR_HISTORY_RESPONSE = [
    [
        {
            "entity_id": "sensor.outdoor_temp",
            "state": "5.0",
            "attributes": {"device_class": "temperature", "unit_of_measurement": "°C"},
            "last_changed": "2024-01-15T12:00:00+00:00",
            "last_updated": "2024-01-15T12:00:00+00:00",
        },
        {
            "entity_id": "sensor.outdoor_temp",
            "state": "6.0",
            "attributes": {"device_class": "temperature", "unit_of_measurement": "°C"},
            "last_changed": "2024-01-15T12:15:00+00:00",
            "last_updated": "2024-01-15T12:15:00+00:00",
        },
        {
            "entity_id": "sensor.outdoor_temp",
            "state": "7.0",
            "attributes": {"device_class": "temperature", "unit_of_measurement": "°C"},
            "last_changed": "2024-01-15T12:30:00+00:00",
            "last_updated": "2024-01-15T12:30:00+00:00",
        },
    ]
]

MOCK_WEATHER_HISTORY_RESPONSE = [
    [
        {
            "entity_id": "weather.home",
            "state": "rainy",
            "attributes": {
                "temperature": 5.0,
                "humidity": 75,
                "cloud_coverage": 80,
                "weather_state": "rainy",
            },
            "last_changed": "2024-01-15T12:00:00+00:00",
            "last_updated": "2024-01-15T12:00:00+00:00",
        },
        {
            "entity_id": "weather.home",
            "state": "cloudy",
            "attributes": {
                "temperature": 6.0,
                "humidity": 70,
                "cloud_coverage": 50,
                "weather_state": "cloudy",
            },
            "last_changed": "2024-01-15T12:30:00+00:00",
            "last_updated": "2024-01-15T12:30:00+00:00",
        },
        {
            "entity_id": "weather.home",
            "state": "sunny",
            "attributes": {
                "temperature": 7.0,
                "humidity": 65,
                "cloud_coverage": 20,
                "weather_state": "sunny",
            },
            "last_changed": "2024-01-15T13:00:00+00:00",
            "last_updated": "2024-01-15T13:00:00+00:00",
        },
    ]
]


# ---------------------------------------------------------------------------
# Arrival of driven preheats (#301)
# ---------------------------------------------------------------------------

ARRIVAL_SLOT_TIME = datetime(2026, 12, 1, 7, 0, tzinfo=UTC)


def at_slot(minutes: float) -> datetime:
    """Return a time relative to the arrival test slot (negative is before it)."""
    return ARRIVAL_SLOT_TIME + timedelta(minutes=minutes)


def make_arrival_observation(
    readings: list[tuple[float, float]] | None = None,
    target_temp: float = 20.0,
    slope: float | None = 1.0,
    exclusion: ArrivalExclusionReason | None = None,
    timeslot_id: str = "schedule.living_07:00",
) -> ArrivalObservation:
    """Build an observation of a preheat for a 07:00 slot.

    Args:
        readings: (minutes relative to the slot, temperature) pairs, oldest first.
        target_temp: Target of the slot.
        slope: Slope in effect, °C/h.
        exclusion: Why the preheat does not count.
        timeslot_id: Identity of the slot.
    """
    observation = ArrivalObservation(
        timeslot_id=timeslot_id,
        scheduler_entity="schedule.living",
        slot_time=ARRIVAL_SLOT_TIME,
        target_temp=target_temp,
        slope=slope,
        started_at=at_slot(-120),
        exclusion=exclusion,
    )
    for minutes, temperature in readings or []:
        observation = observation.with_reading(TemperatureReading(at_slot(minutes), temperature))
    return observation


def make_preheat_outcome(
    error_minutes: float,
    days_ago: float = 0.0,
    now: datetime = ARRIVAL_SLOT_TIME,
    tolerance_minutes: float = 15.0,
    exclusion: ArrivalExclusionReason | None = None,
    reached: bool = True,
) -> PreheatOutcome:
    """Build a measured preheat whose slot was some days before ``now``."""
    slot_time = now - timedelta(days=days_ago)
    return PreheatOutcome(
        timeslot_id=f"schedule.living_{slot_time.isoformat()}",
        scheduler_entity="schedule.living",
        slot_time=slot_time,
        target_temp=20.0,
        started_at=slot_time - timedelta(hours=1),
        error_minutes=error_minutes,
        reached=reached,
        gap_at_slot_c=0.0,
        slope=1.0,
        tolerance_minutes=tolerance_minutes,
        exclusion=exclusion,
    )


class ClimateHistoryBuilder:
    """Builds a climate history minute by minute, as the recorder keeps it (#351).

    Heating states carry ``hvac_action``, ``hvac_mode`` and ``preset_mode``; the indoor sensor
    only reports when its rounded value changes, like a real sensor.
    """

    def __init__(self, start: datetime, entity_id: str = "climate.living_room") -> None:
        self.start = start
        self._entity_id = entity_id
        self._states: list[HistoricalMeasurement] = []
        self._targets: list[HistoricalMeasurement] = []
        self._indoors: list[HistoricalMeasurement] = []

    def at(self, minute: float) -> datetime:
        """Time of a minute after the start."""
        return self.start + timedelta(minutes=minute)

    def state(
        self, minute: float, action: str = "idle", mode: str = "heat", preset: str | None = None
    ) -> ClimateHistoryBuilder:
        """Record a heating state."""
        attributes: dict[str, str] = {"hvac_action": action, "hvac_mode": mode}
        if preset is not None:
            attributes["preset_mode"] = preset
        self._states.append(
            HistoricalMeasurement(self.at(minute), action, attributes, self._entity_id)
        )
        return self

    def without_states(self, first: float, last: float) -> ClimateHistoryBuilder:
        """Drop the heating states recorded from minute first to minute last, both included."""
        self._states = [
            state
            for state in self._states
            if not self.at(first) <= state.timestamp <= self.at(last)
        ]
        return self

    def target(self, minute: float, value: float) -> ClimateHistoryBuilder:
        """Record a target temperature."""
        self._targets.append(HistoricalMeasurement(self.at(minute), value, {}, self._entity_id))
        return self

    def indoor(self, minute: float, value: float) -> ClimateHistoryBuilder:
        """Record an indoor reading."""
        self._indoors.append(HistoricalMeasurement(self.at(minute), value, {}, self._entity_id))
        return self

    def indoor_curve(
        self,
        first_minute: int,
        last_minute: int,
        temperature_at: Callable[[float], float],
        sensor_step: float = 0.1,
    ) -> ClimateHistoryBuilder:
        """Record the readings of a sensor rounding to its step, one per change of value."""
        last: float | None = None
        for minute in range(first_minute, last_minute + 1):
            value = round(round(temperature_at(minute) / sensor_step) * sensor_step, 2)
            if value != last:
                self.indoor(minute, value)
                last = value
        return self

    def build(self) -> HistoricalDataSet:
        """The history, every series sorted by time."""

        def ordered(series: list[HistoricalMeasurement]) -> list[HistoricalMeasurement]:
            return sorted(series, key=lambda measurement: measurement.timestamp)

        return HistoricalDataSet(
            data={
                HistoricalDataKey.HEATING_STATE: ordered(self._states),
                HistoricalDataKey.TARGET_TEMP: ordered(self._targets),
                HistoricalDataKey.INDOOR_TEMP: ordered(self._indoors),
            }
        )


def ramp(start_temp: float, hinge_minute: float, slope_per_hour: float) -> Callable[[float], float]:
    """Temperature of a room flat at start_temp, then warming at a slope from a minute on."""

    def temperature_at(minute: float) -> float:
        return start_temp + max(minute - hinge_minute, 0.0) * slope_per_hour / 60.0

    return temperature_at


def make_rise_fit(**overrides: Any) -> RiseFit:
    """A good fit of a 2-hour rise: 30 min of dead time, then 1 °C/h."""
    values: dict[str, Any] = {
        "dead_time_minutes": 30.0,
        "slope_per_hour": 1.0,
        "pre_slope_per_hour": 0.0,
        "plateau_minutes": None,
        "start_level": 18.0,
        "rmse": 0.03,
        "r_squared": 0.98,
        "grid_points": 121,
        "span_minutes": 120.0,
    }
    values.update(overrides)
    return RiseFit(**values)


def make_heating_rise(
    anchor: datetime | None = None,
    minutes: float = 120.0,
    fit: RiseFit | None = None,
    verdict: RiseVerdict = RiseVerdict.LEARNABLE,
    end_reason: RiseEnd = RiseEnd.TARGET_REACHED,
    readings: int = 12,
) -> HeatingRise:
    """A rise anchored on a setpoint step, with a good fit unless told otherwise."""
    anchor_time = anchor or get_test_datetime()
    return HeatingRise(
        device_id="climate.living_room",
        segment=RiseSegment(
            anchor_time=anchor_time,
            anchor_kind=AnchorKind.SETPOINT_STEP_UP,
            end_time=anchor_time + timedelta(minutes=minutes),
            end_reason=end_reason,
            target_temp=20.0,
        ),
        start_temp=18.0,
        end_temp=19.8,
        readings=readings,
        fit=fit if fit is not None else make_rise_fit(),
        disturbed=False,
        verdict=verdict,
    )
