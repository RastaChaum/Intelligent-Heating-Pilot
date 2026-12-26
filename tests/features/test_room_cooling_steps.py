"""pytest-bdd step definitions for learning how a room cools (#332).

Runs the real detection, fit and prediction over a recorded history and an in-memory store.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from custom_components.intelligent_heating_pilot.application.use_cases import LearnCoolingUseCase
from custom_components.intelligent_heating_pilot.domain.services.thermal_model_service import (
    ThermalModelService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cooling import CoolingModel
from tests.cooling_history import (
    OUTDOOR_TEMP,
    ROOM_TEMP,
    STOP,
    FakeSunReader,
    InMemorySegmentStore,
    RoomHistory,
)

scenarios("room_cooling.feature")


class Room:
    """What the scenarios build and observe."""

    def __init__(self) -> None:
        self.history = RoomHistory()
        self.says_when_it_heats = True
        self.store = InMemorySegmentStore()
        self.model: CoolingModel | None = None
        self.minutes: float | None = None
        self.cooling = LearnCoolingUseCase(
            device_id="entry",
            store=self.store,
            sun_reader=FakeSunReader(),
            now=lambda: STOP + timedelta(days=5),
            retention_days=lambda: 30,
            on_learned=lambda: None,
        )


@pytest.fixture
def room() -> Room:
    return Room()


@given("it is 5 °C outside and the room is at 20 °C when its heating stops at 22:00")
def conditions() -> None:
    """The conditions of every night of ``RoomHistory``."""
    assert (OUTDOOR_TEMP, ROOM_TEMP, STOP.hour) == (5.0, 20.0, 22)


@given("a standard climate that does not say when it heats")
def climate_without_action(room: Room) -> None:
    room.says_when_it_heats = False


@given(parsers.parse("{count:d} night without heating for {hours:d} hours"))
@given(parsers.parse("{count:d} nights without heating for {hours:d} hours"))
@given(
    parsers.parse(
        "{count:d} nights where its setpoint is lowered from 20 to 16 °C for {hours:d} hours"
    )
)
def nights(room: Room, count: int, hours: int) -> None:
    for night in range(count):
        room.history.night(night, hours=hours, action=room.says_when_it_heats)


@given("its window opened at 23:30")
def window_opened(room: Room) -> None:
    room.history.window(STOP - timedelta(hours=3), False)
    room.history.window(STOP + timedelta(minutes=90), True)


@given("a room that loses its heat in a straight line, with a speed of 20 hours")
def known_room(room: Room) -> None:
    room.model = CoolingModel(1 / 20, 1.0, True, 480, 3, 15.0)


@given("IHP has read the history")
@when("IHP reads the history")
def read_history(room: Room) -> None:
    asyncio.run(
        room.cooling.learn_from_history(
            room.history.build(), STOP - timedelta(days=1), STOP + timedelta(days=4)
        )
    )


@when("the user resets its learning")
def reset(room: Room) -> None:
    asyncio.run(room.cooling.reset())


@when(parsers.parse("I ask how long it takes to cool to {floor:g} °C"))
def ask_time(room: Room, floor: float) -> None:
    forecast = ThermalModelService().time_to_cool(room.model, ROOM_TEMP, floor, OUTDOOR_TEMP)
    room.minutes = forecast.value


@then(parsers.parse("the room can predict its temperature up to {hours:d} hours after a stop"))
def predicts_up_to(room: Room, hours: int) -> None:
    service, model = ThermalModelService(), room.cooling.model
    assert service.predict_temperature(model, 20.0, 5.0, hours * 60).value is not None
    assert service.predict_temperature(model, 20.0, 5.0, hours * 60 + 1).value is None


@then("the temperature it loses in the first hour is shown")
def loss_is_shown(room: Room) -> None:
    assert room.cooling.report.lost_in_display_time == pytest.approx(0.73, abs=0.05)


@then("the temperature lost is unknown")
def loss_is_unknown(room: Room) -> None:
    assert room.cooling.report.lost_in_display_time is None


@then(parsers.parse('its status is "{status}"'))
def status_is(room: Room, status: str) -> None:
    assert room.cooling.report.status.value == status


@then("the room was followed until 23:30")
def followed_until(room: Room) -> None:
    (segment,) = room.store.segments
    assert segment.duration_minutes == 90


@then(parsers.parse("the answer is {minutes:d} minutes"))
def answer_is(room: Room, minutes: int) -> None:
    assert room.minutes is not None
    assert round(room.minutes) == minutes
