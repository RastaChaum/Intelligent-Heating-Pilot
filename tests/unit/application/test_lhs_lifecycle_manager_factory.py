"""Unit tests for LhsLifecycleManagerFactory.

Each load of a device builds its own manager on the LHS storage of that load (#320).
"""

from __future__ import annotations

from unittest.mock import Mock

from custom_components.intelligent_heating_pilot.application.lhs_lifecycle_manager_factory import (
    LhsLifecycleManagerFactory,
)


def _create(model_storage: Mock, **overrides):
    dependencies = {
        "global_lhs_calculator": Mock(),
        "contextual_lhs_calculator": Mock(),
        "timer_scheduler": Mock(),
    }
    dependencies.update(overrides)
    return LhsLifecycleManagerFactory.create(model_storage=model_storage, **dependencies)


def test_all_dependencies_are_injected() -> None:
    storage, global_calc, contextual_calc, timer = Mock(), Mock(), Mock(), Mock()

    manager = _create(
        storage,
        global_lhs_calculator=global_calc,
        contextual_lhs_calculator=contextual_calc,
        timer_scheduler=timer,
    )

    assert manager._model_storage is storage
    assert manager._global_lhs_calculator is global_calc
    assert manager._contextual_lhs_calculator is contextual_calc
    assert manager._timer_scheduler is timer


def test_the_timer_scheduler_is_optional() -> None:
    manager = LhsLifecycleManagerFactory.create(
        model_storage=Mock(),
        global_lhs_calculator=Mock(),
        contextual_lhs_calculator=Mock(),
    )

    assert manager._timer_scheduler is None


def test_each_load_gets_a_manager_on_its_own_storage() -> None:
    """A reloaded device reads the storage of its own load, not the unloaded one's."""
    first = _create(Mock())
    reloaded_storage = Mock()

    reloaded = _create(reloaded_storage)

    assert reloaded is not first
    assert reloaded._model_storage is reloaded_storage
