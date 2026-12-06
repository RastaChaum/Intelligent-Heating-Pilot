"""Unit tests for the arrival measurement of driven preheats (#301).

The arrival is the time of the first reading within one sensor step of the target: a room
sensor holds its value until its next report, so no time between readings is invented (#359); a room not arrived within the hour after its slot is late by
at least that hour, or by the projection from its gap and slope when larger.
"""

from __future__ import annotations

import pytest

from custom_components.intelligent_heating_pilot.domain.constants import (
    ARRIVAL_ERROR_LIMIT_MINUTES,
    ARRIVAL_OBSERVATION_AFTER_SLOT_MINUTES,
    ARRIVAL_TOLERANCE_MINUTES,
)
from custom_components.intelligent_heating_pilot.domain.services.arrival_measurement import (
    ArrivalMeasurementService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.preheat_arrival import (
    ArrivalExclusionReason,
)
from tests.unit.domain.fixtures import ARRIVAL_SLOT_TIME, at_slot, make_arrival_observation

SERVICE = ArrivalMeasurementService()


class TestArrivalTime:
    """When the room counts as arrived."""

    def test_arrives_at_the_first_reading_at_the_level(self) -> None:
        # Level is 19.9: 19.6 is held until 20.2 is read at -20
        observation = make_arrival_observation([(-60, 19.0), (-40, 19.6), (-20, 20.2)])

        assert SERVICE.arrival_time(observation) == at_slot(-20)

    def test_one_sensor_step_below_the_target_is_arrived(self) -> None:
        observation = make_arrival_observation([(-30, 19.8), (-10, 19.9)])

        assert SERVICE.arrival_time(observation) == at_slot(-10)

    def test_a_long_hold_is_not_interpolated(self) -> None:
        # 06/12 smoothed values: 19.8 held 45 min, then 20.01; interpolating said +15.8 (#359)
        observation = make_arrival_observation([(-5.45, 19.8), (39.07, 20.01)])

        assert SERVICE.arrival_time(observation) == at_slot(39.07)

    def test_room_already_at_target_arrived_at_the_first_reading(self) -> None:
        observation = make_arrival_observation([(-90, 20.0)])

        assert SERVICE.arrival_time(observation) == at_slot(-90)

    def test_not_arrived_without_a_reading_at_the_level(self) -> None:
        observation = make_arrival_observation([(-60, 18.0), (0, 19.7)])

        assert SERVICE.arrival_time(observation) is None
        assert not SERVICE.has_arrived(observation)


class TestIsSettled:
    """When the arrival error stops changing."""

    def test_not_settled_before_the_slot_even_when_arrived(self) -> None:
        observation = make_arrival_observation([(-30, 20.0)])

        assert not SERVICE.is_settled(observation, at_slot(-1))

    def test_settled_at_the_slot_when_arrived(self) -> None:
        observation = make_arrival_observation([(-30, 20.0)])

        assert SERVICE.is_settled(observation, at_slot(0))

    def test_not_settled_while_watched_after_the_slot(self) -> None:
        observation = make_arrival_observation([(-30, 19.0)])

        assert not SERVICE.is_settled(observation, at_slot(59))

    def test_settled_once_the_observation_after_the_slot_is_over(self) -> None:
        observation = make_arrival_observation([(-30, 19.0)])

        assert SERVICE.is_settled(observation, at_slot(ARRIVAL_OBSERVATION_AFTER_SLOT_MINUTES))


class TestMeasure:
    """The arrival error of a preheat."""

    def test_early_arrival_is_negative(self) -> None:
        observation = make_arrival_observation([(-60, 19.0), (-10, 20.0)])

        outcome = SERVICE.measure(observation, at_slot(0))

        assert outcome is not None
        assert outcome.reached
        assert outcome.error_minutes == pytest.approx(-10.0)
        assert outcome.gap_at_slot_c == 0.0

    def test_late_arrival_within_the_observation_is_measured(self) -> None:
        observation = make_arrival_observation([(-30, 19.0), (0, 19.5), (25, 19.9)])

        outcome = SERVICE.measure(observation, at_slot(25))

        assert outcome is not None
        assert outcome.reached
        assert outcome.error_minutes == pytest.approx(25.0)
        assert outcome.gap_at_slot_c == 0.5

    def test_not_arrived_is_late_by_at_least_the_observation(self) -> None:
        # Gap 0.3 °C to the level at 1 °C/h projects 18 min: the hour watched says more
        observation = make_arrival_observation([(-30, 19.0), (0, 19.6)])

        outcome = SERVICE.measure(observation, at_slot(90))

        assert outcome is not None
        assert not outcome.reached
        assert outcome.error_minutes == pytest.approx(ARRIVAL_OBSERVATION_AFTER_SLOT_MINUTES)

    def test_not_arrived_uses_the_projection_when_larger(self) -> None:
        # Gap 1.9 °C to the level at 1 °C/h: 114 min late
        observation = make_arrival_observation([(-30, 17.5), (0, 18.0)])

        outcome = SERVICE.measure(observation, at_slot(90))

        assert outcome is not None
        assert outcome.error_minutes == pytest.approx(114.0)

    def test_measured_early_by_a_new_preheat_uses_what_was_watched(self) -> None:
        observation = make_arrival_observation([(-30, 19.0), (0, 19.8)], slope=None)

        outcome = SERVICE.measure(observation, at_slot(20))

        assert outcome is not None
        assert not outcome.reached
        assert outcome.error_minutes == pytest.approx(20.0)

    def test_an_arrival_after_the_observation_is_not_reached(self) -> None:
        observation = make_arrival_observation([(-30, 19.0), (90, 20.0)], slope=None)

        outcome = SERVICE.measure(observation, at_slot(95))

        assert outcome is not None
        assert not outcome.reached
        assert outcome.error_minutes == pytest.approx(ARRIVAL_OBSERVATION_AFTER_SLOT_MINUTES)

    def test_the_error_is_capped(self) -> None:
        observation = make_arrival_observation([(-30, 10.0)], slope=0.5)

        outcome = SERVICE.measure(observation, at_slot(120))

        assert outcome is not None
        assert outcome.error_minutes == ARRIVAL_ERROR_LIMIT_MINUTES

    def test_no_reading_measures_nothing(self) -> None:
        assert SERVICE.measure(make_arrival_observation([]), at_slot(0)) is None

    def test_readings_only_after_the_slot_give_the_first_as_temperature_at_slot(self) -> None:
        observation = make_arrival_observation([(10, 19.5), (30, 20.0)])

        outcome = SERVICE.measure(observation, at_slot(30))

        assert outcome is not None
        assert outcome.gap_at_slot_c == 0.5

    def test_the_exclusion_and_identity_are_carried_over(self) -> None:
        observation = make_arrival_observation(
            [(-10, 20.0)], exclusion=ArrivalExclusionReason.USER_CHANGE
        )

        outcome = SERVICE.measure(observation, at_slot(0))

        assert outcome is not None
        assert outcome.exclusion is ArrivalExclusionReason.USER_CHANGE
        assert not outcome.counts
        assert outcome.slot_time == ARRIVAL_SLOT_TIME
        assert outcome.timeslot_id == observation.timeslot_id


class TestTolerance:
    """The tolerance is never tighter than one sensor step at the slope in effect."""

    @pytest.mark.parametrize(
        ("slope", "expected"),
        [
            (2.0, ARRIVAL_TOLERANCE_MINUTES),
            (0.4, ARRIVAL_TOLERANCE_MINUTES),
            (0.3, 20.0),
            (0.1, 60.0),
            (None, ARRIVAL_TOLERANCE_MINUTES),
            (0.0, ARRIVAL_TOLERANCE_MINUTES),
        ],
    )
    def test_tolerance_for_slope(self, slope: float | None, expected: float) -> None:
        assert SERVICE.tolerance_for(slope) == pytest.approx(expected)
