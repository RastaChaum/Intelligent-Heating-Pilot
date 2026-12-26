"""WebSocket API of Intelligent Heating Pilot (#329).

Read what an IHP instance learned and from which cycles, change which cycles are learned
from, and compare the cycle detection modes on any period of the recorder (#351). The
Lovelace card is its first client; any custom dashboard can use it too.

The handlers only translate: they find the instance, call its use case and turn the result
into JSON. Changing what is learned from requires an administrator.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Coroutine
from datetime import datetime
from functools import wraps
from typing import TYPE_CHECKING, Any

import voluptuous as vol
from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from ..application.use_cases.update_cache_data_use_case import LearningResetError
from ..const import DOMAIN
from ..domain.services.cycle_exclusion_policy import exclusion_key
from ..domain.value_objects.cycle_detection_mode import CycleDetectionMode
from ..domain.value_objects.heating import HeatingCycle
from ..domain.value_objects.preheat_arrival import PredictionConfidence, PreheatOutcome
from ..domain.value_objects.preheat_record import PreheatRecord
from ..domain.value_objects.relearn_scope import RelearnScope
from .adapters.central_entry import is_central_entry
from .recorder_queue import oldest_recorded_time

if TYPE_CHECKING:
    from ..application.use_cases import (
        CycleInsight,
        CyclesInsight,
        DetectionComparison,
        DetectionSummary,
        HourSlopeInsight,
        SlopesInsight,
    )
    from ..heating_application import HeatingApplication

_LOGGER = logging.getLogger(__name__)

COMMAND_PREFIX = f"{DOMAIN}/"
ENTRY_ID = "entry_id"

# Sensor and switch of an instance, by the suffix of their unique id
INSTANCE_ENTITIES: dict[str, tuple[str, str]] = {
    "anticipated_start_time": ("sensor", "anticipated_start_time"),
    "next_schedule_time": ("sensor", "next_schedule_time"),
    "global_slope": ("sensor", "global_learned_heating_slope"),
    "contextual_slope": ("sensor", "contextual_learned_heating_slope"),
    "confidence": ("sensor", "prediction_confidence"),
    "dead_time": ("sensor", "dead_time"),
    "enabled_switch": ("switch", "preheating_enabled"),
}

# Home Assistant 2026.3+ aliases voluptuous to probatio at runtime, but its type hints name
# probatio: the schemas are typed loosely so mypy accepts them (as in services.py).
INSTANCES_SCHEMA: dict[Any, Any] = {vol.Required("type"): f"{COMMAND_PREFIX}instances"}
SET_EXCLUDED_SCHEMA: dict[Any, Any] = {
    vol.Required("type"): f"{COMMAND_PREFIX}cycles/set_excluded",
    vol.Required(ENTRY_ID): str,
    vol.Required("start_times"): vol.All(cv.ensure_list, [cv.datetime]),
    vol.Required("excluded"): bool,
}
INCLUDE_SCHEMA: dict[Any, Any] = {
    vol.Required("type"): f"{COMMAND_PREFIX}cycles/include",
    vol.Required(ENTRY_ID): str,
    vol.Required("start_times"): vol.All(cv.ensure_list, [cv.datetime]),
}
DETECT_SCHEMA: dict[Any, Any] = {
    vol.Required("type"): f"{COMMAND_PREFIX}cycles/detect",
    vol.Required(ENTRY_ID): str,
    vol.Required("start_time"): cv.datetime,
    vol.Required("end_time"): cv.datetime,
    vol.Required("mode"): vol.In([mode.value for mode in CycleDetectionMode]),
}
SET_LEARNING_MODE_SCHEMA: dict[Any, Any] = {
    vol.Required("type"): f"{COMMAND_PREFIX}cycles/set_learning_mode",
    vol.Required(ENTRY_ID): str,
    vol.Required("mode"): vol.In([mode.value for mode in CycleDetectionMode]),
}

RELEARN_SCHEMA: dict[Any, Any] = {
    vol.Required("type"): f"{COMMAND_PREFIX}cycles/relearn",
    vol.Required(ENTRY_ID): str,
    vol.Optional("forget", default=False): bool,
}


def _entry_schema(command: str) -> dict[Any, Any]:
    """Schema of a command that targets one IHP device."""
    return {vol.Required("type"): f"{COMMAND_PREFIX}{command}", vol.Required(ENTRY_ID): str}


@callback
def async_register_websocket_api(hass: HomeAssistant) -> None:
    """Register the WebSocket commands once for the integration.

    Args:
        hass: Home Assistant instance.
    """
    for command in (
        ws_list_instances,
        ws_get_cycles,
        ws_get_slopes,
        ws_get_preheats,
        ws_set_cycles_excluded,
        ws_include_cycles,
        ws_exclude_outdated_cycles,
        ws_detect_cycles,
        ws_set_learning_mode,
        ws_relearn,
    ):
        websocket_api.async_register_command(hass, command)


def _coordinator(hass: HomeAssistant, entry_id: str) -> HeatingApplication | None:
    """Return the loaded coordinator of an IHP device entry, or None."""
    from ..heating_application import HeatingApplication

    coordinator = hass.data.get(DOMAIN, {}).get(entry_id)
    return coordinator if isinstance(coordinator, HeatingApplication) else None


def _with_coordinator(
    handler: Callable[
        [HomeAssistant, websocket_api.ActiveConnection, dict[str, Any], HeatingApplication],
        Coroutine[Any, Any, None],
    ],
) -> Callable[[HomeAssistant, websocket_api.ActiveConnection, dict[str, Any]], Any]:
    """Resolve the instance a command targets, or answer ``not_found``."""

    @wraps(handler)
    async def wrapper(
        hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
    ) -> None:
        coordinator = _coordinator(hass, msg[ENTRY_ID])
        if coordinator is None or coordinator.learning_insights is None:
            connection.send_error(
                msg["id"],
                websocket_api.ERR_NOT_FOUND,
                f"No loaded Intelligent Heating Pilot device with entry id {msg[ENTRY_ID]}",
            )
            return
        await handler(hass, connection, msg, coordinator)

    return wrapper


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


@websocket_api.websocket_command(INSTANCES_SCHEMA)
@callback
def ws_list_instances(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """List the IHP devices, loaded or not, with the entities of each."""
    registry = er.async_get(hass)
    instances = []
    for entry in hass.config_entries.async_entries(DOMAIN):
        if is_central_entry(entry):
            continue
        coordinator = _coordinator(hass, entry.entry_id)
        instances.append(
            {
                "entry_id": entry.entry_id,
                "name": entry.title,
                "loaded": coordinator is not None,
                "climate_entity": coordinator.get_climate_entity() if coordinator else None,
                "scheduler_entities": coordinator.get_scheduler_entities() if coordinator else [],
                "enabled": coordinator.is_ihp_enabled() if coordinator else None,
                "entities": _instance_entities(registry, entry.entry_id),
                "detection": _detection_modes(coordinator),
            }
        )
    connection.send_result(msg["id"], {"instances": instances})


@websocket_api.websocket_command(_entry_schema("cycles"))
@websocket_api.async_response
@_with_coordinator
async def ws_get_cycles(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coordinator: HeatingApplication,
) -> None:
    """Return every stored cycle of an instance with its learning verdict."""
    assert coordinator.learning_insights is not None  # checked by _with_coordinator
    insight = await coordinator.learning_insights.get_cycles()
    history_start = oldest_recorded_time(hass)
    connection.send_result(
        msg["id"],
        {
            **serialize_cycles(insight),
            "history_start": history_start.isoformat() if history_start else None,
        },
    )


@websocket_api.websocket_command(_entry_schema("slopes"))
@websocket_api.async_response
@_with_coordinator
async def ws_get_slopes(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coordinator: HeatingApplication,
) -> None:
    """Return the global slope and the learned slope of each hour."""
    assert coordinator.learning_insights is not None
    insight = await coordinator.learning_insights.get_slopes()
    connection.send_result(msg["id"], serialize_slopes(insight))


@websocket_api.websocket_command(_entry_schema("preheats"))
@websocket_api.async_response
@_with_coordinator
async def ws_get_preheats(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coordinator: HeatingApplication,
) -> None:
    """Return the preheat IHP is driving, if any, and the arrivals of past ones (#301)."""
    insights = coordinator.learning_insights
    assert insights is not None
    records = await insights.get_preheat_records()
    outcomes = await insights.get_preheat_outcomes()
    confidence = await insights.get_prediction_confidence()
    by_mode = await insights.get_confidence_by_mode()
    connection.send_result(
        msg["id"],
        {
            "preheats": [serialize_preheat(r) for r in records],
            "outcomes": [serialize_outcome(o) for o in outcomes],
            "confidence": serialize_confidence(confidence),
            "confidence_by_mode": {
                mode.value: serialize_confidence(value) for mode, value in by_mode.items()
            },
        },
    )


@websocket_api.websocket_command(SET_EXCLUDED_SCHEMA)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator
async def ws_set_cycles_excluded(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coordinator: HeatingApplication,
) -> None:
    """Exclude cycles from learning, or learn from them again, then relearn."""
    assert coordinator.cycle_exclusions is not None
    start_times = [dt_util.as_utc(start_time) for start_time in msg["start_times"]]
    changed = await coordinator.cycle_exclusions.set_excluded(start_times, msg["excluded"])
    connection.send_result(msg["id"], {"changed": changed})


@websocket_api.websocket_command(INCLUDE_SCHEMA)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator
async def ws_include_cycles(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coordinator: HeatingApplication,
) -> None:
    """Learn from cycles that are left out, then relearn (#310)."""
    assert coordinator.cycle_exclusions is not None
    start_times = [dt_util.as_utc(start_time) for start_time in msg["start_times"]]
    changed = await coordinator.cycle_exclusions.include(start_times)
    connection.send_result(msg["id"], {"changed": changed})


@websocket_api.websocket_command(_entry_schema("cycles/exclude_outdated"))
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator
async def ws_exclude_outdated_cycles(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coordinator: HeatingApplication,
) -> None:
    """Exclude every cycle stored in an older format, then relearn."""
    assert coordinator.cycle_exclusions is not None
    excluded = await coordinator.cycle_exclusions.exclude_outdated()
    connection.send_result(msg["id"], {"excluded": excluded})


@websocket_api.websocket_command(DETECT_SCHEMA)
@websocket_api.async_response
@_with_coordinator
async def ws_detect_cycles(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coordinator: HeatingApplication,
) -> None:
    """Detect the cycles of a period with every mode, read live from the recorder (#351)."""
    detection = coordinator.cycle_detection
    if detection is None:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, "Cycle detection not loaded")
        return
    try:
        comparison = await detection.compare(
            dt_util.as_utc(msg["start_time"]),
            dt_util.as_utc(msg["end_time"]),
            CycleDetectionMode(msg["mode"]),
        )
    except ValueError as err:
        connection.send_error(msg["id"], websocket_api.ERR_INVALID_FORMAT, str(err))
        return
    connection.send_result(msg["id"], serialize_comparison(comparison))


@websocket_api.websocket_command(SET_LEARNING_MODE_SCHEMA)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator
async def ws_set_learning_mode(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coordinator: HeatingApplication,
) -> None:
    """Learn from another cycle detection mode, relearning from the recorder (#351)."""
    try:
        changed = await coordinator.async_set_learning_mode(CycleDetectionMode(msg["mode"]))
    except (RuntimeError, ValueError) as err:
        connection.send_error(msg["id"], websocket_api.ERR_NOT_FOUND, str(err))
        return
    connection.send_result(
        msg["id"], {"changed": changed, "learning_mode": coordinator.learning_mode.value}
    )


@websocket_api.websocket_command(RELEARN_SCHEMA)
@websocket_api.require_admin
@websocket_api.async_response
@_with_coordinator
async def ws_relearn(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
    coordinator: HeatingApplication,
) -> None:
    """Learn again from the recorder, keeping or forgetting what it no longer has (#352)."""
    scope = RelearnScope.EVERYTHING if msg["forget"] else RelearnScope.HISTORY
    try:
        await coordinator.async_relearn(scope)
    except LearningResetError as err:
        connection.send_error(msg["id"], websocket_api.ERR_HOME_ASSISTANT_ERROR, str(err))
        return
    connection.send_result(msg["id"], {"forgotten": msg["forget"]})


# ---------------------------------------------------------------------------
# JSON translation
# ---------------------------------------------------------------------------


def _instance_entities(registry: er.EntityRegistry, entry_id: str) -> dict[str, str | None]:
    """Return the entity id of each sensor and switch of an instance."""
    return {
        key: registry.async_get_entity_id(platform, DOMAIN, f"{entry_id}_{suffix}")
        for key, (platform, suffix) in INSTANCE_ENTITIES.items()
    }


def _detection_modes(coordinator: HeatingApplication | None) -> dict[str, Any] | None:
    """The detection modes a loaded instance can compare, and the one it learns from."""
    detection = coordinator.cycle_detection if coordinator else None
    if detection is None:
        return None
    return {
        "modes": [mode.value for mode in detection.modes],
        "learning_mode": detection.learning_mode.value,
    }


def _iso(moment: datetime | None) -> str | None:
    """Return an aware ISO string; naive datetimes from the recorder are UTC."""
    return exclusion_key(moment).isoformat() if moment is not None else None


def _rounded(value: float | None, digits: int = 3) -> float | None:
    return round(value, digits) if value is not None else None


def serialize_cycles(insight: CyclesInsight) -> dict[str, Any]:
    """Translate the cycles of an instance into JSON."""
    from ..domain.services.learning_cycle_filter import CycleLearningVerdict

    return {
        "retention_days": insight.retention_days,
        "warming_limit": _rounded(insight.warming_limit_per_hour),
        "cycles": [serialize_cycle(cycle) for cycle in insight.cycles],
        "summary": {
            "total": len(insight.cycles),
            "used": insight.count(CycleLearningVerdict.USED),
            "excluded": insight.count(CycleLearningVerdict.EXCLUDED),
            "regulation": insight.count(CycleLearningVerdict.REGULATION),
            "outdated": insight.outdated_count,
        },
    }


def serialize_comparison(comparison: DetectionComparison) -> dict[str, Any]:
    """Translate the cycles a mode detects on a period, and every mode's summary, into JSON.

    The cycles and their summary have the shape of the ``cycles`` command, so the card lists
    them the same way.
    """
    from ..domain.services.learning_cycle_filter import CycleLearningVerdict

    cycles = comparison.cycles
    return {
        "mode": comparison.mode.value,
        "learning_mode": comparison.learning_mode.value,
        "start_time": _iso(comparison.start_time),
        "end_time": _iso(comparison.end_time),
        "cycles": [serialize_cycle(cycle) for cycle in cycles],
        "summary": {
            "total": len(cycles),
            "used": sum(c.verdict is CycleLearningVerdict.USED for c in cycles),
            "excluded": sum(c.verdict is CycleLearningVerdict.EXCLUDED for c in cycles),
            "regulation": sum(c.verdict is CycleLearningVerdict.REGULATION for c in cycles),
            "outdated": 0,
        },
        "summaries": [serialize_summary(summary) for summary in comparison.summaries],
    }


def serialize_summary(summary: DetectionSummary) -> dict[str, Any]:
    """Translate what one mode detects on a period into JSON."""
    return {
        "mode": summary.mode.value,
        "total": summary.total,
        "used": summary.used,
        "median_slope": _rounded(summary.median_slope),
        "median_dead_time_minutes": _rounded(summary.median_dead_time_minutes, 1),
        "reasons": summary.reasons,
    }


def serialize_cycle(insight: CycleInsight) -> dict[str, Any]:
    """Translate one cycle and what learning makes of it into JSON."""
    from ..domain.services.learning_cycle_filter import automatic_verdict, can_be_included

    cycle = insight.cycle
    return {
        "id": _iso(cycle.start_time),
        **_cycle_values(cycle),
        "contextual_hour": insight.contextual_hour,
        "learning": {
            "used": insight.verdict.value == "used",
            "reason": insight.verdict.value,
            "can_be_included": can_be_included(cycle),
        },
        "kept_despite": automatic_verdict(cycle).value if cycle.kept else None,
        "excluded": cycle.excluded,
        "exclusion_reason": insight.exclusion_reason.value if insight.exclusion_reason else None,
        "outdated_format": insight.outdated_format,
        "missing_information": list(insight.missing_information),
    }


def _cycle_values(cycle: HeatingCycle) -> dict[str, Any]:
    """Return the stored and derived values of a cycle."""
    return {
        "start_time": _iso(cycle.start_time),
        "end_time": _iso(cycle.end_time),
        "duration_minutes": _rounded(cycle.duration_minutes, 1),
        "start_temp": cycle.start_temp,
        "end_temp": cycle.end_temp,
        "target_temp": cycle.target_temp,
        "temp_delta": _rounded(cycle.temp_delta, 2),
        "heating_slope": _rounded(cycle.avg_heating_slope),
        "dead_time_minutes": _rounded(cycle.dead_time_cycle_minutes, 1),
        "dead_time_end_temp": cycle.dead_time_end_temp,
        "avg_outdoor_temp": _rounded(cycle.avg_outdoor_temp, 1),
        "disturbed": cycle.disturbed,
        "heating_phase_observed": cycle.heating_phase_observed,
        "scheduled_slot_time": _iso(cycle.scheduled_slot_time),
        "plateau_start_time": _iso(cycle.plateau_start_time),
        "plateau_start_temp": cycle.plateau_start_temp,
        "heating_phase_start": _iso(cycle.heating_phase_start_time),
        "heating_phase_start_temp": _rounded(cycle.heating_phase_start_temp, 2),
        "heating_phase_end": _iso(cycle.heating_phase_end_time),
        "heating_phase_end_temp": _rounded(cycle.heating_phase_end_temp, 2),
        "warming_peak": _rounded(cycle.warming_peak.per_hour) if cycle.warming_peak else None,
        "fit": _fit_values(cycle),
    }


def _fit_values(cycle: HeatingCycle) -> dict[str, Any] | None:
    """The model fitted on the rise of a cycle detected from the temperature response."""
    fit = cycle.fit
    if fit is None:
        return None
    return {
        "pre_slope": _rounded(fit.pre_slope_per_hour),
        "rmse": _rounded(fit.rmse),
        "r_squared": _rounded(fit.r_squared),
        "points": fit.grid_points,
    }


def serialize_slopes(insight: SlopesInsight) -> dict[str, Any]:
    """Translate the learned slopes of an instance into JSON."""
    return {
        "global_lhs": _rounded(insight.global_lhs),
        "default_lhs": insight.default_lhs,
        "hours": [_serialize_hour(hour) for hour in insight.hours],
    }


def _serialize_hour(hour: HourSlopeInsight) -> dict[str, Any]:
    return {
        "hour": hour.hour,
        "learned_lhs": _rounded(hour.learned_lhs),
        "cycles": hour.cycles,
        "learnable_cycles": hour.learnable_cycles,
        "rejected": hour.rejected,
    }


def serialize_preheat(record: PreheatRecord) -> dict[str, Any]:
    """Translate a preheat record into JSON."""
    return {
        "slot_time": _iso(record.slot_time),
        "scheduler_entity": record.scheduler_entity,
        "recorded_at": _iso(record.recorded_at),
        "applied": {
            "kind": record.applied.applied_kind.value,
            "preset": record.applied.preset,
            "temperature": record.applied.temperature,
        },
        "claimed": record.claimed,
        "hold_until": _iso(record.hold_until),
    }


def serialize_outcome(outcome: PreheatOutcome) -> dict[str, Any]:
    """Translate a measured driven preheat into JSON."""
    return {
        "slot_time": _iso(outcome.slot_time),
        "scheduler_entity": outcome.scheduler_entity,
        "started_at": _iso(outcome.started_at),
        "target_temp": outcome.target_temp,
        "error_minutes": _rounded(outcome.error_minutes, 1),
        "reached": outcome.reached,
        "gap_at_slot": outcome.gap_at_slot_c,
        "slope": _rounded(outcome.slope),
        "tolerance_minutes": outcome.tolerance_minutes,
        "within_tolerance": outcome.within_tolerance,
        "counts": outcome.counts,
        "exclusion_reason": outcome.exclusion.value if outcome.exclusion else None,
        "learning_mode": outcome.learning_mode.value,
    }


def serialize_confidence(confidence: PredictionConfidence | None) -> dict[str, Any] | None:
    """Translate the prediction confidence into JSON; None without a tracker."""
    if confidence is None:
        return None
    return {"confidence": _rounded(confidence.confidence), **confidence.as_attributes()}
