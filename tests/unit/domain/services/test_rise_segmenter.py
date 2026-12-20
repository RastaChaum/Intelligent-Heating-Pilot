"""Unit tests for the anchoring and the end of heating rises (#351)."""

from __future__ import annotations

from datetime import timedelta

from custom_components.intelligent_heating_pilot.domain.services.rise_segmenter import (
    RiseSegmenter,
    float_readings,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    AnchorKind,
    RiseEnd,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalMeasurement,
)
from tests.unit.domain.fixtures import ClimateHistoryBuilder, get_test_datetime, ramp

START = get_test_datetime()
END = START + timedelta(hours=12)


def _idle_room(temp: float = 18.0, target: float = 18.0) -> ClimateHistoryBuilder:
    """A room at its target, the thermostat idle in heating mode, from minute 0."""
    return ClimateHistoryBuilder(START).state(0).target(0, target).indoor(0, temp)


def _segments(history: ClimateHistoryBuilder, start=START, end=END):
    return RiseSegmenter().segments(history.build(), start, end)


class TestAnchors:
    def test_a_setpoint_step_up_anchors_a_rise(self) -> None:
        history = _idle_room().target(60, 20.0).state(61, action="heating")
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))

        [segment] = _segments(history)

        assert segment.anchor_time == history.at(60)
        assert segment.anchor_kind is AnchorKind.SETPOINT_STEP_UP
        assert segment.target_temp == 20.0

    def test_a_step_up_the_room_is_already_at_is_not_a_demand(self) -> None:
        history = _idle_room(temp=19.9).target(60, 20.0)

        assert _segments(history) == []

    def test_the_heating_mode_back_on_anchors_a_rise(self) -> None:
        history = _idle_room(temp=20.0, target=20.0).state(60, action="off", mode="off")
        history.indoor(100, 18.5).state(100, action="heating")

        [segment] = _segments(history)

        assert segment.anchor_kind is AnchorKind.HEATING_MODE_ON
        assert segment.anchor_time == history.at(100)

    def test_heating_resumed_after_a_long_idle_anchors_a_rise(self) -> None:
        history = _idle_room(temp=20.0, target=20.0).indoor(30, 19.3)
        history.state(40, action="heating")

        [segment] = _segments(history)

        assert segment.anchor_kind is AnchorKind.HEATING_RESUMED

    def test_tpi_flapping_does_not_anchor_a_rise(self) -> None:
        history = _idle_room(temp=19.3, target=20.0).state(1, action="heating")
        for minute in range(10, 200, 10):
            history.state(minute, action="idle").state(minute + 2, action="heating")

        assert _segments(history) == []

    def test_a_regulation_pulse_close_to_the_target_does_not_anchor_a_rise(self) -> None:
        """#345: a pulse with the room 0.3 °C below its target has nothing to preheat."""
        history = _idle_room(temp=19.7, target=20.0).state(60, action="heating")

        assert _segments(history) == []

    def test_heating_at_the_start_of_the_history_is_not_an_anchor(self) -> None:
        history = ClimateHistoryBuilder(START).state(0, action="heating")
        history.target(0, 20.0).indoor(0, 18.0)

        assert _segments(history) == []

    def test_a_rise_with_no_demand_is_not_a_rise(self) -> None:
        history = _idle_room(temp=20.0, target=20.0)
        history.indoor_curve(60, 240, ramp(20.0, 60, 0.5))

        assert _segments(history) == []

    def test_anchors_before_the_start_are_ignored(self) -> None:
        history = _idle_room().target(60, 20.0)

        assert _segments(history, start=START + timedelta(hours=2)) == []

    def test_successive_steps_make_one_rise_with_the_last_target(self) -> None:
        history = _idle_room().target(60, 19.0).target(90, 20.0)
        history.indoor_curve(60, 400, ramp(18.0, 70, 1.0))

        [segment] = _segments(history)

        assert segment.anchor_time == history.at(60)
        assert segment.target_temp == 20.0
        assert segment.end_reason is RiseEnd.TARGET_REACHED


class TestEnds:
    def test_a_rise_ends_when_the_room_holds_its_target(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))

        [segment] = _segments(history)

        assert segment.end_reason is RiseEnd.TARGET_REACHED
        assert segment.end_time == history.at(195)  # 19.75 °C, read 19.8

    def test_a_single_high_outlier_does_not_end_the_rise(self) -> None:
        history = _idle_room().target(60, 20.0).indoor(100, 19.9).indoor(101, 18.2)
        history.indoor_curve(102, 300, ramp(18.0, 90, 1.0))

        [segment] = _segments(history)

        assert segment.end_time > history.at(150)

    def test_a_lowered_setpoint_aborts_the_rise(self) -> None:
        history = _idle_room().target(60, 20.0).target(120, 18.0)

        [segment] = _segments(history)

        assert segment.end_reason is RiseEnd.SETPOINT_LOWERED
        assert segment.end_time == history.at(120)

    def test_the_mode_off_aborts_the_rise(self) -> None:
        history = _idle_room().target(60, 20.0).state(100, action="off", mode="off")

        [segment] = _segments(history)

        assert segment.end_reason is RiseEnd.MODE_OFF

    def test_a_room_that_never_reaches_its_target_stops_at_the_horizon(self) -> None:
        history = _idle_room().target(60, 20.0)
        for minute in range(70, 600, 10):
            history.state(minute, action="heating")

        [segment] = _segments(history)

        assert segment.end_reason is RiseEnd.HORIZON
        assert segment.end_time == history.at(60 + 360)

    def test_a_rise_still_followed_at_the_end_of_the_data_ends_there(self) -> None:
        history = _idle_room().target(60, 20.0)
        end = START + timedelta(hours=3)

        [segment] = _segments(history, end=end)

        assert segment.end_reason is RiseEnd.DATA_END
        assert segment.end_time == end

    def test_a_rise_still_followed_past_its_horizon_ends_at_the_horizon(self) -> None:
        history = _idle_room().target(60, 20.0)

        [segment] = _segments(history)

        assert segment.end_reason is RiseEnd.HORIZON

    def test_a_new_demand_after_the_target_is_a_new_rise(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 200, ramp(18.0, 90, 1.0))
        history.target(300, 18.0).indoor_curve(300, 500, lambda m: 19.8 - (m - 300) / 60)
        history.target(500, 20.0)

        segments = _segments(history)

        assert [segment.anchor_time for segment in segments] == [history.at(60), history.at(500)]


def _shed(history: ClimateHistoryBuilder, start: int, minutes: int, target: float = 20.0):
    """A VTherm load shedding: power preset and a lowered target, then back to heating."""
    history.state(start, action="idle", preset="power").target(start, 7.0)
    return history.state(start + minutes, action="heating", preset="comfort").target(
        start + minutes, target
    )


class TestLoadShedding:
    def test_a_short_shedding_is_bridged(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))
        _shed(history, 120, 12)

        [segment] = _segments(history)

        assert segment.end_reason is RiseEnd.TARGET_REACHED
        assert segment.sheddings == ((history.at(120), history.at(132)),)

    def test_a_long_shedding_ends_the_rise_where_it_started(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))
        _shed(history, 120, 40)

        segments = _segments(history)

        assert segments[0].end_reason is RiseEnd.LOAD_SHEDDING
        assert segments[0].end_time == history.at(120)

    def test_a_long_shedding_with_no_record_during_it_ends_the_rise(self) -> None:
        """Measured when it ends: no reading or state needs to come while it lasts."""
        history = _idle_room().target(60, 20.0)
        _shed(history, 120, 40)

        segments = _segments(history)

        assert segments[0].end_reason is RiseEnd.LOAD_SHEDDING
        assert segments[0].end_time == history.at(120)

    def test_the_end_of_a_shedding_is_not_an_anchor(self) -> None:
        history = _idle_room(temp=19.7, target=20.0)
        _shed(history, 60, 10)

        assert _segments(history) == []

    def test_a_target_raised_during_a_shedding_anchors_when_it_ends(self) -> None:
        """A comfort slot applied during a power shedding takes effect when it is lifted."""
        history = _idle_room()
        _shed(history, 59, 1)

        [segment] = _segments(history)

        assert segment.anchor_kind is AnchorKind.SETPOINT_STEP_UP
        assert segment.anchor_time == history.at(60)

    def test_a_short_shedding_at_the_end_of_the_data_is_not_a_disturbance(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.state(170, action="idle", preset="power")

        [segment] = _segments(history, end=START + timedelta(minutes=180))

        assert segment.end_reason is RiseEnd.DATA_END

    def test_a_long_shedding_at_the_end_of_the_data_ends_the_rise(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.state(150, action="idle", preset="power")

        [segment] = _segments(history, end=START + timedelta(minutes=180))

        assert segment.end_reason is RiseEnd.LOAD_SHEDDING


def _switch_off(history: ClimateHistoryBuilder, start: int, minutes: int):
    """The heating mode switched off for a while (central load shedding), then back on."""
    history.state(start, action="off", mode="off")
    return history.state(start + minutes, action="heating")


class TestHeatingModeOff:
    def test_a_short_mode_off_is_bridged(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))
        _switch_off(history, 120, 5)

        [segment] = _segments(history)

        assert segment.anchor_time == history.at(60)
        assert segment.end_reason is RiseEnd.TARGET_REACHED

    def test_repeated_short_mode_offs_are_all_bridged(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))
        for minute in range(100, 190, 10):
            _switch_off(history, minute, 5)

        [segment] = _segments(history)

        assert segment.end_reason is RiseEnd.TARGET_REACHED

    def test_a_bridged_mode_off_stays_in_the_heating_time(self) -> None:
        """Brief offs recur during preheats: the rise keeps its clock time, nothing skipped."""
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))
        _switch_off(history, 120, 5)

        [segment] = _segments(history)

        assert segment.sheddings == ()

    def test_a_long_mode_off_ends_the_rise_where_it_started(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))
        _switch_off(history, 120, 40)

        segments = _segments(history)

        assert segments[0].end_reason is RiseEnd.MODE_OFF
        assert segments[0].end_time == history.at(120)

    def test_heating_back_on_after_a_long_off_anchors_a_new_rise(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 119, ramp(18.0, 90, 1.0)).indoor(130, 18.0)
        _switch_off(history, 120, 40)

        segments = _segments(history)

        assert [s.anchor_kind for s in segments] == [
            AnchorKind.SETPOINT_STEP_UP,
            AnchorKind.HEATING_MODE_ON,
        ]
        assert segments[1].anchor_time == history.at(160)

    def test_heating_back_on_after_a_short_off_is_not_an_anchor(self) -> None:
        """A central load shedding switching the room off for 5 minutes is not a new demand."""
        history = _idle_room(temp=19.7, target=20.0)
        _switch_off(history, 60, 5)

        assert _segments(history) == []

    def test_a_target_raised_during_a_short_off_anchors_when_heating_is_back(self) -> None:
        history = _idle_room()
        history.state(60, action="off", mode="off").target(62, 20.0)
        history.state(65, action="heating")

        [segment] = _segments(history)

        assert segment.anchor_kind is AnchorKind.SETPOINT_STEP_UP
        assert segment.anchor_time == history.at(65)

    def test_a_short_mode_off_at_the_end_of_the_data_does_not_end_the_rise(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.state(170, action="off", mode="off")

        [segment] = _segments(history, end=START + timedelta(minutes=180))

        assert segment.end_reason is RiseEnd.DATA_END

    def test_a_long_mode_off_at_the_end_of_the_data_ends_the_rise(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.state(150, action="off", mode="off")

        [segment] = _segments(history, end=START + timedelta(minutes=180))

        assert segment.end_reason is RiseEnd.MODE_OFF
        assert segment.end_time == history.at(150)


class TestSetpointBlip:
    def test_a_setpoint_lowered_for_seconds_is_ignored(self) -> None:
        """A scheduler applying eco then comfort within a minute does not end the rise."""
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))
        history.target(120, 18.0).target(120.6, 20.0)

        [segment] = _segments(history)

        assert segment.end_reason is RiseEnd.TARGET_REACHED

    def test_a_setpoint_lowered_for_good_ends_the_rise_when_it_was_lowered(self) -> None:
        history = _idle_room().target(60, 20.0)
        history.indoor_curve(60, 300, ramp(18.0, 90, 1.0))
        history.target(120, 18.0)

        [segment] = _segments(history)

        assert segment.end_reason is RiseEnd.SETPOINT_LOWERED
        assert segment.end_time == history.at(120)


class TestFloatReadings:
    def test_drops_values_that_are_not_numbers_and_sorts(self) -> None:
        def record(minute: int, value) -> HistoricalMeasurement:
            return HistoricalMeasurement(START + timedelta(minutes=minute), value, {}, "x")

        readings = float_readings(
            [record(2, "19.5"), record(1, "unavailable"), record(0, 19.0), record(3, True)]
        )

        assert readings == [(START, 19.0), (START + timedelta(minutes=2), 19.5)]
