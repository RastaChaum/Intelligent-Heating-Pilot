"""Factory for LhsLifecycleManager - wires dependencies with DDD compliance."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .lhs_lifecycle_manager import LhsLifecycleManager

if TYPE_CHECKING:
    from ..domain.interfaces import ILhsStorage, ITimerScheduler
    from ..domain.services.contextual_lhs_calculator_service import ContextualLHSCalculatorService
    from ..domain.services.global_lhs_calculator_service import GlobalLHSCalculatorService

_LOGGER = logging.getLogger(__name__)


class LhsLifecycleManagerFactory:
    """Build an LhsLifecycleManager wired to the LHS storage of one device load.

    Every load gets a new manager. A registry of managers would only keep the managers and
    storages of unloaded devices alive, and hand back one bound to storage the reloaded
    device no longer reads (#320).
    """

    @classmethod
    def create(
        cls,
        model_storage: ILhsStorage,
        global_lhs_calculator: GlobalLHSCalculatorService,
        contextual_lhs_calculator: ContextualLHSCalculatorService,
        timer_scheduler: ITimerScheduler | None = None,
    ) -> LhsLifecycleManager:
        """Create the LhsLifecycleManager of one device load.

        Args:
            model_storage: Persistent storage adapter for cached LHS values.
            global_lhs_calculator: Service for computing global LHS.
            contextual_lhs_calculator: Service for computing contextual LHS by hour.
            timer_scheduler: Optional scheduler for periodic 24h refresh.

        Returns:
            A new LhsLifecycleManager reading and writing model_storage.
        """
        _LOGGER.debug("Creating LhsLifecycleManager")
        return LhsLifecycleManager(
            model_storage=model_storage,
            global_lhs_calculator=global_lhs_calculator,
            contextual_lhs_calculator=contextual_lhs_calculator,
            timer_scheduler=timer_scheduler,
        )
