"""Unit tests for HAEventBridge smart filtering and deduplication logic.

Two layers of tests:
- Pure unit tests (no HA): test the filter helpers and deduplication logic in isolation.
- Integration-style tests (with ``hass`` fixture): test the full event-bridge behavior
  against a real HA event bus, including regression coverage for bug #81.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.core import CoreState, HomeAssistant

from custom_components.intelligent_heating_pilot.application import HeatingOrchestrator
from custom_components.intelligent_heating_pilot.infrastructure.event_bridge import (
    _MONITORED_ENTITY_CHANGE_THRESHOLD,
    HAEventBridge,
)

# ---------------------------------------------------------------------------
# Pure-unit helpers (no hass)
# ---------------------------------------------------------------------------


def _make_state(state_str: str, attributes: dict | None = None) -> Mock:
    """Return a lightweight mock of a HA State object."""
    s = Mock()
    s.state = state_str
    s.attributes = attributes or {}
    return s


def _make_event(entity_id: str, old_state, new_state) -> Mock:
    """Build a fake EventStateChangedData-style event."""
    event = Mock()
    event.data = {
        "entity_id": entity_id,
        "old_state": old_state,
        "new_state": new_state,
    }
    return event


def _make_bridge(**kwargs) -> HAEventBridge:
    """Create an HAEventBridge with sensible defaults for unit testing."""
    hass = Mock()
    hass.state = CoreState.running
    hass.bus = Mock()
    orchestrator = AsyncMock()
    return HAEventBridge(
        hass=hass,
        orchestrator=orchestrator,
        climate_entity_id=kwargs.get("vtherm_entity_id", "climate.vtherm"),
        scheduler_entity_ids=kwargs.get("scheduler_entity_ids", ["switch.schedule_1"]),
        monitored_entity_ids=kwargs.get("monitored_entity_ids", []),
        entry_id=kwargs.get("entry_id", "entry_abc"),
    )


# ---------------------------------------------------------------------------
# Integration-style fixtures (with hass)
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_orchestrator() -> Mock:
    """Create mock orchestrator with default None response."""
    service = Mock(spec=HeatingOrchestrator)
    service.calculate_and_schedule_anticipation = AsyncMock(return_value=None)
    return service


@pytest.fixture
def get_ihp_enabled_mock() -> Mock:
    """Create mock get_ihp_enabled callback (default: enabled)."""
    return Mock(return_value=True)


@pytest.fixture
def event_bridge(
    hass: HomeAssistant,
    mock_orchestrator: Mock,
    get_ihp_enabled_mock: Mock,
) -> HAEventBridge:
    """Create HAEventBridge instance for integration-style tests."""
    return HAEventBridge(
        hass=hass,
        orchestrator=mock_orchestrator,
        climate_entity_id="climate.bedroom",
        scheduler_entity_ids=["switch.bedroom_schedule"],
        monitored_entity_ids=["sensor.bedroom_humidity", "sensor.cloud_coverage"],
        entry_id="test_entry",
        get_ihp_enabled_func=get_ihp_enabled_mock,
    )


def _full_anticipation_data(
    anticipated_start_time: datetime | None = None,
    next_schedule_time: datetime | None = None,
) -> dict:
    """Create a complete anticipation data dict (successful case)."""
    now = datetime.now(UTC)
    return {
        "anticipated_start_time": anticipated_start_time or now + timedelta(minutes=30),
        "next_schedule_time": next_schedule_time or now + timedelta(hours=1),
        "next_target_temperature": 21.0,
        "anticipation_minutes": 30.0,
        "current_temp": 18.5,
        "learned_heating_slope": 2.5,
        "confidence_level": 85.0,
        "scheduler_entity": "switch.bedroom_schedule",
    }


def _partial_anticipation_data(
    current_temp: float | None = 18.5,
    learned_heating_slope: float | None = 2.5,
) -> dict:
    """Create a partial anticipation data dict (minimal values, None schedule fields)."""
    return {
        "anticipated_start_time": None,
        "next_schedule_time": None,
        "next_target_temperature": None,
        "anticipation_minutes": None,
        "current_temp": current_temp,
        "learned_heating_slope": learned_heating_slope,
        "confidence_level": None,
        "scheduler_entity": None,
    }


# ===========================================================================
# _has_meaningful_scheduler_change
# ===========================================================================


class TestHasMeaningfulSchedulerChange:
    """Tests for scheduler entity change filtering."""

    def test_no_old_state_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("switch.schedule_1", None, _make_state("on"))
        assert bridge._has_meaningful_scheduler_change(event) is True

    def test_no_new_state_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("switch.schedule_1", _make_state("on"), None)
        assert bridge._has_meaningful_scheduler_change(event) is True

    def test_enabled_to_disabled_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event(
            "switch.schedule_1",
            _make_state("on", {"next_trigger": "2025-01-01T07:00:00+00:00", "actions": []}),
            _make_state("off", {"next_trigger": "2025-01-01T07:00:00+00:00", "actions": []}),
        )
        assert bridge._has_meaningful_scheduler_change(event) is True

    def test_next_trigger_changed_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event(
            "switch.schedule_1",
            _make_state("on", {"next_trigger": "2025-01-01T07:00:00+00:00", "actions": []}),
            _make_state("on", {"next_trigger": "2025-01-01T08:00:00+00:00", "actions": []}),
        )
        assert bridge._has_meaningful_scheduler_change(event) is True

    def test_native_schedule_next_event_changed_is_meaningful(self):
        """Regression #188: moving the next ON time of a native schedule must recalculate."""
        bridge = _make_bridge()
        event = _make_event(
            "schedule.heating",
            _make_state("off", {"next_event": "2025-01-02T07:00:00+00:00"}),
            _make_state("off", {"next_event": "2025-01-02T06:30:00+00:00"}),
        )
        assert bridge._has_meaningful_scheduler_change(event) is True

    def test_native_schedule_same_next_event_is_not_meaningful(self):
        """An attribute-only update with an unchanged next_event is ignored."""
        bridge = _make_bridge()
        event = _make_event(
            "schedule.heating",
            _make_state("off", {"next_event": "2025-01-02T07:00:00+00:00", "icon": "mdi:a"}),
            _make_state("off", {"next_event": "2025-01-02T07:00:00+00:00", "icon": "mdi:b"}),
        )
        assert bridge._has_meaningful_scheduler_change(event) is False

    def test_native_schedule_next_event_appears_is_meaningful(self):
        """A native schedule gaining a next_event (None -> value) must recalculate."""
        bridge = _make_bridge()
        event = _make_event(
            "schedule.heating",
            _make_state("off", {}),
            _make_state("off", {"next_event": "2025-01-02T07:00:00+00:00"}),
        )
        assert bridge._has_meaningful_scheduler_change(event) is True

    def test_actions_changed_is_meaningful(self):
        bridge = _make_bridge()
        old_actions = [{"entity_id": "climate.vtherm", "service_data": {"temperature": 19}}]
        new_actions = [{"entity_id": "climate.vtherm", "service_data": {"temperature": 21}}]
        event = _make_event(
            "switch.schedule_1",
            _make_state(
                "on", {"next_trigger": "2025-01-01T07:00:00+00:00", "actions": old_actions}
            ),
            _make_state(
                "on", {"next_trigger": "2025-01-01T07:00:00+00:00", "actions": new_actions}
            ),
        )
        assert bridge._has_meaningful_scheduler_change(event) is True

    def test_irrelevant_attribute_change_is_not_meaningful(self):
        """Updating last_triggered or other internal counters must be ignored."""
        bridge = _make_bridge()
        actions = [{"entity_id": "climate.vtherm", "service_data": {"temperature": 21}}]
        event = _make_event(
            "switch.schedule_1",
            _make_state(
                "on",
                {
                    "next_trigger": "2025-01-01T07:00:00+00:00",
                    "actions": actions,
                    "last_triggered": "2025-01-01T06:55:00+00:00",
                },
            ),
            _make_state(
                "on",
                {
                    "next_trigger": "2025-01-01T07:00:00+00:00",
                    "actions": actions,
                    "last_triggered": "2025-01-01T07:00:00+00:00",
                },
            ),
        )
        assert bridge._has_meaningful_scheduler_change(event) is False

    def test_no_change_at_all_is_not_meaningful(self):
        bridge = _make_bridge()
        attrs = {"next_trigger": "2025-01-01T07:00:00+00:00", "actions": []}
        event = _make_event(
            "switch.schedule_1",
            _make_state("on", attrs),
            _make_state("on", attrs),
        )
        assert bridge._has_meaningful_scheduler_change(event) is False


# ===========================================================================
# _has_meaningful_monitored_change
# ===========================================================================


class TestHasMeaningfulMonitoredChange:
    """Tests for monitored entity (humidity / cloud coverage) change filtering."""

    def test_no_old_state_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("sensor.humidity", None, _make_state("65.0"))
        assert bridge._has_meaningful_monitored_change(event) is True

    def test_no_new_state_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("sensor.humidity", _make_state("65.0"), None)
        assert bridge._has_meaningful_monitored_change(event) is True

    def test_large_change_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event(
            "sensor.humidity",
            _make_state("60.0"),
            _make_state(str(60.0 + _MONITORED_ENTITY_CHANGE_THRESHOLD + 0.1)),
        )
        assert bridge._has_meaningful_monitored_change(event) is True

    def test_change_exactly_at_threshold_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event(
            "sensor.humidity",
            _make_state("60.0"),
            _make_state(str(60.0 + _MONITORED_ENTITY_CHANGE_THRESHOLD)),
        )
        assert bridge._has_meaningful_monitored_change(event) is True

    def test_small_change_is_not_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("sensor.humidity", _make_state("65.0"), _make_state("65.1"))
        assert bridge._has_meaningful_monitored_change(event) is False

    def test_become_unavailable_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("sensor.humidity", _make_state("65.0"), _make_state("unavailable"))
        assert bridge._has_meaningful_monitored_change(event) is True

    def test_recover_from_unavailable_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("sensor.humidity", _make_state("unavailable"), _make_state("65.0"))
        assert bridge._has_meaningful_monitored_change(event) is True

    def test_still_unavailable_is_not_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("sensor.humidity", _make_state("unavailable"), _make_state("unknown"))
        assert bridge._has_meaningful_monitored_change(event) is False

    def test_non_numeric_state_change_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("sensor.cloud", _make_state("clear"), _make_state("overcast"))
        assert bridge._has_meaningful_monitored_change(event) is True

    def test_same_non_numeric_state_is_not_meaningful(self):
        bridge = _make_bridge()
        event = _make_event("sensor.cloud", _make_state("clear"), _make_state("clear"))
        assert bridge._has_meaningful_monitored_change(event) is False


# ===========================================================================
# _is_meaningful_change_from_last
# ===========================================================================


class TestIsMeaningfulChangeFromLast:
    """Tests for output-data deduplication logic."""

    def _base_data(self) -> dict:
        return {
            "entry_id": "entry_abc",
            "anticipated_start_time": "2025-01-01T06:30:00+00:00",
            "next_schedule_time": "2025-01-01T07:00:00+00:00",
            "next_target_temperature": 21.0,
            "anticipation_minutes": 30.0,
            "current_temp": 18.5,
            "learned_heating_slope": 2.0,
            "confidence_level": 0.8,
            "scheduler_entity": "switch.schedule_1",
        }

    def test_no_last_data_is_meaningful(self):
        bridge = _make_bridge()
        assert bridge._is_meaningful_change_from_last(self._base_data()) is True

    def test_identical_data_is_not_meaningful(self):
        bridge = _make_bridge()
        data = self._base_data()
        bridge._last_published_data = dict(data)
        assert bridge._is_meaningful_change_from_last(data) is False

    def test_schedule_time_change_is_meaningful(self):
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["next_schedule_time"] = "2025-01-01T08:00:00+00:00"
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_target_temp_change_is_meaningful(self):
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["next_target_temperature"] = 22.0
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_scheduler_entity_change_is_meaningful(self):
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["scheduler_entity"] = "switch.schedule_2"
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_current_temp_change_above_threshold_is_meaningful(self):
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["current_temp"] = 18.5 + 0.1  # exactly at threshold
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_current_temp_change_below_threshold_is_not_meaningful(self):
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["current_temp"] = 18.5 + 0.05  # below threshold
        assert bridge._is_meaningful_change_from_last(new_data) is False

    def test_lhs_change_above_threshold_is_meaningful(self):
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["learned_heating_slope"] = 2.0 + 0.06  # above threshold (avoid fp boundary)
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_lhs_change_below_threshold_is_not_meaningful(self):
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["learned_heating_slope"] = 2.0 + 0.01  # below threshold
        assert bridge._is_meaningful_change_from_last(new_data) is False

    def test_confidence_only_change_is_meaningful(self):
        """A confidence change alone must be republished, or its sensor goes stale."""
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["confidence_level"] = 0.8 + 0.02  # above threshold
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_a_new_measured_preheat_is_meaningful(self):
        """A measured preheat changes the statistics even when the percentage barely moves (#301)."""
        bridge = _make_bridge()
        bridge._last_published_data = {**self._base_data(), "prediction_confidence": {"n": 4}}
        new_data = {**self._base_data(), "prediction_confidence": {"n": 5}}
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_confidence_change_below_threshold_is_not_meaningful(self):
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["confidence_level"] = 0.8 + 0.001  # below threshold
        assert bridge._is_meaningful_change_from_last(new_data) is False

    def test_anticipated_start_change_above_tolerance_is_meaningful(self):
        """Change >= 60 s in anticipated_start_time must be considered meaningful."""
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["anticipated_start_time"] = "2025-01-01T06:31:00+00:00"  # +60 s
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_anticipated_start_change_below_tolerance_is_not_meaningful(self):
        """Change < 60 s in anticipated_start_time should be suppressed."""
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["anticipated_start_time"] = "2025-01-01T06:30:30+00:00"  # +30 s
        assert bridge._is_meaningful_change_from_last(new_data) is False

    def test_none_to_none_anticipated_start_is_not_meaningful(self):
        """Two identical clear (None) events should not be considered meaningful."""
        bridge = _make_bridge()
        bridge._last_published_data = {
            "anticipated_start_time": None,
            "next_schedule_time": None,
            "next_target_temperature": None,
            "scheduler_entity": None,
            "current_temp": 18.5,
            "learned_heating_slope": 2.0,
        }
        new_data = dict(bridge._last_published_data)
        assert bridge._is_meaningful_change_from_last(new_data) is False

    def test_none_to_value_anticipated_start_is_meaningful(self):
        """Transition from None to an actual start time is meaningful."""
        bridge = _make_bridge()
        bridge._last_published_data = {
            "anticipated_start_time": None,
            "next_schedule_time": None,
            "next_target_temperature": None,
            "scheduler_entity": None,
            "current_temp": 18.5,
            "learned_heating_slope": 2.0,
        }
        new_data = dict(self._base_data())
        assert bridge._is_meaningful_change_from_last(new_data) is True

    # ------------------------------------------------------------------
    # None-transition tests for current_temp and learned_heating_slope
    # ------------------------------------------------------------------

    def test_current_temp_none_to_value_is_meaningful(self):
        """Sensor becoming available (None → value) must be considered meaningful."""
        bridge = _make_bridge()
        base = dict(self._base_data())
        base["current_temp"] = None
        bridge._last_published_data = base
        new_data = dict(self._base_data())
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_current_temp_value_to_none_is_meaningful(self):
        """Sensor becoming unavailable (value → None) must be considered meaningful."""
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["current_temp"] = None
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_current_temp_both_none_is_not_meaningful(self):
        """Both current_temp values being None means no change."""
        bridge = _make_bridge()
        base = dict(self._base_data())
        base["current_temp"] = None
        bridge._last_published_data = base
        new_data = dict(base)
        assert bridge._is_meaningful_change_from_last(new_data) is False

    def test_lhs_none_to_value_is_meaningful(self):
        """LHS sensor becoming available (None → value) must be considered meaningful."""
        bridge = _make_bridge()
        base = dict(self._base_data())
        base["learned_heating_slope"] = None
        bridge._last_published_data = base
        new_data = dict(self._base_data())
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_lhs_value_to_none_is_meaningful(self):
        """LHS sensor becoming unavailable (value → None) must be considered meaningful."""
        bridge = _make_bridge()
        bridge._last_published_data = self._base_data()
        new_data = dict(self._base_data())
        new_data["learned_heating_slope"] = None
        assert bridge._is_meaningful_change_from_last(new_data) is True

    def test_lhs_both_none_is_not_meaningful(self):
        """Both learned_heating_slope values being None means no change."""
        bridge = _make_bridge()
        base = dict(self._base_data())
        base["learned_heating_slope"] = None
        bridge._last_published_data = base
        new_data = dict(base)
        assert bridge._is_meaningful_change_from_last(new_data) is False


# ===========================================================================
# _recalculate_and_publish – deduplication (pure unit)
# ===========================================================================


class TestRecalculateAndPublishDeduplication:
    """Verify that _recalculate_and_publish deduplicates identical data."""

    def _bridge_with_orchestrator(self, anticipation_data) -> HAEventBridge:
        hass = Mock()
        hass.state = CoreState.running
        hass.bus = Mock()
        orchestrator = AsyncMock()
        orchestrator.calculate_and_schedule_anticipation = AsyncMock(return_value=anticipation_data)
        return HAEventBridge(
            hass=hass,
            orchestrator=orchestrator,
            climate_entity_id="climate.vtherm",
            scheduler_entity_ids=["switch.schedule_1"],
            entry_id="entry_abc",
        )

    def _anticipation_data(self) -> dict:
        dt_start = datetime(2025, 1, 1, 6, 30, 0, tzinfo=UTC)
        dt_sched = datetime(2025, 1, 1, 7, 0, 0, tzinfo=UTC)
        return {
            "anticipated_start_time": dt_start,
            "next_schedule_time": dt_sched,
            "next_target_temperature": 21.0,
            "anticipation_minutes": 30.0,
            "current_temp": 18.5,
            "learned_heating_slope": 2.0,
            "confidence_level": 0.8,
            "scheduler_entity": "switch.schedule_1",
        }

    @pytest.mark.asyncio
    async def test_first_call_always_publishes(self):
        data = self._anticipation_data()
        bridge = self._bridge_with_orchestrator(data)
        await bridge._recalculate_and_publish()
        bridge._hass.bus.async_fire.assert_called_once()

    @pytest.mark.asyncio
    async def test_identical_second_call_is_skipped(self):
        data = self._anticipation_data()
        bridge = self._bridge_with_orchestrator(data)
        await bridge._recalculate_and_publish()
        bridge._hass.bus.async_fire.reset_mock()
        await bridge._recalculate_and_publish()
        bridge._hass.bus.async_fire.assert_not_called()

    @pytest.mark.asyncio
    async def test_forced_publish_fires_identical_data_once(self):
        """After a learning reset, sensors must refresh even if the anticipation is unchanged."""
        data = self._anticipation_data()
        bridge = self._bridge_with_orchestrator(data)
        await bridge._recalculate_and_publish()
        bridge._hass.bus.async_fire.reset_mock()

        bridge.request_forced_publish()
        bridge._hass.async_create_task.assert_called_once()
        bridge._hass.async_create_task.call_args.args[0].close()
        await bridge._recalculate_and_publish()
        bridge._hass.bus.async_fire.assert_called_once()

        # The flag is consumed: the next identical event is deduplicated again
        bridge._hass.bus.async_fire.reset_mock()
        await bridge._recalculate_and_publish()
        bridge._hass.bus.async_fire.assert_not_called()

    @pytest.mark.asyncio
    async def test_partial_data_only_fires_once_when_identical(self):
        """With None/partial data, only the first event fires."""
        bridge = self._bridge_with_orchestrator(None)
        await bridge._recalculate_and_publish()
        bridge._hass.bus.async_fire.assert_called_once()
        bridge._hass.bus.async_fire.reset_mock()
        # Second call with same None data → skipped
        await bridge._recalculate_and_publish()
        bridge._hass.bus.async_fire.assert_not_called()

    @pytest.mark.asyncio
    async def test_partial_then_full_data_fires_again(self):
        """After a partial event, the next full-data event must always be published."""
        bridge = self._bridge_with_orchestrator(None)
        await bridge._recalculate_and_publish()

        data = self._anticipation_data()
        bridge._orchestrator.calculate_and_schedule_anticipation = AsyncMock(return_value=data)
        bridge._hass.bus.async_fire.reset_mock()
        await bridge._recalculate_and_publish()
        bridge._hass.bus.async_fire.assert_called_once()

    @pytest.mark.asyncio
    async def test_published_event_never_contains_clear_values_flag(self):
        """The unified event structure must never include ``clear_values``."""
        bridge = self._bridge_with_orchestrator(None)
        await bridge._recalculate_and_publish()
        call_args = bridge._hass.bus.async_fire.call_args
        event_data = call_args[0][1]
        assert "clear_values" not in event_data
        assert event_data["anticipated_start_time"] is None
        assert event_data["next_schedule_time"] is None

    @pytest.mark.asyncio
    async def test_full_data_event_never_contains_clear_values_flag(self):
        """Full-data events must also not contain the legacy ``clear_values`` flag."""
        data = self._anticipation_data()
        bridge = self._bridge_with_orchestrator(data)
        await bridge._recalculate_and_publish()
        call_args = bridge._hass.bus.async_fire.call_args
        event_data = call_args[0][1]
        assert "clear_values" not in event_data


# ===========================================================================
# Integration-style tests (with hass fixture) – regression for bug #81
#
# These tests verify the full event-bridge pipeline including the HA event bus.
# Because our deduplication layer suppresses identical consecutive data, tests
# that previously expected N fires with N identical recalculations now expect
# only the first fire (subsequent identical data is correctly suppressed).
# ===========================================================================


class TestPartialDataPublishing:
    """Regression tests for bug #81: partial data never triggers KeyError."""

    @pytest.mark.asyncio
    @patch("homeassistant.core.EventBus.async_fire")
    async def test_publishes_partial_event_when_no_scheduler(
        self,
        mock_async_fire: Mock,
        hass: HomeAssistant,
        event_bridge: HAEventBridge,
        mock_orchestrator: Mock,
    ) -> None:
        mock_orchestrator.calculate_and_schedule_anticipation.return_value = (
            _partial_anticipation_data()
        )
        event_bridge.setup_listeners()

        hass.states.async_set("switch.bedroom_schedule", "on")
        await hass.async_block_till_done()

        mock_async_fire.assert_called_once()
        event_data = mock_async_fire.call_args[0][1]
        assert event_data["anticipated_start_time"] is None
        assert event_data["next_schedule_time"] is None
        assert event_data["current_temp"] == 18.5
        assert "clear_values" not in event_data

    @pytest.mark.asyncio
    @patch("homeassistant.core.EventBus.async_fire")
    async def test_none_response_publishes_partial_structure(
        self,
        mock_async_fire: Mock,
        hass: HomeAssistant,
        event_bridge: HAEventBridge,
        mock_orchestrator: Mock,
    ) -> None:
        """None from orchestrator must produce unified structure, not crash."""
        mock_orchestrator.calculate_and_schedule_anticipation.return_value = None
        event_bridge.setup_listeners()

        hass.states.async_set("switch.bedroom_schedule", "on")
        await hass.async_block_till_done()

        mock_async_fire.assert_called_once()
        event_data = mock_async_fire.call_args[0][1]
        assert event_data["anticipated_start_time"] is None
        assert event_data["next_schedule_time"] is None
        assert "clear_values" not in event_data

    @pytest.mark.asyncio
    @patch("homeassistant.core.EventBus.async_fire")
    async def test_scheduler_toggle_with_identical_data_fires_once(
        self,
        mock_async_fire: Mock,
        hass: HomeAssistant,
        event_bridge: HAEventBridge,
        mock_orchestrator: Mock,
    ) -> None:
        """Toggling scheduler with unchanged data fires only once (deduplication)."""
        mock_orchestrator.calculate_and_schedule_anticipation.return_value = (
            _partial_anticipation_data()
        )
        event_bridge.setup_listeners()

        for i in range(3):
            hass.states.async_set("switch.bedroom_schedule", "on" if i % 2 == 0 else "off")
            await hass.async_block_till_done()

        # Deduplication: same data → only the first fire passes
        assert mock_async_fire.call_count == 1
        assert "clear_values" not in mock_async_fire.call_args[0][1]


class TestFullDataPublishing:
    """Tests for complete anticipation data publishing."""

    @pytest.mark.asyncio
    @patch("homeassistant.core.EventBus.async_fire")
    async def test_publishes_full_anticipation_event(
        self,
        mock_async_fire: Mock,
        hass: HomeAssistant,
        event_bridge: HAEventBridge,
        mock_orchestrator: Mock,
    ) -> None:
        full_data = _full_anticipation_data()
        mock_orchestrator.calculate_and_schedule_anticipation.return_value = full_data
        event_bridge.setup_listeners()

        hass.states.async_set("switch.bedroom_schedule", "on")
        await hass.async_block_till_done()

        mock_async_fire.assert_called_once()
        event_data = mock_async_fire.call_args[0][1]
        assert event_data["entry_id"] == "test_entry"
        assert (
            event_data["anticipated_start_time"] == full_data["anticipated_start_time"].isoformat()
        )
        assert event_data["next_schedule_time"] == full_data["next_schedule_time"].isoformat()
        assert event_data["next_target_temperature"] == 21.0
        assert "clear_values" not in event_data
        # Issue #64: the fallback-tracking keys are always present, defaulting to
        # "nothing blocked" when the orchestrator did not report a block.
        assert event_data["scheduler_blocked"] is False
        assert event_data["blocked_schedulers"] == []

    @pytest.mark.asyncio
    @patch("homeassistant.core.EventBus.async_fire")
    async def test_publishes_scheduler_blocked_fields_when_reported(
        self,
        mock_async_fire: Mock,
        hass: HomeAssistant,
        event_bridge: HAEventBridge,
        mock_orchestrator: Mock,
    ) -> None:
        """Issue #64: a fully-exhausted cycle's scheduler_blocked/blocked_schedulers
        reach the event payload, not just a successfully-resolved one."""
        partial = _partial_anticipation_data()
        partial["scheduler_blocked"] = True
        partial["blocked_schedulers"] = ["switch.a", "switch.b"]
        mock_orchestrator.calculate_and_schedule_anticipation.return_value = partial
        event_bridge.setup_listeners()

        hass.states.async_set("switch.bedroom_schedule", "on")
        await hass.async_block_till_done()

        event_data = mock_async_fire.call_args[0][1]
        assert event_data["scheduler_blocked"] is True
        assert event_data["blocked_schedulers"] == ["switch.a", "switch.b"]

    @pytest.mark.asyncio
    @patch("homeassistant.core.EventBus.async_fire")
    async def test_alternating_partial_and_full_data(
        self,
        mock_async_fire: Mock,
        hass: HomeAssistant,
        event_bridge: HAEventBridge,
        mock_orchestrator: Mock,
    ) -> None:
        """Switching from partial to full data fires again (meaningful change)."""
        event_bridge.setup_listeners()

        mock_orchestrator.calculate_and_schedule_anticipation.return_value = (
            _partial_anticipation_data()
        )
        hass.states.async_set("switch.bedroom_schedule", "on")
        await hass.async_block_till_done()
        assert mock_async_fire.call_count == 1

        mock_async_fire.reset_mock()

        mock_orchestrator.calculate_and_schedule_anticipation.return_value = (
            _full_anticipation_data()
        )
        hass.states.async_set("switch.bedroom_schedule", "off")
        await hass.async_block_till_done()
        assert mock_async_fire.call_count == 1
        assert "clear_values" not in mock_async_fire.call_args[0][1]


class TestIHPEnabledParameter:
    """Test that ihp_enabled is correctly forwarded to the orchestrator."""

    @pytest.mark.asyncio
    async def test_passes_ihp_disabled(
        self,
        hass: HomeAssistant,
        event_bridge: HAEventBridge,
        mock_orchestrator: Mock,
        get_ihp_enabled_mock: Mock,
    ) -> None:
        get_ihp_enabled_mock.return_value = False
        mock_orchestrator.calculate_and_schedule_anticipation.return_value = (
            _partial_anticipation_data()
        )
        event_bridge.setup_listeners()

        hass.states.async_set("switch.bedroom_schedule", "on")
        await hass.async_block_till_done()

        mock_orchestrator.calculate_and_schedule_anticipation.assert_called_once()
        call_kwargs = mock_orchestrator.calculate_and_schedule_anticipation.call_args[1]
        assert call_kwargs["ihp_enabled"] is False

    @pytest.mark.asyncio
    async def test_passes_ihp_enabled(
        self,
        hass: HomeAssistant,
        event_bridge: HAEventBridge,
        mock_orchestrator: Mock,
        get_ihp_enabled_mock: Mock,
    ) -> None:
        get_ihp_enabled_mock.return_value = True
        mock_orchestrator.calculate_and_schedule_anticipation.return_value = (
            _full_anticipation_data()
        )
        event_bridge.setup_listeners()

        hass.states.async_set("switch.bedroom_schedule", "on")
        await hass.async_block_till_done()

        call_kwargs = mock_orchestrator.calculate_and_schedule_anticipation.call_args[1]
        assert call_kwargs["ihp_enabled"] is True


def _make_weather_state(condition: str, **attributes: float | str) -> Mock:
    """Return a mock weather State whose numbers live in attributes."""
    s = _make_state(condition, attributes)
    s.domain = "weather"
    return s


class TestHasMeaningfulWeatherChange:
    """Weather entities carry their values in attributes, not in the state."""

    def test_cloud_coverage_swing_with_same_condition_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event(
            "weather.home",
            _make_weather_state("cloudy", cloud_coverage=10.0),
            _make_weather_state("cloudy", cloud_coverage=90.0),
        )
        assert bridge._has_meaningful_monitored_change(event) is True

    def test_small_attribute_change_is_not_meaningful(self):
        bridge = _make_bridge()
        event = _make_event(
            "weather.home",
            _make_weather_state("cloudy", temperature=10.0, humidity=60.0),
            _make_weather_state("cloudy", temperature=10.5, humidity=61.0),
        )
        assert bridge._has_meaningful_monitored_change(event) is False

    def test_condition_change_alone_is_not_meaningful(self):
        """IHP does not use the condition string, so it is no reason to recalculate."""
        bridge = _make_bridge()
        event = _make_event(
            "weather.home",
            _make_weather_state("cloudy", temperature=10.0),
            _make_weather_state("sunny", temperature=10.0),
        )
        assert bridge._has_meaningful_monitored_change(event) is False

    def test_temperature_change_alone_is_not_meaningful(self):
        """The prediction does not use the outdoor temperature (#227)."""
        bridge = _make_bridge()
        event = _make_event(
            "weather.home",
            _make_weather_state("cloudy", temperature=10.0, humidity=60.0, cloud_coverage=50.0),
            _make_weather_state("cloudy", temperature=2.0, humidity=60.0, cloud_coverage=50.0),
        )
        assert bridge._has_meaningful_monitored_change(event) is False

    def test_temperature_disappearing_is_not_meaningful(self):
        bridge = _make_bridge()
        event = _make_event(
            "weather.home",
            _make_weather_state("cloudy", temperature=10.0, humidity=60.0),
            _make_weather_state("cloudy", humidity=60.0),
        )
        assert bridge._has_meaningful_monitored_change(event) is False

    def test_attribute_disappearing_is_meaningful(self):
        bridge = _make_bridge()
        event = _make_event(
            "weather.home",
            _make_weather_state("cloudy", humidity=60.0),
            _make_weather_state("cloudy"),
        )
        assert bridge._has_meaningful_monitored_change(event) is True

    def test_non_numeric_attribute_is_ignored(self):
        bridge = _make_bridge()
        event = _make_event(
            "weather.home",
            _make_weather_state("cloudy", humidity="n/a"),
            _make_weather_state("cloudy", humidity="n/b"),
        )
        assert bridge._has_meaningful_monitored_change(event) is False


def _make_humidity_sensor_state(value: float) -> Mock:
    """Return a mock outdoor humidity sensor State."""
    s = _make_state(str(value), {"device_class": "humidity"})
    s.domain = "sensor"
    s.entity_id = "sensor.outdoor_humidity"
    return s


class TestMonitoredDrift:
    """Values are compared to the last one acted on, not to the previous state."""

    def _feed(self, bridge: HAEventBridge, values: list[float]) -> list[bool]:
        states = [_make_humidity_sensor_state(v) for v in values]
        return [
            bridge._has_meaningful_monitored_change(
                _make_event("sensor.outdoor_humidity", old, new)
            )
            for old, new in zip(states, states[1:], strict=False)
        ]

    def test_slow_drift_triggers_once_it_adds_up(self):
        bridge = _make_bridge()
        assert self._feed(bridge, [60.0, 61.0, 62.0, 62.5, 63.0]) == [False, False, False, True]

    def test_reference_moves_after_a_trigger(self):
        bridge = _make_bridge()
        assert self._feed(bridge, [60.0, 63.5, 65.0, 66.5]) == [True, False, True]

    def test_entity_backing_several_fields_is_tracked_once(self):
        """One weather entity for humidity, temperature and cloud gives one listener."""
        bridge = _make_bridge(monitored_entity_ids=["weather.home"] * 3)
        assert bridge._tracked_entities.count("weather.home") == 1


class TestVthermRoomTemperatureTrigger:
    """A thermostat change triggers a recalculation when its room temperature moves (#258)."""

    @staticmethod
    def _triggers(old_attributes: dict, new_attributes: dict) -> bool:
        bridge = _make_bridge()
        bridge._request_recalculate = Mock()  # type: ignore[method-assign]
        event = _make_event(
            "climate.vtherm",
            _make_state("heat", old_attributes),
            _make_state("heat", new_attributes),
        )
        bridge._handle_vtherm_change(event)
        return bridge._request_recalculate.called

    def test_raw_change_with_same_smoothed_does_not_trigger(self):
        old = {"current_temperature": 19.12, "ema_temp": 19.2}
        new = {"current_temperature": 19.33, "ema_temp": 19.2}
        assert self._triggers(old, new) is False

    def test_smoothed_change_with_same_raw_triggers(self):
        old = {"current_temperature": 19.33, "ema_temp": 19.2}
        new = {"current_temperature": 19.33, "ema_temp": 19.25}
        assert self._triggers(old, new) is True

    def test_raw_change_without_smoothed_triggers(self):
        """A thermostat without ema_temp keeps today's behavior."""
        assert self._triggers({"current_temperature": 19.1}, {"current_temperature": 19.3})

    def test_smoothed_appearing_with_another_value_triggers(self):
        """The room temperature each state yields is compared, whatever its source."""
        old = {"current_temperature": 19.1}
        new = {"current_temperature": 19.1, "ema_temp": 19.0}
        assert self._triggers(old, new) is True

    def test_smoothed_appearing_with_same_value_does_not_trigger(self):
        old = {"current_temperature": 19.1}
        new = {"current_temperature": 19.1, "ema_temp": 19.1}
        assert self._triggers(old, new) is False


class TestThermostatSettingTrigger:
    """A change of the thermostat's setting triggers a recalculation (#155)."""

    @staticmethod
    def _feed(old: Mock, new: Mock) -> HAEventBridge:
        bridge = _make_bridge()
        bridge._orchestrator = Mock()  # climate_changed_by_user is not a coroutine
        bridge._request_recalculate = Mock()  # type: ignore[method-assign]
        bridge._handle_vtherm_change(_make_event("climate.vtherm", old, new))
        return bridge

    @staticmethod
    def _state(state: str = "heat", user_id: str | None = None, **attributes) -> Mock:
        result = _make_state(state, {"current_temperature": 19.0, **attributes})
        result.context = Mock(user_id=user_id)
        return result

    @pytest.mark.parametrize(
        ("old", "new"),
        [
            ({"preset_mode": "comfort"}, {"preset_mode": "eco"}),
            ({"temperature": 21.0}, {"temperature": 18.0}),
        ],
    )
    def test_a_new_preset_or_target_triggers(self, old: dict, new: dict) -> None:
        bridge = self._feed(self._state(**old), self._state(**new))

        bridge._request_recalculate.assert_called_once()

    def test_a_new_hvac_mode_triggers(self) -> None:
        bridge = self._feed(self._state("heat"), self._state("off"))

        bridge._request_recalculate.assert_called_once()

    def test_a_change_by_a_user_is_reported(self) -> None:
        bridge = self._feed(
            self._state(preset_mode="comfort"), self._state(preset_mode="eco", user_id="abc")
        )

        bridge._orchestrator.climate_changed_by_user.assert_called_once()

    def test_a_change_without_a_user_is_not_reported_as_theirs(self) -> None:
        bridge = self._feed(self._state(preset_mode="comfort"), self._state(preset_mode="eco"))

        bridge._orchestrator.climate_changed_by_user.assert_not_called()

    def test_an_unchanged_setting_reports_nothing(self) -> None:
        bridge = self._feed(
            self._state(preset_mode="eco"), self._state(preset_mode="eco", user_id="abc")
        )

        bridge._orchestrator.climate_changed_by_user.assert_not_called()
        bridge._request_recalculate.assert_not_called()
