"""Unit tests for the card's read model and the exclusion of cycles (#329).

Edge cases only; the user-visible behavior is in tests/features/cycle_exclusion.feature.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any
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
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    RiseVerdict,
    WarmingPeak,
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


class TestDeadTimeAndPruning:
    """Settled on #329: configured dead time without learnable cycle; exclusions pruned."""

    @staticmethod
    def _with_dead_time(cycle: HeatingCycle, minutes: float | None) -> HeatingCycle:
        return HeatingCycle(**{**cycle.__dict__, "dead_time_cycle_minutes": minutes})

    async def test_excluding_every_cycle_forgets_the_learned_dead_time(self) -> None:
        stack = build_learning_stack([self._with_dead_time(_cycle(0), 25.0)])
        announced: list[float | None] = []
        stack.heating_cycle_manager._dead_time_updated_callback = announced.append
        await stack.relearn()

        await stack.exclusions.set_excluded([DAY], True)

        assert stack.lhs_storage.dead_time is None
        assert announced == [25.0, None]

    async def test_learnable_cycles_without_dead_time_keep_the_learned_one(self) -> None:
        stack = build_learning_stack([self._with_dead_time(_cycle(0), None)])
        stack.lhs_storage.dead_time = 25.0

        await stack.relearn()

        assert stack.lhs_storage.dead_time == pytest.approx(25.0)

    async def test_no_learned_dead_time_stays_unannounced(self) -> None:
        stack = build_learning_stack([_cycle(0, rise=-1.0)])
        announced: list[float | None] = []
        stack.heating_cycle_manager._dead_time_updated_callback = announced.append

        await stack.relearn()

        assert announced == []

    async def test_refresh_prunes_exclusions_outside_the_retention_window(self) -> None:
        stack = build_learning_stack([_cycle(0)])
        now = datetime.now(UTC)
        old, recent = now - timedelta(days=31), now - timedelta(days=29)
        await stack.exclusion_storage.add_exclusions(
            DEVICE_ID, [CycleExclusion(old), CycleExclusion(recent)]
        )

        await stack.heating_cycle_manager._prune_and_relearn(stack.cycle_storage)  # type: ignore[arg-type]

        remaining = await stack.exclusion_storage.get_exclusions(DEVICE_ID)
        assert [e.start_time for e in remaining] == [recent]

    async def test_pruning_errors_do_not_stop_the_refresh(self) -> None:
        stack = build_learning_stack([self._with_dead_time(_cycle(0), 25.0)])
        stack.exclusion_storage.prune_exclusions = AsyncMock(side_effect=OSError("disk"))

        await stack.heating_cycle_manager._prune_and_relearn(stack.cycle_storage)  # type: ignore[arg-type]

        assert stack.lhs_storage.dead_time == pytest.approx(25.0)


class TestAbnormalWarming:
    """A shower during a preheat is found among every stored cycle (#310)."""

    @staticmethod
    def _bathroom() -> list[HeatingCycle]:
        cycles = [(_cycle(day), 0.3) for day in range(8)] + [(_cycle(8, rise=4.0), 1.5)]
        return [
            replace(
                cycle,
                identification_verdict=RiseVerdict.LEARNABLE,
                warming_peak=WarmingPeak(gain, 0.1),
            )
            for cycle, gain in cycles
        ]

    async def test_it_is_not_learned_from_and_the_card_says_why(self) -> None:
        stack = build_learning_stack(self._bathroom())
        await stack.relearn()

        insight = await stack.insights.get_cycles()

        assert insight.cycles[-1].verdict is CycleLearningVerdict.ABNORMAL_WARMING
        assert insight.count(CycleLearningVerdict.USED) == 8
        assert insight.warming_limit_per_hour == pytest.approx(2.0)
        assert await stack.lhs_manager.get_global_lhs() == pytest.approx(1.0)

    async def test_a_window_is_judged_against_the_whole_history(self) -> None:
        stack = build_learning_stack(self._bathroom())
        last = DAY + timedelta(days=8)

        [cycle] = await stack.heating_cycle_manager.get_cycles_for_window(DEVICE_ID, last, last)

        assert cycle.abnormal_warming

    async def test_the_user_can_still_exclude_a_cycle_by_hand(self) -> None:
        stack = build_learning_stack(self._bathroom())

        await stack.exclusions.set_excluded([DAY], True)

        verdicts = [c.verdict for c in (await stack.insights.get_cycles()).cycles]
        assert verdicts[0] is CycleLearningVerdict.EXCLUDED

    async def test_the_user_can_include_it(self) -> None:
        stack = build_learning_stack(self._bathroom())
        shower = DAY + timedelta(days=8)

        assert await stack.exclusions.include([shower]) == 1
        assert await stack.exclusions.include([shower]) == 0

        insight = await stack.insights.get_cycles()
        assert insight.cycles[-1].verdict is CycleLearningVerdict.USED
        assert insight.cycles[-1].cycle.kept
        assert insight.cycles[-1].exclusion_reason is None
        assert await stack.lhs_manager.get_global_lhs() == pytest.approx(10 / 9)
        stack.on_learning_changed.assert_awaited_once()

    async def test_excluding_a_kept_cycle_reverses_the_decision(self) -> None:
        stack = build_learning_stack(self._bathroom())
        shower = DAY + timedelta(days=8)
        await stack.exclusions.include([shower])

        await stack.exclusions.set_excluded([shower], True)
        excluded = (await stack.insights.get_cycles()).cycles[-1].verdict
        await stack.exclusions.set_excluded([shower], False)
        restored = (await stack.insights.get_cycles()).cycles[-1].verdict

        assert excluded is CycleLearningVerdict.EXCLUDED
        assert restored is CycleLearningVerdict.ABNORMAL_WARMING

    @pytest.mark.parametrize(
        "changes",
        [
            {"identification_verdict": RiseVerdict.NOT_IDENTIFIABLE},
            {"identification_verdict": RiseVerdict.DISTURBED, "disturbed": True},
            {"identification_verdict": None, "disturbed": True},
        ],
    )
    async def test_any_cycle_ihp_leaves_out_can_be_included(self, changes: dict[str, Any]) -> None:
        *usual, shower = self._bathroom()
        stack = build_learning_stack([*usual, replace(shower, **changes)])

        assert await stack.exclusions.include([shower.start_time]) == 1

        last = (await stack.insights.get_cycles()).cycles[-1]
        assert last.verdict is CycleLearningVerdict.USED
        assert last.cycle.kept

    async def test_including_a_usual_cycle_only_removes_its_exclusion(self) -> None:
        stack = build_learning_stack(self._bathroom())
        await stack.exclusions.set_excluded([DAY], True)

        assert await stack.exclusions.include([DAY]) == 1

        assert await stack.exclusion_storage.get_exclusions(DEVICE_ID) == ()

    async def test_including_a_cycle_both_excluded_and_abnormal_keeps_it(self) -> None:
        stack = build_learning_stack(self._bathroom())
        shower = DAY + timedelta(days=8)
        await stack.exclusions.set_excluded([shower], True)

        assert await stack.exclusions.include([shower]) == 1

        last = (await stack.insights.get_cycles()).cycles[-1]
        assert last.verdict is CycleLearningVerdict.USED

    async def test_a_cycle_without_a_slope_or_already_used_is_not_included(self) -> None:
        *usual, shower = self._bathroom()
        flat = replace(shower, end_temp=shower.start_temp, disturbed=True)
        stack = build_learning_stack([*usual, flat])

        assert await stack.exclusions.include([DAY, flat.start_time]) == 0
        assert await stack.exclusion_storage.get_exclusions(DEVICE_ID) == ()
