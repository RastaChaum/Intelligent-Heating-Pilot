"""Unit tests for the card's read model and the exclusion of cycles (#329).

Edge cases only; the user-visible behavior is in tests/features/cycle_exclusion.feature.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from custom_components.intelligent_heating_pilot.domain.services.learning_cycle_filter import (
    CycleLearningVerdict,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import (
    ClimateSnapshot,
    CycleExclusion,
    CycleExclusionReason,
    HeatingCycle,
    PreheatRecord,
    SlotAction,
)
from tests.cycle_exclusion_stack import DEVICE_ID, build_learning_stack

DAY = datetime(2026, 11, 20, 5, 0, tzinfo=UTC)


def _cycle(day: int, rise: float = 2.0, legacy: bool = False, hour: int = 5) -> HeatingCycle:
    start = DAY + timedelta(days=day, hours=hour - 5)
    return HeatingCycle(
        device_id=DEVICE_ID,
        start_time=start,
        end_time=start + timedelta(hours=2),
        target_temp=21.0,
        start_temp=17.0,
        end_temp=17.0 + rise,
        disturbed=None if legacy else False,
        heating_phase_observed=None if legacy else True,
    )


class TestManageCycleExclusions:
    async def test_unknown_start_time_is_ignored_and_nothing_is_relearned(self) -> None:
        stack = build_learning_stack([_cycle(0)])
        stack.heating_cycle_manager.relearn_from_stored_cycles = AsyncMock()

        changed = await stack.exclusions.set_excluded([DAY + timedelta(days=9)], True)

        assert changed == 0
        assert await stack.exclusion_storage.get_exclusions(DEVICE_ID) == ()
        stack.heating_cycle_manager.relearn_from_stored_cycles.assert_not_awaited()
        stack.on_learning_changed.assert_not_awaited()

    async def test_excluding_twice_changes_nothing_the_second_time(self) -> None:
        stack = build_learning_stack([_cycle(0)])

        assert await stack.exclusions.set_excluded([DAY], True) == 1
        assert await stack.exclusions.set_excluded([DAY], True) == 0

    async def test_exclude_outdated_keeps_a_user_exclusion_and_its_reason(self) -> None:
        stack = build_learning_stack([_cycle(0, legacy=True), _cycle(1, legacy=True)])
        await stack.exclusions.set_excluded([DAY], True)

        excluded = await stack.exclusions.exclude_outdated()

        assert excluded == 1
        reasons = {
            e.start_time: e.reason for e in await stack.exclusion_storage.get_exclusions(DEVICE_ID)
        }
        assert reasons == {
            DAY: CycleExclusionReason.USER,
            DAY + timedelta(days=1): CycleExclusionReason.OUTDATED_FORMAT,
        }

    async def test_exclude_outdated_without_outdated_cycle_relearns_nothing(self) -> None:
        stack = build_learning_stack([_cycle(0)])

        assert await stack.exclusions.exclude_outdated() == 0
        stack.on_learning_changed.assert_not_awaited()

    async def test_excluding_every_cycle_falls_back_to_the_default_slope(self) -> None:
        stack = build_learning_stack([_cycle(0)])
        await stack.relearn()

        await stack.exclusions.set_excluded([DAY], True)

        assert await stack.lhs_manager.get_global_lhs() == pytest.approx(2.0)


class TestExclusionsInLearning:
    async def test_anticipation_window_sees_the_exclusions(self) -> None:
        stack = build_learning_stack([_cycle(0), _cycle(1)])
        await stack.exclusions.set_excluded([DAY], True)

        cycles = await stack.heating_cycle_manager.get_cycles_for_window(
            DEVICE_ID, DAY - timedelta(days=1), DAY + timedelta(days=2)
        )

        assert [c.excluded for c in cycles] == [True, False]

    async def test_unreadable_exclusions_do_not_stop_learning(self) -> None:
        stack = build_learning_stack([_cycle(0, rise=3.0)])
        stack.exclusion_storage.get_exclusions = AsyncMock(side_effect=OSError("disk"))

        await stack.relearn()

        assert await stack.lhs_manager.get_global_lhs() == pytest.approx(1.5)

    async def test_relearn_also_learns_the_dead_time(self) -> None:
        cycle = _cycle(0)
        stack = build_learning_stack(
            [HeatingCycle(**{**cycle.__dict__, "dead_time_cycle_minutes": 25.0})]
        )

        await stack.relearn()

        assert stack.lhs_storage.dead_time == pytest.approx(25.0)


class TestLearningInsights:
    async def test_cycles_carry_verdict_hour_and_exclusion_reason(self) -> None:
        stack = build_learning_stack([_cycle(0, legacy=True), _cycle(1), _cycle(2, rise=-0.5)])
        await stack.exclusions.exclude_outdated()

        insight = await stack.insights.get_cycles()

        assert insight.retention_days == 30
        assert [i.verdict for i in insight.cycles] == [
            CycleLearningVerdict.EXCLUDED,
            CycleLearningVerdict.USED,
            CycleLearningVerdict.NO_HEATING_SLOPE,
        ]
        assert insight.cycles[0].exclusion_reason is CycleExclusionReason.OUTDATED_FORMAT
        assert insight.cycles[1].exclusion_reason is None
        assert insight.cycles[1].contextual_hour == 7
        assert insight.count(CycleLearningVerdict.USED) == 1
        assert insight.outdated_count == 1

    async def test_cycles_are_oldest_first(self) -> None:
        stack = build_learning_stack([_cycle(2), _cycle(0), _cycle(1)])

        insight = await stack.insights.get_cycles()

        assert [i.cycle.start_time for i in insight.cycles] == sorted(
            i.cycle.start_time for i in insight.cycles
        )

    async def test_slopes_count_cycles_and_report_rejected_hours(self) -> None:
        stack = build_learning_stack(
            [_cycle(0, rise=2.0), _cycle(1, rise=4.0), _cycle(0, hour=15, rise=2.0)]
        )
        await stack.relearn()
        await stack.exclusions.set_excluded([DAY + timedelta(hours=10)], True)

        slopes = await stack.insights.get_slopes()

        assert len(slopes.hours) == 24
        assert slopes.global_lhs == pytest.approx(1.5)
        morning, evening = slopes.hours[7], slopes.hours[17]
        assert (morning.cycles, morning.learnable_cycles, morning.rejected) == (2, 2, False)
        assert morning.learned_lhs == pytest.approx(1.5)
        assert (evening.cycles, evening.learnable_cycles, evening.rejected) == (1, 0, True)
        assert evening.learned_lhs is None
        assert slopes.default_lhs == pytest.approx(2.0)

    async def test_preheat_records(self) -> None:
        record = PreheatRecord(
            timeslot_id="slot",
            scheduler_entity="switch.schedule_bedroom",
            slot_time=DAY + timedelta(hours=2),
            previous=ClimateSnapshot(hvac_mode="heat", preset="eco", temperature=17.0),
            applied=SlotAction(preset="comfort"),
            recorded_at=DAY,
        )

        assert await build_learning_stack(record=record).insights.get_preheat_records() == (record,)
        assert await build_learning_stack().insights.get_preheat_records() == ()

    async def test_exclusion_of_a_pruned_cycle_is_harmless(self) -> None:
        stack = build_learning_stack([_cycle(1)])
        await stack.exclusion_storage.add_exclusions(DEVICE_ID, [CycleExclusion(DAY)])

        insight = await stack.insights.get_cycles()

        assert [i.verdict for i in insight.cycles] == [CycleLearningVerdict.USED]
