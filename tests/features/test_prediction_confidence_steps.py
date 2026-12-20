"""pytest-bdd step definitions for the prediction confidence from driven preheats (#301).

Drives the real TrackPreheatArrivalUseCase, with the real measurement and confidence
services, over an in-memory store; each step is one anticipation cycle at a given time.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from custom_components.intelligent_heating_pilot.application.use_cases import (
    TrackPreheatArrivalUseCase,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import (
    ArrivalExclusionReason,
    PredictionConfidence,
    ScheduledTimeslot,
)
from tests.arrival_store import InMemoryArrivalStore
from tests.unit.domain.fixtures import make_preheat_outcome

scenarios("prediction_confidence.feature")

DAY = datetime(2026, 12, 1, tzinfo=UTC)
OTHER_SLOT_ID = "schedule.living_18:00"


def _at(clock: str) -> datetime:
    hours, minutes = (int(part) for part in clock.split(":"))
    return DAY + timedelta(hours=hours, minutes=minutes)


@dataclass
class ArrivalContext:
    """The tracker under test and the slot it measures."""

    store: InMemoryArrivalStore = field(default_factory=InMemoryArrivalStore)
    now: datetime = DAY
    slot: ScheduledTimeslot | None = None
    slope: float = 1.0
    driven: bool = True
    next_slot_id: str | None = None
    reader: Mock = field(default_factory=Mock)
    tracker: TrackPreheatArrivalUseCase | None = None

    def build(self) -> TrackPreheatArrivalUseCase:
        self.reader.is_heating_disturbed.return_value = False
        self.tracker = TrackPreheatArrivalUseCase(self.store, self.reader, lambda: self.now, 30)
        return self.tracker

    def cycle(self, at: datetime, temperature: float | None) -> None:
        """Run one anticipation cycle, the room sensor reading ``temperature``."""
        assert self.tracker is not None and self.slot is not None
        self.now = at
        self.reader.get_measured_temperature.return_value = temperature
        driven = self.slot if self.driven and at < self.slot.target_time else None
        next_id = self.next_slot_id if at < self.slot.target_time else OTHER_SLOT_ID
        asyncio.run(self.tracker.follow(driven, next_id, self.slope, True))

    def confidence(self) -> PredictionConfidence:
        assert self.tracker is not None
        return asyncio.run(self.tracker.get_confidence())


@pytest.fixture
def context() -> ArrivalContext:
    return ArrivalContext()


@given(
    parsers.parse(
        "IHP drives the preheat of a slot at {clock} with a target of {target:f} °C "
        "at a slope of {slope:f} °C/h"
    )
)
def given_driven_preheat(context: ArrivalContext, clock: str, target: float, slope: float):
    context.slot = ScheduledTimeslot(
        target_time=_at(clock),
        target_temp=target,
        timeslot_id="schedule.living_07:00",
        scheduler_entity="schedule.living",
    )
    context.next_slot_id = context.slot.timeslot_id
    context.slope = slope
    context.build()


@given(
    parsers.parse(
        "five measured preheats of the last days with errors of "
        "{a:d}, {b:d}, {c:d}, {d:d} and {e:d} minutes"
    )
)
def given_measured_preheats(context: ArrivalContext, a: int, b: int, c: int, d: int, e: int):
    context.store.outcomes = [
        make_preheat_outcome(float(error), now=context.now) for error in (a, b, c, d, e)
    ]


@when(parsers.parse("the room temperature is {temperature:f} °C at {clock}"))
def when_reading(context: ArrivalContext, temperature: float, clock: str):
    context.cycle(_at(clock), temperature)


@when("the slot time passes")
def when_slot_passes(context: ArrivalContext):
    assert context.slot is not None
    context.cycle(context.slot.target_time, None)


@when(parsers.parse("the slot time passes with the room at {temperature:f} °C"))
def when_slot_passes_at(context: ArrivalContext, temperature: float):
    assert context.slot is not None
    context.cycle(context.slot.target_time, temperature)


@when(parsers.parse("a user changes the thermostat at {clock}"))
def when_user_changes(context: ArrivalContext, clock: str):
    assert context.tracker is not None
    context.tracker.note_user_change()
    context.cycle(_at(clock), None)


@when(parsers.parse("the slot is removed at {clock}"))
def when_slot_removed(context: ArrivalContext, clock: str):
    context.driven = False
    context.next_slot_id = OTHER_SLOT_ID
    context.cycle(_at(clock), None)


@then("the prediction confidence is unknown")
def then_unknown(context: ArrivalContext):
    assert context.confidence().confidence is None


@then(parsers.parse("{count:d} measured preheats are reported"))
def then_count(context: ArrivalContext, count: int):
    assert context.confidence().preheats_count == count


@then(parsers.parse("a preheat arriving {minutes:d} minutes {direction} is recorded"))
def then_recorded(context: ArrivalContext, minutes: int, direction: str):
    (outcome,) = context.store.outcomes
    expected = -minutes if direction == "early" else minutes
    assert outcome.error_minutes == pytest.approx(expected, abs=0.1)
    assert outcome.counts


@then(parsers.parse("the prediction confidence is {percent:d} percent"))
def then_percent(context: ArrivalContext, percent: int):
    confidence = context.confidence().confidence
    assert confidence is not None
    assert confidence * 100 == pytest.approx(percent, abs=0.5)


@then(parsers.parse("the prediction confidence is about {percent:d} percent"))
def then_about_percent(context: ArrivalContext, percent: int):
    confidence = context.confidence().confidence
    assert confidence is not None
    assert confidence * 100 == pytest.approx(percent, abs=2)


@then(parsers.parse("the median arrival error is {minutes:d} minutes"))
def then_median(context: ArrivalContext, minutes: int):
    assert context.confidence().median_error_minutes == pytest.approx(minutes)


@then("the preheat is recorded as left out because of a user change")
def then_left_out(context: ArrivalContext):
    (outcome,) = context.store.outcomes
    assert outcome.exclusion is ArrivalExclusionReason.USER_CHANGE


@then("no preheat is recorded")
def then_nothing(context: ArrivalContext):
    assert context.store.outcomes == []
