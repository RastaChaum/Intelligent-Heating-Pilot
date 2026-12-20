"""How to read a recorded heating state: mode, action and disturbance presets.

Shared by the cycle extraction and the rise identification (#351), so both read the climate
history the same way.
"""

from __future__ import annotations

from ..constants import DISTURBANCE_PRESETS, LOAD_SHEDDING_PRESET
from ..value_objects.historical_data import HistoricalMeasurement

HEATING_MODES = frozenset({"heat", "heat_cool", "auto"})
HEATING_ACTIONS = frozenset({"heating", "preheating"})
# States of non-climate entities (switch, binary sensor) that mean on
_ON_STATES = frozenset({"on", "true", "1"})
_HEATING_STATES = _ON_STATES | {"heat", "heating"}


def preset_of(measurement: HistoricalMeasurement) -> str | None:
    """Recorded preset of a heating state record, lower-cased, if it has one."""
    preset = (measurement.attributes or {}).get("preset_mode")
    return preset.lower() if isinstance(preset, str) else None


def has_disturbance_preset(measurement: HistoricalMeasurement) -> bool:
    """Whether a heating state record carries a preset VTherm sets when disturbed."""
    return preset_of(measurement) in DISTURBANCE_PRESETS


def is_load_shedding(measurement: HistoricalMeasurement) -> bool:
    """Whether VTherm was shedding its load: it records the power preset meanwhile."""
    return preset_of(measurement) == LOAD_SHEDDING_PRESET


def is_mode_on(measurement: HistoricalMeasurement) -> bool:
    """Whether the record has a heating ``hvac_mode``, i.e. heating is allowed.

    Falls back to the truthiness of the state for non-climate entities.
    """
    hvac_mode = (measurement.attributes or {}).get("hvac_mode")
    if hvac_mode:
        return isinstance(hvac_mode, str) and hvac_mode.lower() in HEATING_MODES
    return _state_in(measurement, _ON_STATES)


def is_heating_active(measurement: HistoricalMeasurement) -> bool:
    """Whether the record says the thermostat is heating right now.

    Prefers ``hvac_action``; falls back to the state for non-climate entities (binary sensor,
    switch) or records without attributes.
    """
    hvac_action = (measurement.attributes or {}).get("hvac_action")
    if isinstance(hvac_action, str) and hvac_action.lower() in HEATING_ACTIONS:
        return True
    return _state_in(measurement, _HEATING_STATES)


def _state_in(measurement: HistoricalMeasurement, states: frozenset[str]) -> bool:
    """Whether the record's state is one of the given states, or truthy if not a string."""
    if isinstance(measurement.value, str):
        return measurement.value.lower() in states
    return bool(measurement.value)
