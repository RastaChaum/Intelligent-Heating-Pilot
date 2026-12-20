"""Unit tests for the value objects of preheat arrivals (#301)."""

from __future__ import annotations

from datetime import datetime

import pytest

from custom_components.intelligent_heating_pilot.domain.constants import ARRIVAL_MAX_READINGS
from custom_components.intelligent_heating_pilot.domain.value_objects.preheat_arrival import (
    ArrivalExclusionReason,
    ArrivalObservation,
    PredictionConfidence,
    TemperatureReading,
)
from tests.unit.domain.fixtures import (
    ARRIVAL_SLOT_TIME,
    at_slot,
    make_arrival_observation,
    make_preheat_outcome,
)


def test_a_reading_needs_a_timezone_and_a_finite_value() -> None:
    with pytest.raises(ValueError):
        TemperatureReading(datetime(2026, 12, 1, 7, 0), 20.0)
    with pytest.raises(ValueError):
        TemperatureReading(ARRIVAL_SLOT_TIME, float("nan"))


def test_an_unchanged_temperature_is_not_a_new_reading() -> None:
    observation = make_arrival_observation([(-30, 19.0)])

    same = observation.with_reading(TemperatureReading(at_slot(-20), 19.0))

    assert same is observation


def test_readings_are_bounded_to_the_latest() -> None:
    observation = make_arrival_observation([])
    for i in range(ARRIVAL_MAX_READINGS + 5):
        observation = observation.with_reading(TemperatureReading(at_slot(i), 10.0 + i / 100))

    assert len(observation.readings) == ARRIVAL_MAX_READINGS
    assert observation.readings[-1].time == at_slot(ARRIVAL_MAX_READINGS + 4)


def test_the_first_exclusion_reason_is_kept() -> None:
    observation = make_arrival_observation([]).excluded_for(ArrivalExclusionReason.DISTURBANCE)

    again = observation.excluded_for(ArrivalExclusionReason.USER_CHANGE)

    assert again.exclusion is ArrivalExclusionReason.DISTURBANCE


def test_moving_keeps_the_readings() -> None:
    observation = make_arrival_observation([(-30, 19.0)])

    moved = observation.moved_to(at_slot(15))

    assert moved.slot_time == at_slot(15)
    assert moved.readings == observation.readings


def test_an_observation_needs_an_identity_and_aware_times() -> None:
    with pytest.raises(ValueError):
        ArrivalObservation("", "s", ARRIVAL_SLOT_TIME, 20.0, 1.0, ARRIVAL_SLOT_TIME)
    with pytest.raises(ValueError):
        ArrivalObservation("id", "s", datetime(2026, 12, 1), 20.0, 1.0, ARRIVAL_SLOT_TIME)


def test_an_outcome_within_tolerance_includes_the_bound() -> None:
    assert make_preheat_outcome(-15.0).within_tolerance
    assert not make_preheat_outcome(15.1).within_tolerance


def test_an_outcome_rejects_an_invalid_error() -> None:
    with pytest.raises(ValueError):
        make_preheat_outcome(float("inf"))
    with pytest.raises(ValueError):
        make_preheat_outcome(0.0, tolerance_minutes=0.0)


def test_a_confidence_is_between_zero_and_one() -> None:
    with pytest.raises(ValueError):
        PredictionConfidence(1.2, 1, 1, 0.0, 0.0, 0.0, 0.0, 15.0)
    with pytest.raises(ValueError):
        PredictionConfidence(0.5, 1, 2, 0.0, 0.0, 0.0, 0.0, 15.0)
