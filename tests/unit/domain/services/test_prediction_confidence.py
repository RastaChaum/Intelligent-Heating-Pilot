"""Unit tests for the prediction confidence derived from measured arrivals (#301)."""

from __future__ import annotations

import pytest

from custom_components.intelligent_heating_pilot.domain.constants import (
    ARRIVAL_FULL_CONFIDENCE_PREHEATS,
    ARRIVAL_TOLERANCE_MINUTES,
)
from custom_components.intelligent_heating_pilot.domain.services.prediction_confidence import (
    PredictionConfidenceService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.preheat_arrival import (
    ArrivalExclusionReason,
)
from tests.unit.domain.fixtures import ARRIVAL_SLOT_TIME, make_preheat_outcome

SERVICE = PredictionConfidenceService()
NOW = ARRIVAL_SLOT_TIME


def test_no_preheat_gives_an_unknown_confidence() -> None:
    confidence = SERVICE.calculate([], NOW)

    assert confidence.confidence is None
    assert confidence.preheats_count == 0
    assert confidence.median_error_minutes is None
    assert confidence.tolerance_minutes == ARRIVAL_TOLERANCE_MINUTES


def test_all_on_time_gives_full_confidence() -> None:
    outcomes = [make_preheat_outcome(5.0, days_ago=d) for d in range(5)]

    assert SERVICE.calculate(outcomes, NOW).confidence == pytest.approx(1.0)


def test_one_preheat_on_time_is_scaled_down() -> None:
    confidence = SERVICE.calculate([make_preheat_outcome(0.0)], NOW)

    assert confidence.confidence == pytest.approx(1 / ARRIVAL_FULL_CONFIDENCE_PREHEATS)


def test_four_of_five_on_time_the_same_day() -> None:
    outcomes = [make_preheat_outcome(e) for e in (-5.0, 3.0, 10.0, -12.0, 40.0)]

    confidence = SERVICE.calculate(outcomes, NOW)

    assert confidence.confidence == pytest.approx(0.8)
    assert confidence.within_tolerance_count == 4
    assert confidence.median_error_minutes == pytest.approx(3.0)
    assert confidence.mean_error_minutes == pytest.approx(7.2)
    assert confidence.mean_absolute_error_minutes == pytest.approx(14.0)


def test_recent_preheats_weigh_more() -> None:
    old_miss = make_preheat_outcome(60.0, days_ago=14)
    recent_hits = [make_preheat_outcome(0.0, days_ago=d) for d in range(4)]
    recent_miss = make_preheat_outcome(60.0, days_ago=0)
    old_hits = [make_preheat_outcome(0.0, days_ago=14 + d) for d in range(4)]

    recent_good = SERVICE.calculate([old_miss, *recent_hits], NOW).confidence
    recent_bad = SERVICE.calculate([recent_miss, *old_hits], NOW).confidence

    assert recent_good is not None and recent_bad is not None
    assert recent_good > 0.8 > recent_bad


def test_excluded_preheats_are_ignored() -> None:
    outcomes = [
        make_preheat_outcome(0.0),
        make_preheat_outcome(90.0, exclusion=ArrivalExclusionReason.USER_CHANGE),
        make_preheat_outcome(90.0, exclusion=ArrivalExclusionReason.DISTURBANCE),
    ]

    confidence = SERVICE.calculate(outcomes, NOW)

    assert confidence.preheats_count == 1
    assert confidence.mean_error_minutes == 0.0


def test_a_slow_room_is_judged_with_its_own_tolerance() -> None:
    outcomes = [make_preheat_outcome(18.0, days_ago=d, tolerance_minutes=20.0) for d in range(5)]

    assert SERVICE.calculate(outcomes, NOW).confidence == pytest.approx(1.0)


def test_median_of_an_even_count_and_last_error() -> None:
    outcomes = [
        make_preheat_outcome(10.0, days_ago=3),
        make_preheat_outcome(-20.0, days_ago=2),
        make_preheat_outcome(30.0, days_ago=1),
        make_preheat_outcome(0.0, days_ago=0),
    ]

    confidence = SERVICE.calculate(list(reversed(outcomes)), NOW)

    assert confidence.median_error_minutes == pytest.approx(5.0)
    assert confidence.last_error_minutes == 0.0


def test_the_issue_case_falls_below_one_half() -> None:
    """RC1: a room up to 57 min late on most mornings (SC-002)."""
    outcomes = [make_preheat_outcome(e, days_ago=d) for d, e in enumerate((57, 42, 5, 35, 50))]

    confidence = SERVICE.calculate(outcomes, NOW).confidence

    assert confidence is not None and confidence < 0.5


def test_attributes_are_rounded() -> None:
    outcomes = [make_preheat_outcome(e) for e in (1.234, 2.345)]

    attributes = SERVICE.calculate(outcomes, NOW).as_attributes()

    assert attributes == {
        "preheats_count": 2,
        "within_tolerance_count": 2,
        "median_error_minutes": 1.8,
        "mean_error_minutes": 1.8,
        "mean_absolute_error_minutes": 1.8,
        "last_error_minutes": pytest.approx(2.3, abs=0.051),
        "tolerance_minutes": ARRIVAL_TOLERANCE_MINUTES,
    }
