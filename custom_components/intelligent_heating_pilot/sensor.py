"""Sensor platform for Intelligent Heating Pilot."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory, UnitOfTemperature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_ANTICIPATED_START_TIME,
    ATTR_LEARNED_HEATING_SLOPE,
    ATTR_NEXT_SCHEDULE_TIME,
    ATTR_NEXT_TARGET_TEMP,
    CONF_NAME,
    DOMAIN,
    EVENT_COOLING_UPDATED,
    EVENT_DEAD_TIME_UPDATED,
)
from .domain.services.contextual_hour import contextual_hour
from .domain.value_objects.cooling import CoolingReport

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Intelligent Heating Pilot sensors."""
    coordinator = hass.data[DOMAIN][config_entry.entry_id]
    name = config_entry.data.get(CONF_NAME, "Intelligent Heating Pilot")

    sensors = [
        IntelligentHeatingPilotAnticipationTimeSensor(coordinator, config_entry, name),
        IntelligentHeatingPilotNextScheduleSensor(coordinator, config_entry, name),
        # HMS-only display companions
        IntelligentHeatingPilotAnticipationTimeHmsSensor(coordinator, config_entry, name),
        IntelligentHeatingPilotNextScheduleHmsSensor(coordinator, config_entry, name),
        # Metrics - LHS sensors (Global + Contextual)
        IntelligentHeatingPilotGlobalLearnedSlopeSensor(coordinator, config_entry, name),
        IntelligentHeatingPilotContextualLearnedSlopeSensor(coordinator, config_entry, name),
        IntelligentHeatingPilotPredictionConfidenceSensor(
            coordinator, config_entry, name
        ),  # Phase 4: New
        # Dead time learning sensor
        IntelligentHeatingPilotDeadTimeSensor(coordinator, config_entry, name),
        IntelligentHeatingPilotCoolingSensor(coordinator, config_entry, name),
    ]

    async_add_entities(sensors, True)


def _build_device_info(config_entry: ConfigEntry, name: str) -> DeviceInfo:
    """Return the device info shared by every IHP entity of a config entry.

    All entities register the same device identifiers, so they must also agree
    on its name and model or the device registry flips between their values.
    """
    return DeviceInfo(
        identifiers={(DOMAIN, config_entry.entry_id)},
        name=name,
        manufacturer="Intelligent Heating Pilot",
        model="Intelligent Preheating with ML",
    )


class IntelligentHeatingPilotSensorBase(SensorEntity):
    """Base class for Intelligent Heating Pilot sensors."""

    _attr_has_entity_name = True
    # Sensors that apply their own change threshold write state themselves.
    _writes_own_state = False

    def __init__(self, coordinator: Any, config_entry: ConfigEntry, name: str) -> None:
        """Initialize the sensor."""
        self.coordinator = coordinator
        self._config_entry = config_entry
        self._attr_device_info = _build_device_info(config_entry, name)

    async def async_added_to_hass(self) -> None:
        """Register callbacks when entity is added."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(
                f"{DOMAIN}_anticipation_calculated", self._handle_anticipation_event
            )
        )

    @callback
    def _handle_anticipation_event(self, event: Any) -> None:
        """Handle anticipation calculated event."""
        data = event.data or {}
        # Filter events to only those coming from our own config entry
        if data.get("entry_id") != self._config_entry.entry_id:
            return
        old_state = self._state_snapshot()
        self._handle_anticipation_result(data)
        if self._writes_own_state:
            return
        # Only write HA state when the value or an attribute changed, to
        # avoid unnecessary state-machine writes without hiding attribute updates.
        if self._state_snapshot() != old_state:
            self.async_write_ha_state()

    def _state_snapshot(self) -> tuple[Any, dict[str, Any]]:
        """Return the value and attributes as last shown, to detect a change."""
        return self.native_value, dict(self.extra_state_attributes or {})

    def _handle_anticipation_result(self, data: dict) -> None:
        """Handle new anticipation result. Override in subclasses."""
        pass


class IntelligentHeatingPilotAnticipationTimeSensor(IntelligentHeatingPilotSensorBase):
    """Sensor for anticipated start time."""

    _attr_name = "Anticipated Start Time"
    _attr_icon = "mdi:clock-start"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: Any, config_entry: ConfigEntry, name: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, config_entry, name)
        self._attr_unique_id = f"{config_entry.entry_id}_anticipated_start_time"
        self._anticipated_start: datetime | None = None
        self._attributes: dict[str, Any] = {}

    @property
    def native_value(self) -> datetime | None:
        """Return the state of the sensor."""
        return self._anticipated_start

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return True

    @property
    def extra_state_attributes(self) -> dict:
        """Return additional attributes."""
        return self._attributes

    def _handle_anticipation_result(self, data: dict) -> None:
        """Handle new anticipation result."""
        # Clear sensor values when scheduler is disabled or no timeslot is available
        # This sets the sensor to 'unknown' state and clears all attributes
        anticipated_start = data.get(ATTR_ANTICIPATED_START_TIME)
        if anticipated_start is None:
            if self._anticipated_start is not None:
                _LOGGER.info("Anticipated start time cleared (scheduler disabled or no timeslot)")
            self._anticipated_start = None
            # scheduler_blocked/blocked_schedulers must survive here too: this is
            # exactly the branch hit when every configured scheduler was confirmed
            # blocked this cycle (#64) - the household must see it without reading logs.
            self._attributes = {
                "scheduler_blocked": data.get("scheduler_blocked", False),
                "blocked_schedulers": data.get("blocked_schedulers", []),
            }
            return

        if anticipated_start:
            # Event carries ISO string; accept datetime too
            if isinstance(anticipated_start, str):
                # Parse with HA helper to preserve timezone correctly
                parsed = dt_util.parse_datetime(anticipated_start)
                if parsed is None:
                    try:
                        parsed = datetime.fromisoformat(anticipated_start)
                    except ValueError:
                        parsed = None
                self._anticipated_start = parsed
            else:
                self._anticipated_start = anticipated_start
            # Store attributes - keep next_schedule_time as ISO string for proper serialization
            next_sched = data.get(ATTR_NEXT_SCHEDULE_TIME)
            if isinstance(next_sched, str):
                next_sched_attr = next_sched  # Already ISO string
            elif isinstance(next_sched, datetime):
                next_sched_attr = next_sched.isoformat()
            else:
                next_sched_attr = None

            self._attributes = {
                ATTR_NEXT_SCHEDULE_TIME: next_sched_attr,
                ATTR_NEXT_TARGET_TEMP: data.get(ATTR_NEXT_TARGET_TEMP),
                "anticipation_minutes": data.get("anticipation_minutes"),
                "current_temp": data.get("current_temp"),
                "scheduler_entity": data.get("scheduler_entity"),
                ATTR_LEARNED_HEATING_SLOPE: data.get(ATTR_LEARNED_HEATING_SLOPE),
                "confidence_level": data.get("confidence_level"),  # Phase 4: New from domain
                "scheduler_blocked": data.get("scheduler_blocked", False),
                "blocked_schedulers": data.get("blocked_schedulers", []),
            }
            _LOGGER.info(
                "Anticipated start time updated: %s (confidence: %s)",
                self._anticipated_start,
                data.get("confidence_level"),
            )


class IntelligentHeatingPilotAnticipationTimeHmsSensor(IntelligentHeatingPilotSensorBase):
    """Companion sensor showing only HH:MM:SS for anticipated start time."""

    _attr_name = "Anticipated Start Time (HMS)"
    _attr_icon = "mdi:clock-outline"

    def __init__(self, coordinator: Any, config_entry: ConfigEntry, name: str) -> None:
        super().__init__(coordinator, config_entry, name)
        self._attr_unique_id = f"{config_entry.entry_id}_anticipated_start_time_hms"
        self._time_str: str | None = None
        self._attributes: dict[str, Any] = {}

    @property
    def native_value(self) -> str | None:
        return self._time_str

    @property
    def available(self) -> bool:
        return True

    @property
    def extra_state_attributes(self) -> dict:
        return self._attributes

    def _handle_anticipation_result(self, data: dict) -> None:
        # Check if anticipated start time is available
        value = data.get(ATTR_ANTICIPATED_START_TIME)
        if value is None:
            self._time_str = None
            self._attributes = {}
            return

        dt_val: datetime | None = None
        if isinstance(value, str):
            dt_val = dt_util.parse_datetime(value) or None
            if dt_val is None:
                try:
                    dt_val = datetime.fromisoformat(value)
                except ValueError:
                    dt_val = None
        elif isinstance(value, datetime):
            dt_val = value
        if dt_val is not None:
            # Ensure local timezone and format HH:MM:SS
            local_dt = dt_util.as_local(dt_val)
            self._time_str = local_dt.strftime("%H:%M:%S")
            # Provide raw timestamp as attribute for completeness
            self._attributes = {
                "timestamp": local_dt.isoformat(),
            }


class IntelligentHeatingPilotGlobalLearnedSlopeSensor(IntelligentHeatingPilotSensorBase):
    """Sensor for global learned heating slope (LHS)."""

    _attr_name = "Global Learned Heating Slope"
    _writes_own_state = True
    _attr_native_unit_of_measurement = "°C/h"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:chart-line"

    def __init__(self, coordinator: Any, config_entry: ConfigEntry, name: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, config_entry, name)
        self._attr_unique_id = f"{config_entry.entry_id}_global_learned_heating_slope"
        # Tracks the last value written to HA state for threshold comparison.
        self._last_lhs_displayed: float | None = None

    @property
    def native_value(self) -> float | None:
        """Return the global LHS from coordinator cache."""
        value = self.coordinator.get_learned_heating_slope()
        # Round to 2 decimal places for cleaner display
        return round(value, 2) if value is not None else None

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return True

    @property
    def extra_state_attributes(self) -> dict:
        """Return additional attributes."""
        return {
            "description": "Average heating slope across all extracted cycles",
        }

    def _handle_anticipation_result(self, data: dict) -> None:
        """Refresh state only when global LHS changed by >= 0.1 °C/h.

        The coordinator is updated before this event fires, so we compare the
        current native_value against the last value written to HA state.
        Availability transitions (None ↔ value) always trigger a state write.
        """
        current = self.native_value
        prev = self._last_lhs_displayed
        if (prev is None) != (current is None) or (
            prev is not None and current is not None and abs(current - prev) >= 0.1
        ):
            self._last_lhs_displayed = current
            self.async_write_ha_state()


class IntelligentHeatingPilotContextualLearnedSlopeSensor(IntelligentHeatingPilotSensorBase):
    """Sensor for contextual learned heating slope (for current hour)."""

    _attr_name = "Contextual Learned Heating Slope"
    _writes_own_state = True
    _attr_native_unit_of_measurement = "°C/h"

    _attr_icon = "mdi:chart-line"

    def __init__(self, coordinator: Any, config_entry: ConfigEntry, name: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, config_entry, name)
        self._attr_unique_id = f"{config_entry.entry_id}_contextual_learned_heating_slope"
        self._next_schedule_time: datetime | None = None
        # Tracks the last value written to HA state for threshold comparison.
        self._last_contextual_lhs_displayed: float | None = None

    @property
    def _scheduled_hour(self) -> int | None:
        """Return the contextual hour of the next slot, or None without a valid slot.

        It is the hour nearest to the slot, whose learned slope the anticipation
        uses (#214).
        """
        if not self._next_schedule_time:
            return None
        try:
            return contextual_hour(self._next_schedule_time)
        except AttributeError:
            return None

    @property
    def native_value(self) -> float | None:
        """Return the contextual LHS for next scheduled event hour."""
        # Without a next schedule time, there is no contextual LHS to show
        schedule_hour = self._scheduled_hour
        if schedule_hour is None:
            return None

        # Try to get contextual LHS from coordinator cache for scheduled hour
        contextual_lhs = self.coordinator.get_contextual_learned_heating_slope(schedule_hour)

        # None means no learned value for this hour: the sensor shows unknown
        if contextual_lhs is None:
            return None

        # Round to 2 decimal places for cleaner display and return as float
        return float(round(contextual_lhs, 2))

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return True

    @property
    def extra_state_attributes(self) -> dict:
        """Return additional attributes."""
        if not self._next_schedule_time:
            return {
                "description": "Average heating slope for scheduled event hour (no event scheduled)",
                "scheduled_hour": "–",
            }

        scheduled_hour = self._scheduled_hour
        if scheduled_hour is None:
            return {
                "description": "Average heating slope for scheduled event hour (parse error)",
                "scheduled_hour": "–",
            }

        return {
            "description": "Average heating slope for scheduled event hour",
            "scheduled_hour": f"{scheduled_hour:02d}:00",
        }

    def _handle_anticipation_result(self, data: dict) -> None:
        """Refresh state only when contextual LHS changed by >= 0.1 °C/h.

        Captures the current schedule hour BEFORE updating _next_schedule_time so
        we can detect a context change (different scheduled hour) and always write
        state when the LHS context changes, regardless of the value delta.
        Availability transitions (None ↔ value) always trigger a state write.
        """
        old_schedule_hour = self._scheduled_hour

        # Update next_schedule_time from event
        next_schedule = data.get(ATTR_NEXT_SCHEDULE_TIME)
        if next_schedule is None:
            self._next_schedule_time = None
        else:
            # Event carries ISO string; accept datetime too
            if isinstance(next_schedule, str):
                parsed = dt_util.parse_datetime(next_schedule)
                if parsed is None:
                    try:
                        parsed = datetime.fromisoformat(next_schedule)
                    except ValueError:
                        parsed = None
                self._next_schedule_time = parsed
            else:
                self._next_schedule_time = next_schedule

        new_schedule_hour = self._scheduled_hour
        schedule_context_changed = old_schedule_hour != new_schedule_hour

        new_value = self.native_value
        prev = self._last_contextual_lhs_displayed
        if (
            schedule_context_changed
            or (prev is None) != (new_value is None)
            or (prev is not None and new_value is not None and abs(new_value - prev) >= 0.1)
        ):
            self._last_contextual_lhs_displayed = new_value
            self.async_write_ha_state()


class IntelligentHeatingPilotNextScheduleSensor(IntelligentHeatingPilotSensorBase):
    """Sensor for next schedule time."""

    _attr_name = "Next Schedule Time"
    _attr_icon = "mdi:calendar-clock"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: Any, config_entry: ConfigEntry, name: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, config_entry, name)
        self._attr_unique_id = f"{config_entry.entry_id}_next_schedule_time"
        self._next_schedule: datetime | None = None
        self._attributes: dict[str, Any] = {}

    @property
    def native_value(self) -> datetime | None:
        """Return the state of the sensor."""
        return self._next_schedule

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return True

    @property
    def extra_state_attributes(self) -> dict:
        """Return additional attributes."""
        return self._attributes

    def _handle_anticipation_result(self, data: dict) -> None:
        """Handle new anticipation result."""
        # Check if scheduler is disabled or no timeslot is available
        next_schedule = data.get(ATTR_NEXT_SCHEDULE_TIME)
        if next_schedule is None:
            if self._next_schedule is not None:
                _LOGGER.info("Next schedule time cleared (scheduler disabled or no timeslot)")
            self._next_schedule = None
            self._attributes = {}
            return

        if next_schedule:
            # Event carries ISO string; accept datetime too
            if isinstance(next_schedule, str):
                # Parse with HA helper to preserve timezone correctly
                parsed = dt_util.parse_datetime(next_schedule)
                if parsed is None:
                    try:
                        parsed = datetime.fromisoformat(next_schedule)
                    except ValueError:
                        parsed = None
                self._next_schedule = parsed
            else:
                self._next_schedule = next_schedule
            self._attributes = {
                ATTR_NEXT_TARGET_TEMP: data.get(ATTR_NEXT_TARGET_TEMP),
                "scheduler_entity": data.get("scheduler_entity"),
            }
            _LOGGER.debug("Next schedule time updated: %s", self._next_schedule)


class IntelligentHeatingPilotNextScheduleHmsSensor(IntelligentHeatingPilotSensorBase):
    """Companion sensor showing only HH:MM:SS for next schedule time."""

    _attr_name = "Next Schedule Time (HMS)"
    _attr_icon = "mdi:clock-time-three-outline"

    def __init__(self, coordinator: Any, config_entry: ConfigEntry, name: str) -> None:
        super().__init__(coordinator, config_entry, name)
        self._attr_unique_id = f"{config_entry.entry_id}_next_schedule_time_hms"
        self._time_str: str | None = None
        self._attributes: dict[str, Any] = {}

    @property
    def native_value(self) -> str | None:
        return self._time_str

    @property
    def available(self) -> bool:
        return True

    @property
    def extra_state_attributes(self) -> dict:
        return self._attributes

    def _handle_anticipation_result(self, data: dict) -> None:
        # Clear when no next schedule time is available
        value = data.get(ATTR_NEXT_SCHEDULE_TIME)
        if value is None:
            self._time_str = None
            self._attributes = {}
            return

        dt_val: datetime | None = None
        if isinstance(value, str):
            dt_val = dt_util.parse_datetime(value) or None
            if dt_val is None:
                try:
                    dt_val = datetime.fromisoformat(value)
                except ValueError:
                    dt_val = None
        elif isinstance(value, datetime):
            dt_val = value
        if dt_val is not None:
            local_dt = dt_util.as_local(dt_val)
            self._time_str = local_dt.strftime("%H:%M:%S")
            self._attributes = {
                "timestamp": local_dt.isoformat(),
            }


class IntelligentHeatingPilotPredictionConfidenceSensor(IntelligentHeatingPilotSensorBase):
    """Sensor for the prediction confidence.

    How often the preheats IHP drove got the room to its target on time (#301), weighted
    towards recent ones; unknown until one is measured. The attributes give the arrival
    errors, so a user can tell a systematic bias from an odd morning.
    """

    _attr_name = "Prediction Confidence"
    _attr_icon = "mdi:percent"
    _attr_native_unit_of_measurement = "%"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: Any, config_entry: ConfigEntry, name: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, config_entry, name)
        self._attr_unique_id = f"{config_entry.entry_id}_prediction_confidence"
        self._confidence: float | None = None
        self._attributes: dict[str, Any] = {}

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor as percentage (0-100)."""
        if self._confidence is not None:
            return round(self._confidence * 100, 1)
        return None

    @property
    def available(self) -> bool:
        """Return True if entity is available."""
        return True

    @property
    def extra_state_attributes(self) -> dict:
        """Return additional attributes."""
        return self._attributes

    def _handle_anticipation_result(self, data: dict) -> None:
        """Handle new anticipation result: the confidence and its arrival statistics."""
        statistics = data.get("prediction_confidence") or {}
        self._attributes = {
            **statistics,
            ATTR_LEARNED_HEATING_SLOPE: data.get(ATTR_LEARNED_HEATING_SLOPE),
            "anticipation_minutes": data.get("anticipation_minutes"),
        }
        confidence = data.get("confidence_level")
        if confidence is None:
            if self._confidence is not None:
                _LOGGER.info("Prediction confidence unknown: no measured preheat")
            self._confidence = None
            return

        confidence_value = float(confidence)
        if confidence_value > 1.0:
            confidence_value = confidence_value / 100.0
        if confidence_value != self._confidence:
            _LOGGER.info(
                "Prediction confidence updated: %.1f%% over %s measured preheats",
                confidence_value * 100,
                statistics.get("preheats_count"),
            )
        self._confidence = confidence_value


class IntelligentHeatingPilotDeadTimeSensor(SensorEntity):
    """Sensor for displaying learned dead time value.

    Shows the dead time calculated from heating cycles.
    Dead time is the delay between heating start and first measurable temperature rise (in minutes).
    """

    _attr_name = "Dead Time"
    _attr_icon = "mdi:timer-sand"
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_native_unit_of_measurement = "min"
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: Any,
        config_entry: ConfigEntry,
        name: str,
    ) -> None:
        """Initialize the sensor."""
        self._coordinator = coordinator
        self._config_entry = config_entry
        self._attr_unique_id = f"{config_entry.entry_id}_dead_time"

        self._attr_device_info = _build_device_info(config_entry, name)

        self._dead_time: float | None = None

    @property
    def native_value(self) -> float | None:
        """Return the current dead time value in minutes."""
        return self._dead_time

    @property
    def available(self) -> bool:
        """Return True if sensor is available."""
        return True

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return additional attributes."""
        return {
            "auto_learning": self._coordinator.is_auto_learning_enabled(),
        }

    async def async_added_to_hass(self) -> None:
        """When entity is added to Home Assistant."""
        await super().async_added_to_hass()

        await self._async_refresh_dead_time()

        @callback
        def handle_dead_time_updated(event) -> None:
            """Handle dead time update events."""
            data = event.data or {}
            if data.get("entry_id") != self._config_entry.entry_id:
                return
            if self.hass is None:
                return
            self.hass.async_create_task(self._async_refresh_dead_time())

        if self.hass is not None:
            self.async_on_remove(
                self.hass.bus.async_listen(EVENT_DEAD_TIME_UPDATED, handle_dead_time_updated)
            )

    async def _async_refresh_dead_time(self) -> None:
        """Refresh effective dead time from coordinator."""
        dead_time = await self._coordinator.get_effective_dead_time()
        self._dead_time = dead_time if dead_time is not None else None
        if self.hass is not None:
            self.async_write_ha_state()


class IntelligentHeatingPilotCoolingSensor(SensorEntity):
    """°C the room loses in the first hour after its heater stops (#332).

    Given for the indoor-outdoor gap the room usually has at night, so it moves when the room is
    better known and not with the weather of the day.
    """

    _attr_name = "Temperature Lost in One Hour"
    _attr_icon = "mdi:thermometer-minus"
    # No device class: Home Assistant would convert a difference like a temperature
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_suggested_display_precision = 1
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator: Any, config_entry: ConfigEntry, name: str) -> None:
        """Initialize the sensor."""
        self._coordinator = coordinator
        self._config_entry = config_entry
        self._attr_unique_id = f"{config_entry.entry_id}_cooling"
        self._attr_device_info = _build_device_info(config_entry, name)

    @property
    def native_value(self) -> float | None:
        """Return the °C lost, None until enough nights were learned."""
        report: CoolingReport | None = self._coordinator.cooling_report
        if report is None or report.lost_in_display_time is None:
            return None
        return round(report.lost_in_display_time, 2)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return how far the learning went and the °C lost at the other durations."""
        report: CoolingReport | None = self._coordinator.cooling_report
        if report is None:
            return {}
        model = report.model
        return {
            "status": report.status.value,
            "segments_count": report.segments_count,
            "temperature_lost": {
                f"{minutes / 60:g} h": round(lost, 2) for minutes, lost in report.lost_by_minutes
            },
            "usual_gap": round(model.usual_gap, 1) if model and model.usual_gap else None,
            "outdoor_source": model.uses_outdoor if model else None,
            "window_source": self._coordinator.get_window_sensor(),
            "speed_hours": round(model.speed_hours, 1) if model and model.speed_hours else None,
            "shape": model.shape if model else None,
        }

    async def async_added_to_hass(self) -> None:
        """Write the state again each time the cooling model changes."""
        await super().async_added_to_hass()

        @callback
        def handle_cooling_updated(event: Any) -> None:
            if (event.data or {}).get("entry_id") == self._config_entry.entry_id:
                self.async_write_ha_state()

        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_COOLING_UPDATED, handle_cooling_updated)
        )
