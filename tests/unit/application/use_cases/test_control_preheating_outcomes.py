"""Unit tests for how ControlPreheatingUseCase turns an actuator result into a preheat state."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock

import pytest

from custom_components.intelligent_heating_pilot.application.use_cases import (
    ControlPreheatingUseCase,
)
from custom_components.intelligent_heating_pilot.domain.constants import (
    RESUMED_PREHEAT_GUARD_SECONDS,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import (
    ActuationResult,
    CancelReason,
    PreheatRecovery,
    RecoveryOutcome,
    ScheduledTimeslot,
    SlotAction,
)

MODULE = (
    "custom_components.intelligent_heating_pilot.application.use_cases.control_preheating_use_case"
)
SLOT = datetime(2025, 2, 10, 7, 0, tzinfo=UTC)
ENTITY = "schedule.heating"


def _use_case(result: ActuationResult) -> tuple[ControlPreheatingUseCase, Mock]:
    actuator = Mock()
    actuator.start = AsyncMock(return_value=result)
    actuator.cancel = AsyncMock()
    actuator.recover = AsyncMock(return_value=PreheatRecovery(RecoveryOutcome.NOTHING))
    return ControlPreheatingUseCase(actuator), actuator


async def _start(use_case: ControlPreheatingUseCase, action: SlotAction | None = None) -> bool:
    return await use_case.start_preheating(SLOT, 21.0, ENTITY, action=action)


class TestResults:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("result", [ActuationResult.APPLIED, ActuationResult.UNSUPPORTED])
    async def test_an_applied_or_compute_only_start_is_active(self, result) -> None:
        use_case, _ = _use_case(result)

        assert await _start(use_case) is True
        assert use_case.is_preheating_active() is True

    @pytest.mark.asyncio
    @pytest.mark.parametrize("result", [ActuationResult.NOT_APPLIED, ActuationResult.SKIPPED])
    async def test_a_command_without_effect_is_not_blocked_and_not_active(self, result) -> None:
        """Nothing to fall back on, and nothing started: the next recalculation tries again."""
        use_case, _ = _use_case(result)

        assert await _start(use_case) is True
        assert use_case.is_preheating_active() is False

    @pytest.mark.asyncio
    async def test_the_action_reaches_the_actuator_with_the_slot(self) -> None:
        use_case, actuator = _use_case(ActuationResult.APPLIED)

        await _start(use_case, SlotAction(preset="comfort"))

        slot: ScheduledTimeslot = actuator.start.call_args.args[0]
        assert slot.action == SlotAction(preset="comfort")
        assert slot.scheduler_entity == ENTITY
        assert slot.target_time == SLOT


class TestNoEffectReport:
    @pytest.mark.asyncio
    async def test_a_command_without_effect_is_reported_once_per_slot_at_info(self, caplog) -> None:
        use_case, _ = _use_case(ActuationResult.NOT_APPLIED)

        with caplog.at_level(logging.DEBUG, logger=MODULE):
            await _start(use_case)
            await _start(use_case)
            await _start(use_case)

        infos = [
            r
            for r in caplog.records
            if r.levelno == logging.INFO and "did not take" in r.getMessage()
        ]
        assert len(infos) == 1

    @pytest.mark.asyncio
    async def test_the_report_is_made_again_for_another_slot(self, caplog) -> None:
        use_case, _ = _use_case(ActuationResult.NOT_APPLIED)

        with caplog.at_level(logging.INFO, logger=MODULE):
            await use_case.start_preheating(SLOT, 21.0, ENTITY)
            await use_case.start_preheating(SLOT.replace(hour=9), 21.0, ENTITY)

        infos = [r for r in caplog.records if "did not take" in r.getMessage()]
        assert len(infos) == 2

    @pytest.mark.asyncio
    async def test_a_guard_that_stops_the_command_stays_at_debug(self, caplog) -> None:
        use_case, _ = _use_case(ActuationResult.SKIPPED)

        with caplog.at_level(logging.DEBUG, logger=MODULE):
            await _start(use_case)

        assert [r for r in caplog.records if r.levelno >= logging.INFO] == [
            r
            for r in caplog.records
            if r.levelno >= logging.INFO and "Starting preheating" in r.getMessage()
        ]


class TestCompletion:
    @pytest.mark.asyncio
    async def test_completing_tells_the_actuator_the_slot_was_reached(self) -> None:
        use_case, actuator = _use_case(ActuationResult.APPLIED)
        await _start(use_case)

        await use_case.mark_preheating_complete()

        actuator.cancel.assert_awaited_once()
        assert actuator.cancel.await_args.args[1] is CancelReason.SLOT_REACHED
        assert use_case.is_preheating_active() is False

    @pytest.mark.asyncio
    async def test_completing_without_an_active_preheat_tells_nobody(self) -> None:
        use_case, actuator = _use_case(ActuationResult.APPLIED)

        await use_case.mark_preheating_complete()

        actuator.cancel.assert_not_awaited()


async def _no_answer(_entity_id: str):
    return None


class TestRecover:
    SLOT_OBJECT = ScheduledTimeslot(
        target_time=SLOT, target_temp=21.0, timeslot_id="slot", scheduler_entity=ENTITY
    )

    @pytest.mark.asyncio
    async def test_a_preheat_in_progress_is_marked_active_again(self) -> None:
        use_case, actuator = _use_case(ActuationResult.APPLIED)
        actuator.recover = AsyncMock(
            return_value=PreheatRecovery(RecoveryOutcome.RESUMED, self.SLOT_OBJECT)
        )

        outcome = await use_case.recover_preheating(_no_answer)

        assert outcome is RecoveryOutcome.RESUMED
        assert use_case.is_preheating_active() is True
        assert use_case.get_preheating_target_time() == SLOT
        assert use_case.get_active_scheduler_entity() == ENTITY

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "outcome",
        [RecoveryOutcome.NOTHING, RecoveryOutcome.RELEASED, RecoveryOutcome.DEFERRED],
    )
    async def test_any_other_outcome_leaves_the_preheat_inactive_and_is_reported(
        self, outcome
    ) -> None:
        use_case, actuator = _use_case(ActuationResult.APPLIED)
        actuator.recover = AsyncMock(return_value=PreheatRecovery(outcome))

        assert await use_case.recover_preheating(_no_answer) is outcome
        assert use_case.is_preheating_active() is False

    @pytest.mark.asyncio
    async def test_the_scheduler_lookup_is_handed_to_the_actuator(self) -> None:
        use_case, actuator = _use_case(ActuationResult.APPLIED)

        await use_case.recover_preheating(_no_answer)

        actuator.recover.assert_awaited_once_with(_no_answer)

    @pytest.mark.asyncio
    async def test_a_recovered_preheat_can_later_be_cancelled(self) -> None:
        use_case, actuator = _use_case(ActuationResult.APPLIED)
        actuator.recover = AsyncMock(
            return_value=PreheatRecovery(RecoveryOutcome.RESUMED, self.SLOT_OBJECT)
        )
        await use_case.recover_preheating(_no_answer)

        await use_case.cancel_preheating()

        actuator.cancel.assert_awaited_once()
        assert actuator.cancel.await_args.args[0] == self.SLOT_OBJECT


class TestKeepResumedPreheat:
    """A preheat resumed after a restart is put back for a while if a scheduler undid it (#155)."""

    SLOT_OBJECT = ScheduledTimeslot(
        target_time=SLOT,
        target_temp=21.0,
        timeslot_id="slot",
        scheduler_entity=ENTITY,
        action=SlotAction(preset="comfort"),
    )

    @staticmethod
    async def _resumed(clock: list[float], recovered=None) -> tuple[ControlPreheatingUseCase, Mock]:
        actuator = Mock()
        actuator.recover = AsyncMock(
            return_value=PreheatRecovery(
                RecoveryOutcome.RESUMED, recovered or TestKeepResumedPreheat.SLOT_OBJECT
            )
        )
        actuator.reapply_resumed = AsyncMock(return_value=ActuationResult.APPLIED)
        actuator.start = AsyncMock(return_value=ActuationResult.APPLIED)
        actuator.cancel = AsyncMock()
        use_case = ControlPreheatingUseCase(actuator, clock=lambda: clock[0])
        await use_case.recover_preheating(_no_answer)
        return use_case, actuator

    @pytest.mark.asyncio
    async def test_the_resumed_slot_is_put_back_during_the_guard(self) -> None:
        clock = [1000.0]
        use_case, actuator = await self._resumed(clock)
        clock[0] += RESUMED_PREHEAT_GUARD_SECONDS - 1

        await use_case.keep_resumed_preheat()

        actuator.reapply_resumed.assert_awaited_once_with(self.SLOT_OBJECT)

    @pytest.mark.asyncio
    async def test_nothing_is_put_back_once_the_guard_is_over(self) -> None:
        clock = [1000.0]
        use_case, actuator = await self._resumed(clock)
        clock[0] += RESUMED_PREHEAT_GUARD_SECONDS

        await use_case.keep_resumed_preheat()
        clock[0] = 1000.0  # a clock going back cannot revive a guard that ended
        await use_case.keep_resumed_preheat()

        actuator.reapply_resumed.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_nothing_is_put_back_after_a_user_changed_the_thermostat(self) -> None:
        use_case, actuator = await self._resumed([1000.0])

        use_case.release_resumed_preheat()
        await use_case.keep_resumed_preheat()

        actuator.reapply_resumed.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_nothing_is_put_back_once_the_preheat_was_cancelled(self) -> None:
        use_case, actuator = await self._resumed([1000.0])
        await use_case.cancel_preheating()

        await use_case.keep_resumed_preheat()

        actuator.reapply_resumed.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_nothing_is_put_back_for_a_preheat_that_did_not_resume(self) -> None:
        use_case, actuator = _use_case(ActuationResult.APPLIED)
        actuator.reapply_resumed = AsyncMock()
        await _start(use_case, SlotAction(preset="comfort"))

        await use_case.keep_resumed_preheat()

        actuator.reapply_resumed.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_a_preheat_put_back_is_reported_once_at_info(self, caplog) -> None:
        use_case, _ = await self._resumed([1000.0])

        with caplog.at_level(logging.INFO, logger=MODULE):
            await use_case.keep_resumed_preheat()

        assert any("applied again" in record.getMessage() for record in caplog.records)


class TestDrivenTimeslot:
    """Only a preheat whose action the climate took is measured (#301)."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("result", "driven"),
        [(ActuationResult.APPLIED, True), (ActuationResult.UNSUPPORTED, False)],
    )
    async def test_a_started_preheat_is_driven_only_when_applied(self, result, driven) -> None:
        use_case, _ = _use_case(result)

        await _start(use_case)

        assert (use_case.get_driven_timeslot() is not None) is driven

    @pytest.mark.asyncio
    async def test_a_confirmed_delegated_action_is_driven(self) -> None:
        use_case, _ = _use_case(ActuationResult.ATTEMPTED)

        await _start(use_case)

        assert use_case.get_driven_timeslot() is not None

    @pytest.mark.asyncio
    async def test_a_completed_preheat_is_no_longer_driven(self) -> None:
        use_case, _ = _use_case(ActuationResult.APPLIED)
        await _start(use_case)

        await use_case.mark_preheating_complete()

        assert use_case.get_driven_timeslot() is None

    @pytest.mark.asyncio
    async def test_a_resumed_preheat_is_driven(self) -> None:
        use_case, actuator = _use_case(ActuationResult.APPLIED)
        slot = ScheduledTimeslot(
            target_time=SLOT, target_temp=21.0, timeslot_id="id", scheduler_entity=ENTITY
        )
        actuator.recover = AsyncMock(return_value=PreheatRecovery(RecoveryOutcome.RESUMED, slot))

        await use_case.recover_preheating(AsyncMock())

        assert use_case.get_driven_timeslot() == slot
