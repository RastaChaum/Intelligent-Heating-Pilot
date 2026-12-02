"""Unit tests for the rules behind the cycle table of the IHP card (#329).

Learning verdicts, cycles stored in an older format, and the exclusions applied to cycles.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from custom_components.intelligent_heating_pilot.domain.services.contextual_lhs_calculator_service import (
    ContextualLHSCalculatorService,
)
from custom_components.intelligent_heating_pilot.domain.services.cycle_exclusion_policy import (
    apply_exclusions,
    exclusion_key,
)
from custom_components.intelligent_heating_pilot.domain.services.cycle_record_format import (
    INFORMATION_RECORDED_SINCE_0_7_1,
    is_outdated_cycle_record,
    missing_cycle_information,
)
from custom_components.intelligent_heating_pilot.domain.services.global_lhs_calculator_service import (
    GlobalLHSCalculatorService,
)
from custom_components.intelligent_heating_pilot.domain.services.learning_cycle_filter import (
    CycleLearningVerdict,
    is_learnable_cycle,
    is_regulation_cycle,
    learning_verdict,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import (
    CycleExclusion,
    CycleExclusionReason,
    HeatingCycle,
)

START = datetime(2026, 11, 30, 5, 0)


def _cycle(
    start: datetime = START,
    rise: float = 2.0,
    hours: float = 2.0,
    **overrides: object,
) -> HeatingCycle:
    """A current-format cycle that warmed the room by ``rise`` °C over ``hours``."""
    values: dict[str, object] = {
        "device_id": "entry",
        "start_time": start,
        "end_time": start + timedelta(hours=hours),
        "target_temp": 20.0,
        "start_temp": 18.0,
        "end_temp": 18.0 + rise,
        "disturbed": False,
        "heating_phase_observed": True,
    }
    values.update(overrides)
    return HeatingCycle(**values)  # type: ignore[arg-type]


def _legacy(**overrides: object) -> HeatingCycle:
    """A cycle stored before 0.7.1: no disturbance, no heating phase recorded."""
    return _cycle(disturbed=None, heating_phase_observed=None, **overrides)


class TestLearningVerdict:
    """The verdict names why a cycle is not learned from, with the learning rule."""

    @pytest.mark.parametrize(
        ("cycle", "verdict"),
        [
            (_cycle(), CycleLearningVerdict.USED),
            (_cycle(excluded=True), CycleLearningVerdict.EXCLUDED),
            (_cycle(disturbed=True), CycleLearningVerdict.DISTURBED),
            (_cycle(heating_phase_observed=False), CycleLearningVerdict.NO_HEATING_PHASE),
            (_cycle(rise=-0.2), CycleLearningVerdict.NO_HEATING_SLOPE),
            (_legacy(), CycleLearningVerdict.USED),
            (_legacy(rise=0.1), CycleLearningVerdict.LEGACY_TOO_SLOW),
        ],
    )
    def test_verdict(self, cycle: HeatingCycle, verdict: CycleLearningVerdict) -> None:
        assert learning_verdict(cycle) is verdict
        assert is_learnable_cycle(cycle) is (verdict is CycleLearningVerdict.USED)

    def test_exclusion_comes_before_any_other_reason(self) -> None:
        assert learning_verdict(_cycle(disturbed=True, excluded=True)) is (
            CycleLearningVerdict.EXCLUDED
        )

    def test_excluded_cycle_is_left_out_of_the_global_slope(self) -> None:
        fast = _cycle(rise=3.0)
        slow = _cycle(start=START + timedelta(days=1), rise=1.0)
        calculator = GlobalLHSCalculatorService()

        assert calculator.calculate_global_lhs([replace(fast, excluded=True), slow]) == (
            pytest.approx(0.5)
        )

    def test_hour_whose_cycles_are_all_excluded_is_rejected(self) -> None:
        """It must fall back to the global slope instead of keeping an old value."""
        calculator = ContextualLHSCalculatorService()
        cycle = _cycle(excluded=True)

        by_hour = calculator.calculate_contextual_lhs_by_hour([cycle])

        assert calculator.extract_hour_from_cycle(cycle) in by_hour.rejected_hours
        assert by_hour.learned == {}


def _pulse(start_temp: float = 19.76, rise: float = -0.06, **overrides: object) -> HeatingCycle:
    """A cycle that started ``20.0 - start_temp`` below its target and never warmed the room."""
    values: dict[str, object] = {
        "start_temp": start_temp,
        "end_temp": start_temp + rise,
        "hours": 1.0,
        "heating_phase_observed": False,
    }
    values.update(overrides)
    return _cycle(**values)  # type: ignore[arg-type]


class TestRegulationCycle:
    """A pulse that holds the room just below its target is not a preheat (#345)."""

    @pytest.mark.parametrize(
        ("cycle", "regulation"),
        [
            (_pulse(), True),
            (_pulse(start_temp=19.75), True),
            # 20.0 - 19.5 is exactly the gap: a preheat, however short
            (_pulse(start_temp=19.5), False),
            (_pulse(start_temp=19.0), False),
            # The room warmed: a short preheat, learnable, never hidden
            (_pulse(heating_phase_observed=True, rise=0.6), False),
            # Stored before the heating phase was recorded: nothing tells it apart
            (_pulse(heating_phase_observed=None, disturbed=None), False),
        ],
    )
    def test_regulation_cycle(self, cycle: HeatingCycle, regulation: bool) -> None:
        assert is_regulation_cycle(cycle) is regulation

    def test_gap_is_measured_on_unrounded_values(self) -> None:
        """19.8 °C shown on the card may be 19.76 °C: the gap is 0.24 °C, not 0.2 °C."""
        assert is_regulation_cycle(_pulse(start_temp=19.76, target_temp=20.0)) is True

    @pytest.mark.parametrize(
        ("cycle", "verdict"),
        [
            (_pulse(), CycleLearningVerdict.REGULATION),
            (_pulse(start_temp=19.0), CycleLearningVerdict.NO_HEATING_PHASE),
            (_pulse(disturbed=True), CycleLearningVerdict.DISTURBED),
            (_pulse(excluded=True), CycleLearningVerdict.EXCLUDED),
        ],
    )
    def test_verdict_keeps_the_more_important_reason_first(
        self, cycle: HeatingCycle, verdict: CycleLearningVerdict
    ) -> None:
        assert learning_verdict(cycle) is verdict
        assert is_learnable_cycle(cycle) is False

    def test_regulation_cycle_is_left_out_of_the_global_slope(self) -> None:
        preheat = _cycle(rise=1.0)
        pulse = _pulse(start=START + timedelta(days=1), rise=0.1)

        assert GlobalLHSCalculatorService().calculate_global_lhs([preheat, pulse]) == (
            pytest.approx(0.5)
        )


class TestCycleRecordFormat:
    """A cycle without learning status was stored before 0.7.1."""

    def test_current_cycle_is_not_outdated(self) -> None:
        cycle = _cycle()

        assert is_outdated_cycle_record(cycle) is False
        assert missing_cycle_information(cycle) == ()

    def test_current_cycle_without_plateau_or_slot_is_not_outdated(self) -> None:
        """Having no plateau is a fact about the cycle, not a missing record."""
        assert missing_cycle_information(_cycle(plateau_start_time=None)) == ()

    def test_legacy_cycle_misses_everything_recorded_since_0_7_1(self) -> None:
        cycle = _legacy(dead_time_cycle_minutes=20.0)

        assert is_outdated_cycle_record(cycle) is True
        assert missing_cycle_information(cycle) == INFORMATION_RECORDED_SINCE_0_7_1

    def test_half_recorded_status_is_outdated(self) -> None:
        cycle = _cycle(heating_phase_observed=None)

        assert is_outdated_cycle_record(cycle) is True
        assert missing_cycle_information(cycle) == (
            "heating_phase_observed",
            "dead_time_end_temp",
            "scheduled_slot_time",
            "plateau",
        )


class TestExclusionPolicy:
    """Exclusions match a cycle by its start, whatever the clock it was loaded with."""

    def test_naive_start_is_read_as_utc(self) -> None:
        assert exclusion_key(START) == START.replace(tzinfo=UTC)

    def test_aware_start_is_brought_to_utc(self) -> None:
        paris = START.replace(tzinfo=timezone(timedelta(hours=1)))

        assert exclusion_key(paris) == datetime(2026, 11, 30, 4, 0, tzinfo=UTC)

    def test_exclusion_matches_naive_and_aware_cycles(self) -> None:
        naive = _cycle()
        aware = _cycle(start=START.replace(tzinfo=UTC))
        other = _cycle(start=START + timedelta(days=1))
        exclusions = [CycleExclusion(START.replace(tzinfo=UTC))]

        marked = apply_exclusions([naive, aware, other], exclusions)

        assert [cycle.excluded for cycle in marked] == [True, True, False]

    def test_cycles_keep_their_order_and_unchanged_ones_are_not_copied(self) -> None:
        cycles = [_cycle(start=START + timedelta(days=d)) for d in (2, 0, 1)]

        marked = apply_exclusions(cycles, [])

        assert all(m is c for m, c in zip(marked, cycles, strict=True))

    def test_stale_exclusion_flag_is_cleared(self) -> None:
        """A cycle re-included by the user must not stay marked."""
        assert apply_exclusions([_cycle(excluded=True)], [])[0].excluded is False

    def test_outdated_format_exclusion_applies_while_the_cycle_is_outdated(self) -> None:
        exclusion = CycleExclusion(START.replace(tzinfo=UTC), CycleExclusionReason.OUTDATED_FORMAT)

        assert apply_exclusions([_legacy()], [exclusion])[0].excluded is True

    def test_outdated_format_exclusion_lapses_once_stored_in_current_format(self) -> None:
        exclusion = CycleExclusion(START.replace(tzinfo=UTC), CycleExclusionReason.OUTDATED_FORMAT)

        assert apply_exclusions([_cycle()], [exclusion])[0].excluded is False

    def test_user_exclusion_applies_whatever_the_format(self) -> None:
        exclusion = CycleExclusion(START.replace(tzinfo=UTC), CycleExclusionReason.USER)

        assert apply_exclusions([_cycle()], [exclusion])[0].excluded is True

    def test_exclusion_needs_an_aware_start(self) -> None:
        with pytest.raises(ValueError, match="timezone"):
            CycleExclusion(START)
