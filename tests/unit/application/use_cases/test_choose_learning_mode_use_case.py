"""Unit tests for the choice of the mode a device learns from (#351)."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from custom_components.intelligent_heating_pilot.application.use_cases import (
    ChooseLearningModeUseCase,
)
from custom_components.intelligent_heating_pilot.domain.interfaces.learning_mode_store_interface import (
    ILearningModeStore,
)
from custom_components.intelligent_heating_pilot.domain.services.switchable_cycle_detector import (
    SwitchableCycleDetector,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
    CycleDetectionMode,
)

THRESHOLDS = CycleDetectionMode.THRESHOLDS
RISE_FIT = CycleDetectionMode.RISE_FIT


class _Store(ILearningModeStore):
    def __init__(self, mode: CycleDetectionMode | None = None) -> None:
        self.mode = mode

    async def load(self) -> CycleDetectionMode | None:
        return self.mode

    async def save(self, mode: CycleDetectionMode) -> None:
        self.mode = mode


def _use_case(
    stored: CycleDetectionMode | None = None,
    modes: tuple[CycleDetectionMode, ...] = (THRESHOLDS, RISE_FIT),
) -> tuple[ChooseLearningModeUseCase, _Store, AsyncMock]:
    store, relearn = _Store(stored), AsyncMock()
    detector = SwitchableCycleDetector({mode: AsyncMock() for mode in modes}, THRESHOLDS)
    return ChooseLearningModeUseCase("climate.room", detector, store, relearn), store, relearn


async def test_choosing_another_mode_saves_it_and_learns_again() -> None:
    use_case, store, relearn = _use_case()

    changed = await use_case.choose(RISE_FIT)

    assert changed is True
    assert use_case.mode is RISE_FIT
    assert store.mode is RISE_FIT
    relearn.assert_awaited_once()


async def test_choosing_the_current_mode_changes_nothing() -> None:
    use_case, store, relearn = _use_case()

    assert await use_case.choose(THRESHOLDS) is False
    assert store.mode is None
    relearn.assert_not_awaited()


async def test_a_mode_the_device_cannot_detect_is_refused() -> None:
    use_case, store, relearn = _use_case(modes=(THRESHOLDS,))

    with pytest.raises(ValueError, match="rise_fit"):
        await use_case.choose(RISE_FIT)
    assert store.mode is None
    relearn.assert_not_awaited()


async def test_the_chosen_mode_is_restored_after_a_restart_without_relearning() -> None:
    use_case, _, relearn = _use_case(stored=RISE_FIT)

    assert await use_case.restore() is RISE_FIT
    assert use_case.mode is RISE_FIT
    relearn.assert_not_awaited()


async def test_without_a_choice_the_default_mode_stays() -> None:
    use_case, _, _ = _use_case(stored=None)

    assert await use_case.restore() is THRESHOLDS


async def test_a_stored_mode_the_device_cannot_detect_is_ignored() -> None:
    use_case, _, _ = _use_case(stored=RISE_FIT, modes=(THRESHOLDS,))

    assert await use_case.restore() is THRESHOLDS
