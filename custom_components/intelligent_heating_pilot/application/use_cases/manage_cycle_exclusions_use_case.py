"""Exclude heating cycles from learning, or learn from them again (#329)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime
from typing import TYPE_CHECKING

from ...domain.services.cycle_exclusion_policy import exclusion_key
from ...domain.services.cycle_record_format import is_outdated_cycle_record
from ...domain.services.learning_cycle_filter import (
    CycleLearningVerdict,
    automatic_verdict,
    can_be_included,
)
from ...domain.value_objects.cycle_exclusion import CycleExclusion, CycleExclusionReason

if TYPE_CHECKING:
    from ...domain.interfaces import ICycleExclusionStorage
    from ..heating_cycle_lifecycle_manager import HeatingCycleLifecycleManager

_LOGGER = logging.getLogger(__name__)


class ManageCycleExclusionsUseCase:
    """Change which stored cycles are learned from, then relearn.

    The learned slopes and dead time are recomputed from the stored cycles right after a
    change, and the sensors refreshed, so the user sees the effect at once.
    """

    def __init__(
        self,
        device_id: str,
        exclusion_storage: ICycleExclusionStorage,
        heating_cycle_manager: HeatingCycleLifecycleManager,
        on_learning_changed: Callable[[], Awaitable[None]],
    ) -> None:
        """Initialize the use case.

        Args:
            device_id: Identifier the cycles and exclusions are stored under.
            exclusion_storage: Keeps the exclusions.
            heating_cycle_manager: Gives the stored cycles and relearns from them.
            on_learning_changed: Refreshes what reads the learned values (sensors).
        """
        self._device_id = device_id
        self._exclusion_storage = exclusion_storage
        self._heating_cycle_manager = heating_cycle_manager
        self._on_learning_changed = on_learning_changed

    async def set_excluded(self, start_times: Iterable[datetime], excluded: bool) -> int:
        """Exclude the cycles starting at the given times, or learn from them again.

        Only stored cycles can be excluded: a start time matching none is ignored.

        Args:
            start_times: Start times of the cycles, timezone-aware.
            excluded: True to exclude them, False to learn from them again.

        Returns:
            How many cycles changed.
        """
        keys = {exclusion_key(start_time) for start_time in start_times}
        if excluded:
            stored = {
                exclusion_key(cycle.start_time)
                for cycle in await self._heating_cycle_manager.get_stored_cycles()
            }
            changed = await self._exclusion_storage.add_exclusions(
                self._device_id, (CycleExclusion(key) for key in sorted(keys & stored))
            )
        else:
            changed = await self._exclusion_storage.remove_exclusions(self._device_id, keys)
        _LOGGER.info(
            "%s %d cycle(s) for device %s",
            "Excluded" if excluded else "Re-included",
            changed,
            self._device_id,
        )
        await self._relearn_if(changed)
        return changed

    async def include(self, start_times: Iterable[datetime]) -> int:
        """Learn from cycles that are left out, by the user or by IHP (#310).

        The user's exclusion is removed; a cycle IHP would still leave out by itself is kept.
        Start times of unknown cycles, of cycles already learned from and of cycles without a
        positive slope are ignored.

        Args:
            start_times: Start times of the cycles, timezone-aware.

        Returns:
            How many cycles are learned from in addition.
        """
        keys = {exclusion_key(start_time) for start_time in start_times}
        cycles = {
            exclusion_key(cycle.start_time): cycle
            for cycle in await self._heating_cycle_manager.get_stored_cycles()
            if exclusion_key(cycle.start_time) in keys and can_be_included(cycle)
        }
        kept = [
            CycleExclusion(key, CycleExclusionReason.KEPT)
            for key, cycle in cycles.items()
            if automatic_verdict(cycle) is not CycleLearningVerdict.USED
        ]
        changed = await self._exclusion_storage.add_exclusions(self._device_id, kept)
        changed += await self._exclusion_storage.remove_exclusions(
            self._device_id, cycles.keys() - {decision.start_time for decision in kept}
        )
        _LOGGER.info("Learning from %d more cycle(s) for device %s", changed, self._device_id)
        await self._relearn_if(changed)
        return changed

    async def exclude_outdated(self) -> int:
        """Exclude every cycle stored in an older format that is not excluded yet.

        A cycle the user already excluded keeps its exclusion, and its reason.

        Returns:
            How many cycles were excluded.
        """
        cycles = await self._heating_cycle_manager.get_stored_cycles()
        exclusions = [
            CycleExclusion(exclusion_key(cycle.start_time), CycleExclusionReason.OUTDATED_FORMAT)
            for cycle in cycles
            if is_outdated_cycle_record(cycle) and not cycle.excluded
        ]
        changed = await self._exclusion_storage.add_exclusions(self._device_id, exclusions)
        _LOGGER.info(
            "Excluded %d cycle(s) stored in an older format for device %s",
            changed,
            self._device_id,
        )
        await self._relearn_if(changed)
        return changed

    async def _relearn_if(self, changed: int) -> None:
        if not changed:
            return
        await self._heating_cycle_manager.relearn_from_stored_cycles()
        await self._on_learning_changed()
