"""Unit tests for the prediction confidence derived from measured arrivals (#301)."""

from __future__ import annotations

import pytest

from custom_components.intelligent_heating_pilot.domain.constants import (
    ARRIVAL_FULL_CONFIDENCE_PREHEATS,
    ARRIVAL_SCORE_ASYMMETRY,
    ARRIVAL_SCORE_HALF_WIDTH_MINUTES,
    ARRIVAL_TOLERANCE_MINUTES,
)
from custom_components.intelligent_heating_pilot.domain.services.prediction_confidence import (
    PredictionConfidenceService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.preheat_arrival import (
    ArrivalExclusionReason,
    ArrivalPriority,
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


LATE_HALF_WIDTH = ARRIVAL_SCORE_HALF_WIDTH_MINUTES / ARRIVAL_SCORE_ASYMMETRY
EARLY_HALF_WIDTH = ARRIVAL_SCORE_HALF_WIDTH_MINUTES * ARRIVAL_SCORE_ASYMMETRY


class TestArrivalScore:
    """Each arrival scores on a bell, narrower on the side the priority punishes."""

    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (0.0, 1.0),
            (LATE_HALF_WIDTH, 0.5),
            (-EARLY_HALF_WIDTH, 0.5),
            (2 * LATE_HALF_WIDTH, 0.0625),
            (-2 * EARLY_HALF_WIDTH, 0.0625),
        ],
        ids=["on-the-slot", "late-half", "early-half", "late-twice", "early-twice"],
    )
    def test_comfort_bell(self, error: float, expected: float) -> None:
        assert SERVICE.arrival_score(make_preheat_outcome(error)) == pytest.approx(expected)

    def test_comfort_punishes_lateness_more(self) -> None:
        late = SERVICE.arrival_score(make_preheat_outcome(20.0))
        early = SERVICE.arrival_score(make_preheat_outcome(-20.0))

        assert late < early

    def test_economy_punishes_earliness_more(self) -> None:
        economy = PredictionConfidenceService(ArrivalPriority.ECONOMY)

        assert economy.arrival_score(make_preheat_outcome(-LATE_HALF_WIDTH)) == pytest.approx(0.5)
        assert economy.arrival_score(make_preheat_outcome(EARLY_HALF_WIDTH)) == pytest.approx(0.5)

    def test_the_mean_of_the_two_half_widths_is_about_thirty_minutes(self) -> None:
        mean_score = (
            SERVICE.arrival_score(make_preheat_outcome(30.0))
            + SERVICE.arrival_score(make_preheat_outcome(-30.0))
        ) / 2

        assert mean_score == pytest.approx(0.5, abs=0.01)

    def test_a_slow_room_gets_a_wider_bell(self) -> None:
        slow = make_preheat_outcome(2 * LATE_HALF_WIDTH, tolerance_minutes=30.0)

        assert SERVICE.arrival_score(slow) == pytest.approx(0.5)

    def test_every_improvement_counts(self) -> None:
        scores = [SERVICE.arrival_score(make_preheat_outcome(e)) for e in (60, 40, 20, 14, 5)]

        assert scores == sorted(scores)
        assert len(set(scores)) == len(scores)


def test_all_on_the_slot_gives_full_confidence() -> None:
    outcomes = [make_preheat_outcome(0.0, days_ago=d) for d in range(5)]

    assert SERVICE.calculate(outcomes, NOW).confidence == pytest.approx(1.0)


def test_one_preheat_on_the_slot_is_scaled_down() -> None:
    confidence = SERVICE.calculate([make_preheat_outcome(0.0)], NOW)

    assert confidence.confidence == pytest.approx(1 / ARRIVAL_FULL_CONFIDENCE_PREHEATS)


def test_four_close_arrivals_and_a_late_one_the_same_day() -> None:
    outcomes = [make_preheat_outcome(e) for e in (-5.0, 3.0, 10.0, -12.0, 40.0)]

    confidence = SERVICE.calculate(outcomes, NOW)

    assert confidence.confidence == pytest.approx(0.79, abs=0.01)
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
    assert recent_good > 0.85 > 0.75 > recent_bad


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
    nominal = [make_preheat_outcome(18.0, days_ago=d) for d in range(5)]
    slow = [make_preheat_outcome(18.0, days_ago=d, tolerance_minutes=20.0) for d in range(5)]

    nominal_confidence = SERVICE.calculate(nominal, NOW).confidence
    slow_confidence = SERVICE.calculate(slow, NOW).confidence

    assert nominal_confidence is not None and slow_confidence is not None
    assert slow_confidence > nominal_confidence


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
        "priority": "comfort",
    }
