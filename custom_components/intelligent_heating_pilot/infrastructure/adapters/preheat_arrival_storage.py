"""Home Assistant storage adapter for the arrivals of driven preheats (#301).

Implements IPreheatArrivalStore on the same Store pattern as the preheat record: one file per
device holds the observation in progress and the measured preheats.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.core import HomeAssistant

from ...domain.interfaces.preheat_arrival_store_interface import IPreheatArrivalStore
from ...domain.value_objects.cycle_detection_mode import (
    DEFAULT_LEARNING_DETECTION_MODE,
    CycleDetectionMode,
)
from ...domain.value_objects.preheat_arrival import (
    ArrivalExclusionReason,
    ArrivalObservation,
    PreheatOutcome,
    TemperatureReading,
)
from .base_ha_storage import BaseHAStorageAdapter

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "intelligent_heating_pilot_preheat_arrivals"
OBSERVATION_FIELD = "observation"
OUTCOMES_FIELD = "outcomes"
_UNREADABLE = (KeyError, TypeError, ValueError)


class HAPreheatArrivalStorage(BaseHAStorageAdapter[dict[str, Any]], IPreheatArrivalStore):
    """Persists the arrival measurements of one IHP instance."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        """Initialize the storage.

        Args:
            hass: Home Assistant instance.
            entry_id: Config entry id that scopes the stored file.
        """
        super().__init__(hass=hass, entry_id=entry_id, storage_key=STORAGE_KEY)

    def _get_default_data(self) -> dict[str, Any]:
        """Return the empty storage: nothing observed, nothing measured."""
        return {OBSERVATION_FIELD: None, OUTCOMES_FIELD: []}

    async def load_observation(self) -> ArrivalObservation | None:
        """Return the observation in progress, or None when there is none or it is unreadable."""
        await self._ensure_loaded()
        raw = self._data.get(OBSERVATION_FIELD)
        if raw is None:
            return None
        try:
            return self._observation_from(raw)
        except _UNREADABLE:
            _LOGGER.warning("Ignoring an unreadable arrival observation: %s", raw, exc_info=True)
            return None

    async def save_observation(self, observation: ArrivalObservation) -> None:
        """Store the observation in progress."""
        await self._ensure_loaded()
        self._data[OBSERVATION_FIELD] = self._observation_to(observation)
        await self._save_data()

    async def clear_observation(self) -> None:
        """Remove the observation in progress."""
        await self._ensure_loaded()
        if self._data.get(OBSERVATION_FIELD) is None:
            return
        self._data[OBSERVATION_FIELD] = None
        await self._save_data()

    async def load_outcomes(self) -> tuple[PreheatOutcome, ...]:
        """Return the measured preheats, oldest slot first; unreadable ones are skipped."""
        await self._ensure_loaded()
        outcomes = []
        for raw in self._data.get(OUTCOMES_FIELD) or []:
            try:
                outcomes.append(self._outcome_from(raw))
            except _UNREADABLE:
                _LOGGER.warning("Ignoring an unreadable measured preheat: %s", raw)
        return tuple(sorted(outcomes, key=lambda o: o.slot_time))

    async def add_outcome(self, outcome: PreheatOutcome, keep_after: datetime) -> None:
        """Store a measured preheat and forget those older than the retention."""
        kept = [o for o in await self.load_outcomes() if o.slot_time >= keep_after]
        kept.append(outcome)
        self._data[OUTCOMES_FIELD] = [self._outcome_to(o) for o in kept]
        await self._save_data()

    async def clear_outcomes(self) -> None:
        """Forget every measured preheat."""
        await self._ensure_loaded()
        self._data[OUTCOMES_FIELD] = []
        await self._save_data()

    # ------------------------------------------------------------------ translation

    def _observation_to(self, observation: ArrivalObservation) -> dict[str, Any]:
        return {
            "timeslot_id": observation.timeslot_id,
            "scheduler_entity": observation.scheduler_entity,
            "slot_time": self._serialize_datetime(observation.slot_time),
            "target_temp": observation.target_temp,
            "slope": observation.slope,
            "started_at": self._serialize_datetime(observation.started_at),
            "readings": [
                [self._serialize_datetime(r.time), r.temperature] for r in observation.readings
            ],
            "exclusion": observation.exclusion.value if observation.exclusion else None,
            "learning_mode": observation.learning_mode.value,
        }

    def _observation_from(self, raw: dict[str, Any]) -> ArrivalObservation:
        return ArrivalObservation(
            timeslot_id=raw["timeslot_id"],
            scheduler_entity=raw["scheduler_entity"],
            slot_time=self._parse_datetime(raw["slot_time"]),
            target_temp=float(raw["target_temp"]),
            slope=_optional_float(raw.get("slope")),
            started_at=self._parse_datetime(raw["started_at"]),
            readings=tuple(
                TemperatureReading(self._parse_datetime(time), float(temperature))
                for time, temperature in raw.get("readings") or []
            ),
            exclusion=_exclusion(raw.get("exclusion")),
            learning_mode=_learning_mode(raw.get("learning_mode")),
        )

    def _outcome_to(self, outcome: PreheatOutcome) -> dict[str, Any]:
        return {
            "timeslot_id": outcome.timeslot_id,
            "scheduler_entity": outcome.scheduler_entity,
            "slot_time": self._serialize_datetime(outcome.slot_time),
            "target_temp": outcome.target_temp,
            "started_at": self._serialize_datetime(outcome.started_at),
            "error_minutes": round(outcome.error_minutes, 2),
            "reached": outcome.reached,
            "gap_at_slot_c": outcome.gap_at_slot_c,
            "slope": outcome.slope,
            "tolerance_minutes": outcome.tolerance_minutes,
            "exclusion": outcome.exclusion.value if outcome.exclusion else None,
            "learning_mode": outcome.learning_mode.value,
        }

    def _outcome_from(self, raw: dict[str, Any]) -> PreheatOutcome:
        return PreheatOutcome(
            timeslot_id=raw["timeslot_id"],
            scheduler_entity=raw["scheduler_entity"],
            slot_time=self._parse_datetime(raw["slot_time"]),
            target_temp=float(raw["target_temp"]),
            started_at=self._parse_datetime(raw["started_at"]),
            error_minutes=float(raw["error_minutes"]),
            reached=bool(raw["reached"]),
            gap_at_slot_c=_optional_float(raw.get("gap_at_slot_c")),
            slope=_optional_float(raw.get("slope")),
            tolerance_minutes=float(raw["tolerance_minutes"]),
            exclusion=_exclusion(raw.get("exclusion")),
            learning_mode=_learning_mode(raw.get("learning_mode")),
        )


def _optional_float(value: Any) -> float | None:
    return float(value) if value is not None else None


def _exclusion(value: Any) -> ArrivalExclusionReason | None:
    return ArrivalExclusionReason(value) if value is not None else None


def _learning_mode(value: Any) -> CycleDetectionMode:
    """The mode a preheat was driven under; before modes could be chosen, the thresholds."""
    try:
        return CycleDetectionMode(value)
    except ValueError:
        return DEFAULT_LEARNING_DETECTION_MODE
