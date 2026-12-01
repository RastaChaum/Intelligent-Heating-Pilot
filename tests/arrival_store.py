"""In-memory store of the arrivals of driven preheats, shared by the tests of #301."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from custom_components.intelligent_heating_pilot.domain.interfaces import IPreheatArrivalStore
from custom_components.intelligent_heating_pilot.domain.value_objects import (
    ArrivalObservation,
    PreheatOutcome,
)


class InMemoryArrivalStore(IPreheatArrivalStore):
    """Keeps the observation in progress and the measured preheats like the real store."""

    def __init__(self, outcomes: Iterable[PreheatOutcome] = ()) -> None:
        self.observation: ArrivalObservation | None = None
        self.outcomes: list[PreheatOutcome] = list(outcomes)
        self.saves = 0

    async def load_observation(self) -> ArrivalObservation | None:
        return self.observation

    async def save_observation(self, observation: ArrivalObservation) -> None:
        self.observation = observation
        self.saves += 1

    async def clear_observation(self) -> None:
        self.observation = None

    async def load_outcomes(self) -> tuple[PreheatOutcome, ...]:
        return tuple(sorted(self.outcomes, key=lambda o: o.slot_time))

    async def add_outcome(self, outcome: PreheatOutcome, keep_after: datetime) -> None:
        self.outcomes = [o for o in self.outcomes if o.slot_time >= keep_after] + [outcome]

    async def clear_outcomes(self) -> None:
        self.outcomes = []
