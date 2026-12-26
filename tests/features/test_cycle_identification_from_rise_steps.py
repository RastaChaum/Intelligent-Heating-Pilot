"""pytest-bdd step definitions for the identification of heating rises (#351).

Builds a climate history as the recorder keeps it (heating states, targets, a sensor rounding
to 0.1 °C), runs the real RiseIdentificationService on it, and compares with the current
HeatingCycleService where a scenario says so.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from pytest_bdd import given, parsers, scenarios, then, when

from custom_components.intelligent_heating_pilot.application.use_cases import (
    ChooseLearningModeUseCase,
    CompareCycleDetectionUseCase,
)
from custom_components.intelligent_heating_pilot.domain.services.contextual_lhs_calculator_service import (
    ContextualLHSCalculatorService,
)
from custom_components.intelligent_heating_pilot.domain.services.heating_cycle_service import (
    HeatingCycleService,
)
from custom_components.intelligent_heating_pilot.domain.services.learning_cycle_filter import (
    CycleLearningVerdict,
    is_learnable_cycle,
    learning_verdict,
)
from custom_components.intelligent_heating_pilot.domain.services.rise_cycle_extraction_service import (
    RiseCycleExtractionService,
)
from custom_components.intelligent_heating_pilot.domain.services.rise_identification_service import (
    RiseIdentificationService,
)
from custom_components.intelligent_heating_pilot.domain.services.switchable_cycle_detector import (
    SwitchableCycleDetector,
)
from custom_components.intelligent_heating_pilot.domain.services.warming_anomaly import (
    mark_abnormal_warming,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
    DEFAULT_LEARNING_DETECTION_MODE,
    CycleDetectionMode,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    AnchorKind,
    RiseEnd,
)
from tests.cycle_exclusion_stack import InMemoryExclusionStorage
from tests.unit.application.use_cases.test_choose_learning_mode_use_case import _Store
from tests.unit.domain.fixtures import ClimateHistoryBuilder, ramp

scenarios("cycle_identification_from_rise.feature")

DEVICE_ID = "climate.living_room"
DAY = datetime(2026, 11, 28, tzinfo=UTC)
END_OF_DAY_MINUTE = 24 * 60 - 1
# A TPI thermostat reports its heating state every few minutes while it heats
STATE_INTERVAL_MINUTES = 10
ANCHOR_KINDS = {
    "a setpoint step up": AnchorKind.SETPOINT_STEP_UP,
    "the heating mode back on": AnchorKind.HEATING_MODE_ON,
}


def _minute(clock: str) -> float:
    """Minutes since midnight of an HH:MM or HH:MM:SS time."""
    parts = [int(part) for part in clock.split(":")]
    seconds = parts[2] if len(parts) == 3 else 0
    return parts[0] * 60 + parts[1] + seconds / 60


@pytest.fixture
def rise_context() -> dict[str, Any]:
    """Shared context: the history being built and the results."""
    return {"history": ClimateHistoryBuilder(DAY, DEVICE_ID), "target": None}


def _heat(history: ClimateHistoryBuilder, first: float, last: float) -> None:
    """Heating states reported by a thermostat heating from first to last."""
    minute = first
    while minute <= last:
        history.state(minute, action="heating")
        minute += STATE_INTERVAL_MINUTES


# ---------------------------------------------------------------------------
# GIVEN
# ---------------------------------------------------------------------------


@given(
    parsers.parse(
        "the living room of 2026-11-28, at {temp:g} °C with its thermostat at {target:g} °C"
    )
)
def given_living_room(rise_context: dict[str, Any], temp: float, target: float) -> None:
    history = rise_context["history"]
    history.state(_minute("04:00")).target(_minute("04:00"), target).indoor(_minute("04:00"), temp)
    rise_context["target"] = target


@given(parsers.parse("the target steps up to {target:g} °C at {clock}"))
def given_target_step(rise_context: dict[str, Any], target: float, clock: str) -> None:
    rise_context["history"].target(_minute(clock), target)
    rise_context["target"] = target
    _heat(rise_context["history"], _minute(clock), _minute("09:30"))


@given(
    parsers.parse(
        "a single {outlier:g} °C reading at {clock}, back to {temp:g} °C forty seconds later"
    )
)
def given_outlier(rise_context: dict[str, Any], outlier: float, clock: str, temp: float) -> None:
    minute = _minute(clock)
    rise_context["history"].indoor(minute, outlier).indoor(minute + 40 / 60, temp)


@given(
    parsers.parse(
        "the thermostat sheds its load for {minutes:d} minutes at {clock}, "
        "the room not warming meanwhile"
    )
)
def given_load_shedding(rise_context: dict[str, Any], minutes: int, clock: str) -> None:
    start = _minute(clock)
    history = rise_context["history"]
    history.without_states(start, start + minutes)
    history.state(start, action="idle", preset="power").target(start, 7.0)
    history.state(start + minutes, action="heating", preset="comfort")
    history.target(start + minutes, rise_context["target"])
    rise_context["shedding"] = (start, minutes)


@given(
    parsers.parse(
        "the thermostat sheds its load from {start}, until the target steps up to "
        "{target:g} °C at {clock}"
    )
)
def given_step_up_ending_shedding(
    rise_context: dict[str, Any], start: str, target: float, clock: str
) -> None:
    history = rise_context["history"]
    history.state(_minute(start), action="idle", preset="power").target(_minute(start), 15.0)
    history.state(_minute(clock), action="heating", preset="comfort")
    given_target_step(rise_context, target, clock)


@given(
    parsers.parse(
        "a central load shedding switches the heating off for {minutes:d} minutes "
        "every {period:d} minutes from {first} to {last}"
    )
)
def given_central_shedding(
    rise_context: dict[str, Any], minutes: int, period: int, first: str, last: str
) -> None:
    history = rise_context["history"]
    start = _minute(first)
    while start < _minute(last):
        history.without_states(start, start + minutes)
        history.state(start, action="off", mode="off")
        history.state(start + minutes, action="heating")
        start += period


@given(
    parsers.parse(
        "the scheduler lowers the target to {eco:g} °C at {clock} "
        "and raises it back {seconds:d} seconds later"
    )
)
def given_setpoint_blip(rise_context: dict[str, Any], eco: float, clock: str, seconds: int) -> None:
    minute = _minute(clock)
    history = rise_context["history"]
    history.target(minute, eco).target(minute + seconds / 60, rise_context["target"])


@given(
    parsers.parse(
        "the room stays at {temp:g} °C until {clock}, then warms by {slope:g} °C per hour"
    )
)
def given_rise(rise_context: dict[str, Any], temp: float, clock: str, slope: float) -> None:
    curve = ramp(temp, _minute(clock), slope)
    if "shedding" in rise_context:
        curve = _paused(curve, *rise_context["shedding"])
    rise_context["history"].indoor_curve(int(_minute("05:33")), int(_minute("09:30")), curve)


def _paused(curve: Any, start: float, minutes: float) -> Any:
    """The same curve, the room not warming during a shedding of minutes from start."""

    def temperature_at(minute: float) -> float:
        lost = min(max(minute - start, 0.0), minutes)
        return curve(minute - lost)

    return temperature_at


@given(parsers.parse("a room at {temp:g} °C whose thermostat targets {target:g} °C and stays idle"))
def given_idle_room(rise_context: dict[str, Any], temp: float, target: float) -> None:
    history = rise_context["history"]
    history.state(_minute("08:00")).target(_minute("08:00"), target).indoor(_minute("08:00"), temp)
    rise_context["target"] = target
    rise_context["start_temp"] = temp


@given(parsers.parse("the sun warms the room by {gain:g} °C over {hours:d} hours from {clock}"))
def given_sun(rise_context: dict[str, Any], gain: float, hours: int, clock: str) -> None:
    start = _minute(clock)
    curve = ramp(rise_context["start_temp"], start, gain / hours)
    rise_context["history"].indoor_curve(int(start), int(start + hours * 60), curve)


@given(parsers.parse("a window is opened at {clock} and the thermostat switches off"))
def given_window_opened(rise_context: dict[str, Any], clock: str) -> None:
    rise_context["history"].state(_minute(clock), action="off", mode="off")
    rise_context["window_opened"] = _minute(clock)


@given(
    parsers.parse(
        "the room cools to {temp:g} °C by {clock}, when the window is closed and the "
        "thermostat heats again"
    )
)
def given_window_closed(rise_context: dict[str, Any], temp: float, clock: str) -> None:
    opened, closed = rise_context["window_opened"], _minute(clock)
    start = rise_context["start_temp"]
    rate = (start - temp) / (closed - opened)
    rise_context["history"].indoor_curve(
        int(opened), int(closed), lambda minute: start - (minute - opened) * rate
    )
    _heat(rise_context["history"], closed, _minute("13:00"))
    rise_context["cooled_to"] = temp


@given(parsers.parse("the room warms by {slope:g} °C per hour from {clock}"))
def given_warms_from(rise_context: dict[str, Any], slope: float, clock: str) -> None:
    curve = ramp(rise_context["cooled_to"], _minute(clock), slope)
    rise_context["history"].indoor_curve(int(_minute(clock)), int(_minute("13:00")), curve)


# ---------------------------------------------------------------------------
# WHEN
# ---------------------------------------------------------------------------


def _window() -> tuple[datetime, datetime]:
    return DAY, DAY + timedelta(minutes=END_OF_DAY_MINUTE)


@when("IHP identifies the heating rises")
def when_identify(rise_context: dict[str, Any]) -> None:
    start, end = _window()
    history = rise_context["history"].build()
    rise_context["history_set"] = history
    rise_context["rises"] = asyncio.run(
        RiseIdentificationService().identify_rises(DEVICE_ID, history, start, end)
    )


@when("the card compares the cycle detection modes on that day, listing the rise fit")
def when_compare(rise_context: dict[str, Any]) -> None:
    start, end = _window()
    history = rise_context["history"].build()

    async def read_history(_start: datetime, _end: datetime) -> Any:
        return history

    use_case = CompareCycleDetectionUseCase(
        device_id=DEVICE_ID,
        read_history=read_history,
        detectors={
            CycleDetectionMode.THRESHOLDS: HeatingCycleService(),
            CycleDetectionMode.RISE_FIT: RiseCycleExtractionService(RiseIdentificationService()),
        },
        learning_mode=lambda: DEFAULT_LEARNING_DETECTION_MODE,
        contextual_lhs_calculator=ContextualLHSCalculatorService(local_tz=UTC),
        exclusion_storage=InMemoryExclusionStorage(),
    )
    rise_context["comparison"] = asyncio.run(
        use_case.compare(start, end, CycleDetectionMode.RISE_FIT)
    )


# ---------------------------------------------------------------------------
# THEN
# ---------------------------------------------------------------------------


def _only_rise(rise_context: dict[str, Any]) -> Any:
    rises = rise_context["rises"]
    assert len(rises) == 1, rises
    return rises[0]


@then(parsers.parse("there is 1 rise, anchored at {clock} on {kind}"))
def then_one_rise(rise_context: dict[str, Any], clock: str, kind: str) -> None:
    rise = _only_rise(rise_context)
    assert rise.anchor_time == DAY + timedelta(minutes=_minute(clock))
    assert rise.segment.anchor_kind is ANCHOR_KINDS[kind]


@then("there is no rise")
def then_no_rise(rise_context: dict[str, Any]) -> None:
    assert rise_context["rises"] == []


@then(
    parsers.parse("the rise has a dead time of {minutes:d} minutes, within {tolerance:d} minutes")
)
def then_dead_time(rise_context: dict[str, Any], minutes: int, tolerance: int) -> None:
    fit = _only_rise(rise_context).fit
    assert fit is not None
    assert fit.dead_time_minutes == pytest.approx(minutes, abs=tolerance)


@then(parsers.parse("the rise has a heating slope of {slope:g} °C/h, within {tolerance:g} °C/h"))
def then_slope(rise_context: dict[str, Any], slope: float, tolerance: float) -> None:
    fit = _only_rise(rise_context).fit
    assert fit is not None
    assert fit.slope_per_hour == pytest.approx(slope, abs=tolerance)


@then("the rise ends when the room reaches its target")
def then_target_reached(rise_context: dict[str, Any]) -> None:
    assert _only_rise(rise_context).segment.end_reason is RiseEnd.TARGET_REACHED


@then("the rise is learnable")
def then_learnable(rise_context: dict[str, Any]) -> None:
    rise = _only_rise(rise_context)
    assert rise.learnable, rise


@then("the current extraction does not learn from that morning")
def then_current_rejects(rise_context: dict[str, Any]) -> None:
    start, end = _window()
    cycles = asyncio.run(
        HeatingCycleService().extract_heating_cycles(
            DEVICE_ID, rise_context["history_set"], start, end
        )
    )
    assert cycles, "the current extraction finds the cycle"
    assert not any(is_learnable_cycle(cycle) for cycle in cycles)


def _summary(rise_context: dict[str, Any], mode: CycleDetectionMode) -> Any:
    return next(s for s in rise_context["comparison"].summaries if s.mode is mode)


@then("the rise fit detects 1 cycle, which learning would use")
def then_rise_fit_summary(rise_context: dict[str, Any]) -> None:
    summary = _summary(rise_context, CycleDetectionMode.RISE_FIT)
    assert (summary.total, summary.used) == (1, 1)


@then("the thresholds detect 1 cycle, which learning would not use")
def then_thresholds_summary(rise_context: dict[str, Any]) -> None:
    summary = _summary(rise_context, CycleDetectionMode.THRESHOLDS)
    assert (summary.total, summary.used) == (1, 0)
    assert summary.reasons == {"no_heating_slope": 1}


@then(
    parsers.parse(
        "the listed cycle has a heating slope of {slope:g} °C/h, within {tolerance:g} °C/h"
    )
)
def then_listed_slope(rise_context: dict[str, Any], slope: float, tolerance: float) -> None:
    [insight] = rise_context["comparison"].cycles
    assert insight.cycle.avg_heating_slope == pytest.approx(slope, abs=tolerance)


@then("IHP learns from the rise fit")
def then_learning_mode(rise_context: dict[str, Any]) -> None:
    assert rise_context["comparison"].learning_mode is CycleDetectionMode.RISE_FIT


# ---------------------------------------------------------------------------
# Choosing the learning mode (#351, second step)
# ---------------------------------------------------------------------------


def _detector() -> SwitchableCycleDetector:
    return SwitchableCycleDetector(
        {
            CycleDetectionMode.THRESHOLDS: HeatingCycleService(),
            CycleDetectionMode.RISE_FIT: RiseCycleExtractionService(RiseIdentificationService()),
        },
        DEFAULT_LEARNING_DETECTION_MODE,
    )


async def _noop() -> None:
    return None


@when("a device with no chosen mode learns from that day")
def when_learn_by_default(rise_context: dict[str, Any]) -> None:
    start, end = _window()
    history = rise_context["history"].build()
    detector = _detector()
    asyncio.run(ChooseLearningModeUseCase(DEVICE_ID, detector, _Store(), _noop).restore())
    rise_context["learned"] = asyncio.run(
        detector.extract_heating_cycles(DEVICE_ID, history, start, end)
    )


@given("a device whose administrator chose the thresholds")
def given_chose_thresholds(rise_context: dict[str, Any]) -> None:
    store = _Store()
    asyncio.run(store.save(CycleDetectionMode.THRESHOLDS))
    rise_context["mode_store"] = store


@when("the device restarts")
def when_restart(rise_context: dict[str, Any]) -> None:
    use_case = ChooseLearningModeUseCase(DEVICE_ID, _detector(), rise_context["mode_store"], _noop)
    rise_context["restored_mode"] = asyncio.run(use_case.restore())


@then("IHP learns from the thresholds")
def then_keeps_thresholds(rise_context: dict[str, Any]) -> None:
    assert rise_context["restored_mode"] is CycleDetectionMode.THRESHOLDS


@when("an administrator chooses to learn from the rise fit after choosing the thresholds")
def when_choose_rise_fit(rise_context: dict[str, Any]) -> None:
    start, end = _window()
    history = rise_context["history"].build()
    detector, store = _detector(), _Store()
    detector.select(CycleDetectionMode.THRESHOLDS)

    async def relearn() -> None:
        rise_context["learned"] = await detector.extract_heating_cycles(
            DEVICE_ID, history, start, end
        )

    use_case = ChooseLearningModeUseCase(DEVICE_ID, detector, store, relearn)
    asyncio.run(use_case.choose(CycleDetectionMode.RISE_FIT))
    rise_context["mode_store"] = store


@then(parsers.parse("IHP learns again from that day, with {count:d} cycle it uses"))
def then_learned_again(rise_context: dict[str, Any], count: int) -> None:
    learned = rise_context["learned"]
    assert len(learned) == count
    assert all(is_learnable_cycle(cycle) for cycle in learned)


@then(
    parsers.parse(
        "the learned cycle has a heating slope of {slope:g} °C/h, within {tolerance:g} °C/h"
    )
)
def then_learned_slope(rise_context: dict[str, Any], slope: float, tolerance: float) -> None:
    [cycle] = rise_context["learned"]
    assert cycle.avg_heating_slope == pytest.approx(slope, abs=tolerance)


@then("IHP still learns from the rise fit after a restart")
def then_mode_restored(rise_context: dict[str, Any]) -> None:
    async def noop() -> None:
        return None

    restarted = ChooseLearningModeUseCase(DEVICE_ID, _detector(), rise_context["mode_store"], noop)
    assert asyncio.run(restarted.restore()) is CycleDetectionMode.RISE_FIT


# ---------------------------------------------------------------------------
# Heat from another source (#310)
# ---------------------------------------------------------------------------


@given("a bathroom preheated on 9 mornings at 0.6 °C per hour, with a shower during the last one")
def given_bathroom_mornings(rise_context: dict[str, Any]) -> None:
    builder = ClimateHistoryBuilder(DAY)
    for morning in range(9):
        start = morning * 24 * 60 + 300
        builder.state(start - 60).target(start - 60, 17.0).indoor(start - 60, 18.0)
        builder.state(start, action="heating").target(start, 20.0)
        last = start + (100 if morning == 8 else 220)
        for minute in range(start + 30, last, 10):
            builder.indoor(minute, round(18.0 + (minute - start - 20) * 0.01, 1))
        if morning == 8:
            builder.indoor(last + 2, 19.4).indoor(last + 6, 20.1).indoor(last + 20, 20.1)
        builder.state(start + 240).target(start + 240, 17.0).indoor(start + 300, 18.0)
    rise_context["history"] = builder


@when("IHP detects its cycles from the rise fit")
def when_detect_with_the_card(rise_context: dict[str, Any]) -> None:
    history = rise_context["history"].build()
    cycles = asyncio.run(
        _detector()
        .detectors[CycleDetectionMode.RISE_FIT]
        .extract_heating_cycles(DEVICE_ID, history, DAY, DAY + timedelta(days=9))
    )
    rise_context["verdicts"] = [learning_verdict(c) for c in mark_abnormal_warming(cycles)]


@then("the last cycle is left out because it warmed abnormally fast")
def then_last_abnormal(rise_context: dict[str, Any]) -> None:
    assert rise_context["verdicts"][-1] is CycleLearningVerdict.ABNORMAL_WARMING


@then("the 8 other cycles are learned from")
def then_others_used(rise_context: dict[str, Any]) -> None:
    assert rise_context["verdicts"][:-1] == [CycleLearningVerdict.USED] * 8
