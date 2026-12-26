"""Unit tests for the detection of cooling segments (#332)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.services.cooling_segment_detector import (
    CoolingSegmentDetector,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cooling import (
    CoolingDetection,
    CoolingRejection,
    CoolingSegmentEnd,
)
from tests.cooling_history import STOP, RoomHistory, daylight

UNTIL = STOP + timedelta(days=1)


def at(hours: float) -> datetime:
    return STOP + timedelta(hours=hours)


def detect(history: RoomHistory, until: datetime = UNTIL) -> CoolingDetection:
    return CoolingSegmentDetector().detect(history.build(), daylight(), until)


def test_a_night_gives_the_temperatures_at_each_duration() -> None:
    (segment,) = detect(RoomHistory().night(hours=4)).segments

    assert segment.start_time == STOP
    assert segment.start_temp == 20.0
    assert segment.duration_minutes == 240
    assert segment.end_reason is CoolingSegmentEnd.HEATING_RESUMED
    # The record at 4 h is the one of the heating that resumes: still the room temperature
    assert [sample.minutes for sample in segment.samples] == [30, 60, 90, 120, 180, 240]
    assert segment.samples[1].indoor_temp == pytest.approx(19.27, abs=0.01)
    assert segment.samples[1].avg_outdoor_temp == 5.0


@pytest.mark.parametrize("mode", ["heat", "auto", "heat_cool"])
def test_a_standard_climate_gives_the_same_segment(mode: str) -> None:
    assert detect(RoomHistory().night(mode=mode)).segments == detect(RoomHistory().night()).segments


def test_a_climate_without_action_gives_the_same_segment_with_a_lowered_setpoint() -> None:
    assert (
        detect(RoomHistory().night(action=False)).segments == detect(RoomHistory().night()).segments
    )


def test_a_climate_without_action_may_still_heat_just_below_the_room() -> None:
    history = RoomHistory().climate(at(-1), 20.0, None, target=20.0)
    for step in range(20):
        history.climate(at(step / 6), 20.0, None, target=19.5)

    assert detect(history) == CoolingDetection((), ())


@pytest.mark.parametrize("action", [True, False])
def test_a_thermostat_switched_off_is_learned(action: bool) -> None:
    (segment,) = detect(RoomHistory().night(action=action, mode="off")).segments

    assert segment.duration_minutes == 240


@pytest.mark.parametrize("mode", ["cool", "dry", "fan_only"])
def test_another_mode_than_heating_is_not_free_cooling(mode: str) -> None:
    history = RoomHistory().climate(at(-1), 20.0, "heating")
    for step in range(20):
        history.climate(at(step / 6), 20.0 - step / 10, "idle", mode=mode)

    assert detect(history).segments == ()


def test_the_safety_preset_is_not_learned_but_load_shedding_is() -> None:
    def night(preset: str) -> RoomHistory:
        history = RoomHistory().climate(at(-1), 20.0, "heating")
        for step in range(20):
            history.climate(at(step / 6), 20.0 - step / 20, "idle", preset=preset)
        return history

    assert detect(night("safety")).segments == ()
    assert len(detect(night("power")).segments) == 1


def test_a_heater_already_stopped_at_the_first_record_is_not_learned() -> None:
    history = RoomHistory()
    for step in range(20):
        history.climate(at(step / 6), 20.0 - step / 20)

    assert detect(history) == CoolingDetection((), ())


def test_a_short_heating_ends_the_segment() -> None:
    history = RoomHistory().night(hours=1.25)

    (segment,) = detect(history).segments

    assert segment.duration_minutes == 75
    assert [sample.minutes for sample in segment.samples] == [30, 60]


def test_a_stop_under_half_an_hour_is_too_short() -> None:
    detection = detect(RoomHistory().night(hours=1 / 3))

    assert detection == CoolingDetection((), (CoolingRejection.TOO_SHORT,))


def test_a_window_that_opens_ends_the_segment_whatever_the_thermostat_does() -> None:
    history = RoomHistory().night(hours=4).window(at(-5), False).window(at(1.5), True)

    (segment,) = detect(history).segments

    assert segment.duration_minutes == 90
    assert segment.end_reason is CoolingSegmentEnd.WINDOW_OPEN


def test_a_window_already_open_starts_no_segment() -> None:
    history = RoomHistory().night().window(at(-0.2), True).window(at(0.1), False)

    assert detect(history) == CoolingDetection((), (CoolingRejection.WINDOW_OPEN,))


def test_sunrise_ends_the_segment() -> None:
    (segment,) = detect(RoomHistory().night(hours=11)).segments

    assert segment.end_reason is CoolingSegmentEnd.SUNRISE
    assert segment.duration_minutes == 9.75 * 60
    assert segment.samples[-1].minutes == 480


def test_a_stop_in_daylight_starts_no_segment() -> None:
    history = RoomHistory().climate(at(-9), 20.0, "heating")  # 13:00
    for step in range(40):
        history.climate(at(-8 + step / 6), 20.0 - step / 20)

    assert detect(history) == CoolingDetection((), (CoolingRejection.DAYLIGHT,))


def test_daylight_is_not_checked_when_the_sun_position_is_unknown() -> None:
    history = RoomHistory().climate(at(-9), 20.0, "heating")
    for step in range(6):
        history.climate(at(-8 + step / 6), 20.0 - step / 20)
    detection = CoolingSegmentDetector().detect(history.build(), [], at(-7))

    assert len(detection.segments) == 1


def test_another_heat_source_ends_the_segment_at_the_lowest_reading() -> None:
    history = RoomHistory().climate(at(-1), 20.0, "heating")
    for hour, temp in ((0, 20.0), (1, 19.0), (2, 18.0), (2.5, 18.1), (3, 18.3), (4, 19.0)):
        history.climate(at(hour), temp)

    (segment,) = detect(history).segments

    assert segment.end_reason is CoolingSegmentEnd.OTHER_HEAT_SOURCE
    assert segment.duration_minutes == 120
    assert segment.samples[-1].indoor_temp == 18.0


def test_the_after_heat_of_an_emitter_is_kept() -> None:
    history = RoomHistory().climate(at(-1), 20.0, "heating")
    for hour, temp in ((0, 20.0), (1, 20.4), (2, 20.3), (3, 19.9), (4, 19.5)):
        history.climate(at(hour), temp)
    history.climate(at(5), 19.3, "heating")

    (segment,) = detect(history).segments

    assert segment.duration_minutes == 300
    assert segment.samples[1].indoor_temp == 20.4


def test_a_value_is_not_held_into_the_future() -> None:
    history = RoomHistory().night(hours=2, resume=False)

    (segment,) = detect(history, until=at(2)).segments

    assert segment.end_reason is CoolingSegmentEnd.DATA_END
    assert segment.duration_minutes == 120


def test_the_outdoor_temperature_is_weighted_by_time() -> None:
    history = RoomHistory().night(hours=2)
    history.outdoor(at(0.75), 1.0)

    (segment,) = detect(history).segments

    # 45 minutes at 5 °C then 15 at 1 °C
    assert segment.samples[1].avg_outdoor_temp == 4.0


def test_a_room_without_outdoor_source_keeps_its_temperatures() -> None:
    history = RoomHistory().climate(at(-1), 20.0, "heating")
    for step in range(12):
        history.climate(at(step / 6), 20.0 - step / 20)

    (segment,) = detect(history).segments

    assert not segment.has_outdoor_temp


def test_recorder_times_without_time_zone_are_read_as_utc() -> None:
    history = RoomHistory()
    history.climate(at(-1).replace(tzinfo=None), 20.0, "heating")
    for step in range(12):
        history.climate(at(step / 6).replace(tzinfo=None), 20.0 - step / 20)

    (segment,) = detect(history).segments

    assert segment.start_time == STOP
    assert segment.start_time.tzinfo is UTC


def test_records_without_attributes_do_not_break_the_detection() -> None:
    history = RoomHistory().night()
    for measurements in history.data.values():
        for measurement in measurements:
            object.__setattr__(measurement, "attributes", None)

    # Nothing but the setpoint tells the heater is stopped
    assert len(detect(history).segments) == 1
