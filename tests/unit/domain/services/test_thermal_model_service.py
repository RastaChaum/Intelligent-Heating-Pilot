"""Unit tests for the cooling model of a room (#332)."""

from __future__ import annotations

import pytest

from custom_components.intelligent_heating_pilot.domain.services.thermal_model_service import (
    ThermalModelService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cooling import (
    CoolingModel,
    CoolingStatus,
    ForecastOutcome,
)
from tests.cooling_history import make_segment

SERVICE = ThermalModelService()


def model(speed: float, shape: float, max_minutes: int = 480) -> CoolingModel:
    return CoolingModel(speed**-shape, shape, True, max_minutes, 5, 15.0)


@pytest.mark.parametrize(("speed", "shape"), [(20.0, 1.0), (100.0, 0.5), (60.0, 0.6), (30.0, 1.4)])
def test_the_speed_and_the_shape_are_found(speed: float, shape: float) -> None:
    learned = SERVICE.learn([make_segment(n, speed=speed, shape=shape) for n in range(3)])

    assert learned is not None
    assert learned.shape == pytest.approx(shape)
    assert learned.speed_hours == pytest.approx(speed)
    assert learned.usual_gap == pytest.approx(15.0)


@pytest.mark.parametrize(
    ("speed", "shape", "after_1h", "after_4h"), [(20.0, 1.0, 0.73, 2.72), (100.0, 0.5, 1.43, 2.72)]
)
def test_a_straight_and_a_bent_drop(
    speed: float, shape: float, after_1h: float, after_4h: float
) -> None:
    segments = [make_segment(n, speed=speed, shape=shape) for n in range(3)]
    report = SERVICE.report(3, SERVICE.learn(segments))

    losses = dict(report.lost_by_minutes)
    assert losses[60] == pytest.approx(after_1h, abs=0.01)
    assert losses[240] == pytest.approx(after_4h, abs=0.01)
    assert report.lost_in_display_time == losses[60]


def test_too_few_nights_learn_nothing() -> None:
    segments = [make_segment(0), make_segment(1)]

    assert SERVICE.learn(segments) is None
    assert SERVICE.report(2, None).status is CoolingStatus.LEARNING
    assert SERVICE.report(0, None).status is CoolingStatus.NO_SEGMENT


def test_the_model_reaches_as_far_as_three_nights_did() -> None:
    hours = [1.5, 3, 4, 6, 8]
    learned = SERVICE.learn([make_segment(n, hours=h) for n, h in enumerate(hours)])

    assert learned is not None
    assert learned.max_minutes == 240


def test_half_an_hour_learns_but_shows_nothing_yet() -> None:
    learned = SERVICE.learn([make_segment(n, hours=0.5) for n in range(3)])
    report = SERVICE.report(3, learned)

    # A single duration cannot tell the shape: the straight line is kept
    assert learned is not None
    assert learned.shape == 1.0
    assert report.lost_in_display_time is None
    assert report.status is CoolingStatus.LEARNING


def test_a_minority_of_aired_nights_hardly_moves_the_result() -> None:
    usual = [make_segment(n, speed=60.0, shape=0.6) for n in range(8)]
    aired = [make_segment(8 + n, speed=60.0 / 3 ** (1 / 0.6), shape=0.6) for n in range(2)]

    def lost(segments: list) -> float:
        value = SERVICE.report(len(segments), SERVICE.learn(segments)).lost_in_display_time
        assert value is not None
        return value

    assert lost(usual + aired) == pytest.approx(lost(usual), abs=0.2)


def test_a_small_gap_with_the_outside_teaches_nothing() -> None:
    assert SERVICE.learn([make_segment(n, gap=2.0) for n in range(5)]) is None


def test_a_room_without_outdoor_source_learns_its_drop_in_degrees() -> None:
    learned = SERVICE.learn([make_segment(n, outdoor=None) for n in range(3)])
    report = SERVICE.report(3, learned)

    assert learned is not None
    assert not learned.uses_outdoor
    assert learned.speed_hours is None
    assert report.lost_in_display_time == pytest.approx(0.73, abs=0.05)
    assert SERVICE.predict_temperature(learned, 21.0, None, 60).value == pytest.approx(
        21.0 - (report.lost_in_display_time or 0)
    )
    assert SERVICE.time_to_cool(learned, 21.0, 20.27, None).value == pytest.approx(60, abs=5)


def test_an_outdoor_source_added_later_takes_over_after_three_nights() -> None:
    old = [make_segment(n, outdoor=None) for n in range(4)]
    new = [make_segment(4 + n) for n in range(3)]

    before, after = SERVICE.learn(old + new[:2]), SERVICE.learn(old + new)

    assert before is not None and not before.uses_outdoor
    assert after is not None and after.uses_outdoor
    assert after.segments_count == 3


def test_a_room_that_does_not_cool_never_reaches_a_floor() -> None:
    learned = SERVICE.learn([make_segment(n, speed=1e9) for n in range(3)])
    assert learned is not None

    forecast = SERVICE.time_to_cool(learned, 20.0, 19.0, 5.0)

    assert forecast.outcome is ForecastOutcome.BEYOND_LEARNED_RANGE
    assert forecast.at_least_minutes == 480


def test_a_room_that_only_warms_up_is_not_given_a_negative_loss() -> None:
    warming = [make_segment(n, speed=-1000.0) for n in range(3)]
    learned = SERVICE.learn(warming)

    assert learned is not None
    assert learned.rate == 0.0
    assert learned.speed_hours is None
    assert SERVICE.predict_temperature(learned, 20.0, 5.0, 60).value == 20.0
    assert SERVICE.time_to_cool(learned, 20.0, 19.0, 5.0).outcome is (
        ForecastOutcome.BEYOND_LEARNED_RANGE
    )


@pytest.mark.parametrize(
    ("speed", "shape", "floor", "minutes"),
    [(20.0, 1.0, 19.0, 82.8), (100.0, 0.5, 18.0, 122.9)],
)
def test_time_to_cool(speed: float, shape: float, floor: float, minutes: float) -> None:
    forecast = SERVICE.time_to_cool(model(speed, shape), 20.0, floor, 5.0)

    assert forecast.outcome is ForecastOutcome.KNOWN
    assert forecast.value == pytest.approx(minutes, abs=0.1)
    # The temperature predicted at that time is the floor
    back = SERVICE.predict_temperature(model(speed, shape), 20.0, 5.0, minutes)
    assert back.value == pytest.approx(floor, abs=0.01)


def test_nothing_is_predicted_beyond_the_learned_range() -> None:
    learned = model(20.0, 1.0, max_minutes=240)

    assert SERVICE.predict_temperature(learned, 20.0, 5.0, 300).outcome is (
        ForecastOutcome.BEYOND_LEARNED_RANGE
    )
    forecast = SERVICE.time_to_cool(learned, 20.0, 12.0, 5.0)
    assert forecast.outcome is ForecastOutcome.BEYOND_LEARNED_RANGE
    assert forecast.value is None
    assert forecast.at_least_minutes == 240


def test_the_reasons_not_to_answer_are_told_apart() -> None:
    assert SERVICE.predict_temperature(None, 20.0, 5.0, 60).outcome is ForecastOutcome.NOT_LEARNED
    assert SERVICE.time_to_cool(None, 20.0, 19.0, 5.0).outcome is ForecastOutcome.NOT_LEARNED
    learned = model(20.0, 1.0)
    assert SERVICE.predict_temperature(learned, 20.0, None, 60).outcome is (
        ForecastOutcome.NO_OUTDOOR_TEMP
    )
    assert SERVICE.time_to_cool(learned, 20.0, 19.0, None).outcome is (
        ForecastOutcome.NO_OUTDOOR_TEMP
    )


def test_limits_of_the_time_to_cool() -> None:
    learned = model(20.0, 1.0)

    # Already at the floor
    assert SERVICE.time_to_cool(learned, 19.0, 19.0, 5.0).value == 0.0
    # The outside is warmer than the floor: never reached
    assert SERVICE.time_to_cool(learned, 20.0, 18.0, 18.5).outcome is (
        ForecastOutcome.BEYOND_LEARNED_RANGE
    )
