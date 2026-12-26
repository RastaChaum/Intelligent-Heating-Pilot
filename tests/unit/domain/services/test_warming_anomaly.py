"""Unit tests for the warmings far faster than a room's others (#310)."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.services.learning_cycle_filter import (
    CycleLearningVerdict,
    learning_verdict,
)
from custom_components.intelligent_heating_pilot.domain.services.warming_anomaly import (
    mark_abnormal_warming,
    warming_limit,
    warming_peak,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import HeatingCycle
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    RiseVerdict,
    WarmingPeak,
)
from tests.unit.domain.fixtures import get_test_datetime

ANCHOR = get_test_datetime()
# Peaks of ordinary preheats of one room, in °C over 15 minutes
USUAL_GAINS = (0.3, 0.35, 0.3, 0.4, 0.35, 0.3, 0.4, 0.35)


def _readings(*values: tuple[float, float]) -> list[tuple[datetime, float]]:
    return [(ANCHOR + timedelta(minutes=minute), value) for minute, value in values]


def _cycle(day: int, gain: float | None, step: float = 0.05, **changes: object) -> HeatingCycle:
    start = ANCHOR + timedelta(days=day)
    cycle = HeatingCycle(
        device_id="climate.bathroom",
        start_time=start,
        end_time=start + timedelta(hours=1),
        target_temp=21.0,
        start_temp=18.0,
        end_temp=21.0,
        disturbed=False,
        heating_phase_observed=True,
        identification_verdict=RiseVerdict.LEARNABLE,
        warming_peak=WarmingPeak(gain=gain, sensor_step=step) if gain is not None else None,
    )
    return replace(cycle, **changes)  # type: ignore[arg-type]


def _room(gains: tuple[float, ...] = USUAL_GAINS, step: float = 0.05) -> list[HeatingCycle]:
    return [_cycle(day, gain, step) for day, gain in enumerate(gains)]


class TestWarmingPeak:
    def test_the_fastest_quarter_of_an_hour_is_kept(self) -> None:
        readings = _readings((0, 18.0), (30, 18.1), (60, 18.3), (65, 19.0), (70, 19.6))

        peak = warming_peak(readings, ANCHOR, ANCHOR + timedelta(minutes=70))

        assert peak is not None
        assert peak.gain == pytest.approx(1.5)
        assert peak.per_hour == pytest.approx(6.0)
        assert peak.sensor_step == pytest.approx(0.1)

    def test_a_jump_after_a_long_steady_reading_counts_from_the_held_value(self) -> None:
        peak = warming_peak(
            _readings((0, 18.0), (90, 19.5)), ANCHOR, ANCHOR + timedelta(minutes=90)
        )

        assert peak is not None
        assert peak.gain == pytest.approx(1.5)

    @pytest.mark.parametrize("outlier", [16.0, 20.0])
    def test_one_outlier_reading_is_not_a_warming(self, outlier: float) -> None:
        readings = _readings((0, 18.0), (30, outlier), (31, 18.0), (60, 18.2))

        peak = warming_peak(readings, ANCHOR, ANCHOR + timedelta(minutes=60))

        assert peak is not None
        assert peak.gain == pytest.approx(0.2)

    def test_what_happens_after_the_rise_does_not_count(self) -> None:
        readings = _readings((0, 18.0), (30, 18.2), (45, 25.0))

        peak = warming_peak(readings, ANCHOR, ANCHOR + timedelta(minutes=40))

        assert peak is not None
        assert peak.gain == pytest.approx(0.2)

    @pytest.mark.parametrize(
        "readings", [[], _readings((0, 18.0)), _readings((0, 19.0), (9, 18.5))]
    )
    def test_a_room_that_never_warmed_has_no_peak(
        self, readings: list[tuple[datetime, float]]
    ) -> None:
        assert warming_peak(readings, ANCHOR, ANCHOR + timedelta(hours=1)) is None


class TestAbnormalWarming:
    def test_a_shower_stands_out_of_the_other_cycles(self) -> None:
        marked = mark_abnormal_warming([*_room(), _cycle(20, 1.5)])

        assert [cycle.abnormal_warming for cycle in marked] == [False] * 8 + [True]
        assert learning_verdict(marked[-1]) is CycleLearningVerdict.ABNORMAL_WARMING

    def test_a_room_that_always_heats_fast_has_no_anomaly(self) -> None:
        marked = mark_abnormal_warming(_room((1.4, 1.5, 1.6, 1.5, 1.4, 1.5, 1.6, 1.5, 1.5)))

        assert not any(cycle.abnormal_warming for cycle in marked)

    def test_identical_peaks_leave_room_for_the_rounding_of_the_sensor(self) -> None:
        room = _room((0.5,) * 8, step=0.5)

        one_step_more = mark_abnormal_warming([*room, _cycle(20, 1.0, 0.5)])
        far_more = mark_abnormal_warming([*room, _cycle(20, 2.0, 0.5)])

        assert not one_step_more[-1].abnormal_warming
        assert far_more[-1].abnormal_warming

    def test_too_few_cycles_give_no_limit(self) -> None:
        cycles = [*_room(USUAL_GAINS[:6]), _cycle(20, 1.5)]

        assert warming_limit(cycles) is None
        assert not any(cycle.abnormal_warming for cycle in mark_abnormal_warming(cycles))

    def test_cycles_excluded_by_the_user_do_not_set_what_is_usual(self) -> None:
        showers = [_cycle(30 + day, 1.5, excluded=True) for day in range(12)]

        marked = mark_abnormal_warming([*_room(), *showers, _cycle(60, 1.5)])

        assert marked[-1].abnormal_warming
        assert learning_verdict(marked[-2]) is CycleLearningVerdict.EXCLUDED

    def test_a_cycle_without_a_peak_is_left_as_it_is(self) -> None:
        marked = mark_abnormal_warming([*_room(), _cycle(20, None)])

        assert learning_verdict(marked[-1]) is CycleLearningVerdict.USED

    @pytest.mark.parametrize(
        ("verdict", "expected"),
        [
            (RiseVerdict.NOT_IDENTIFIABLE, CycleLearningVerdict.ABNORMAL_WARMING),
            (RiseVerdict.DISTURBED, CycleLearningVerdict.DISTURBED),
        ],
    )
    def test_the_shower_names_why_a_rise_is_bent_but_not_a_disturbance(
        self, verdict: RiseVerdict, expected: CycleLearningVerdict
    ) -> None:
        marked = mark_abnormal_warming([*_room(), _cycle(20, 1.5, identification_verdict=verdict)])

        assert learning_verdict(marked[-1]) is expected

    def test_a_former_mark_is_cleared_when_the_cycle_is_usual_again(self) -> None:
        marked = mark_abnormal_warming([*_room(), _cycle(20, 0.35, abnormal_warming=True)])

        assert not marked[-1].abnormal_warming

    def test_cycles_can_be_judged_against_the_others_of_the_room(self) -> None:
        [marked] = mark_abnormal_warming([_cycle(20, 1.5)], references=_room())

        assert marked.abnormal_warming
