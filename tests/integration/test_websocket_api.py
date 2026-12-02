"""Integration tests of the WebSocket API read by the IHP card (#329).

Runs the commands through Home Assistant's real WebSocket stack against a device whose
learning runs on in-memory storage.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.intelligent_heating_pilot.const import (
    CONF_CLIMATE_ENTITY,
    CONF_SCHEDULER_ENTITIES,
    DOMAIN,
)
from custom_components.intelligent_heating_pilot.domain.interfaces.device_config_reader_interface import (
    DeviceConfig,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import HeatingCycle
from custom_components.intelligent_heating_pilot.heating_application import HeatingApplication
from custom_components.intelligent_heating_pilot.infrastructure.websocket_api import (
    async_register_websocket_api,
)
from tests.cycle_exclusion_stack import (
    DEVICE_ID,
    STACK_NOW,
    LearningStack,
    build_learning_stack,
)
from tests.unit.domain.fixtures import make_preheat_outcome

DAY = datetime(2026, 11, 20, 5, 0, tzinfo=UTC)


def _cycle(day: int, legacy: bool = False, rise: float = 2.0) -> HeatingCycle:
    start = DAY + timedelta(days=day)
    return HeatingCycle(
        device_id=DEVICE_ID,
        start_time=start,
        end_time=start + timedelta(hours=2),
        target_temp=21.0,
        start_temp=17.0,
        end_temp=17.0 + rise,
        dead_time_cycle_minutes=None if legacy else 20.0,
        dead_time_end_temp=None if legacy else 17.2,
        avg_outdoor_temp=None if legacy else 4.25,
        disturbed=None if legacy else False,
        heating_phase_observed=None if legacy else True,
    )


@pytest.fixture
async def stack(
    hass: HomeAssistant, release_on_teardown: Callable[[MockConfigEntry], None]
) -> LearningStack:
    """A loaded IHP device with one legacy and two current cycles."""
    assert await async_setup_component(hass, "websocket_api", {})
    async_register_websocket_api(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=DEVICE_ID,
        title="Bedroom",
        data={CONF_CLIMATE_ENTITY: "climate.bedroom", CONF_SCHEDULER_ENTITIES: ["switch.s"]},
    )
    entry.add_to_hass(hass)
    release_on_teardown(entry)
    er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        f"{DEVICE_ID}_anticipated_start_time",
        config_entry=entry,
        suggested_object_id="bedroom_anticipated_start_time",
    )
    learning = build_learning_stack([_cycle(0, legacy=True, rise=6.0), _cycle(1), _cycle(2)])
    await learning.relearn()
    coordinator = HeatingApplication(
        hass,
        DeviceConfig(
            device_id=DEVICE_ID,
            climate_entity_id="climate.bedroom",
            scheduler_entities=["switch.s"],
        ),
    )
    coordinator._learning_insights = learning.insights
    coordinator._cycle_exclusions = learning.exclusions
    hass.data.setdefault(DOMAIN, {})[DEVICE_ID] = coordinator
    yield learning
    hass.data[DOMAIN].pop(DEVICE_ID, None)


async def _call(client: Any, **msg: Any) -> dict[str, Any]:
    await client.send_json_auto_id(msg)
    return await client.receive_json()


async def test_instances_list_devices_and_their_entities(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    response = await _call(client, type=f"{DOMAIN}/instances")

    assert response["success"]
    (instance,) = response["result"]["instances"]
    assert instance["entry_id"] == DEVICE_ID
    assert instance["name"] == "Bedroom"
    assert instance["loaded"] is True
    assert instance["climate_entity"] == "climate.bedroom"
    assert instance["enabled"] is True
    assert instance["entities"]["anticipated_start_time"] == (
        "sensor.bedroom_anticipated_start_time"
    )
    assert instance["entities"]["dead_time"] is None


async def test_cycles_carry_values_verdicts_and_format(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    response = await _call(client, type=f"{DOMAIN}/cycles", entry_id=DEVICE_ID)

    result = response["result"]
    assert result["summary"] == {
        "total": 3,
        "used": 3,
        "excluded": 0,
        "regulation": 0,
        "outdated": 1,
    }
    legacy, current = result["cycles"][0], result["cycles"][1]
    assert legacy["id"] == "2026-11-20T05:00:00+00:00"
    assert legacy["outdated_format"] is True
    assert legacy["missing_information"] == [
        "disturbed",
        "heating_phase_observed",
        "dead_time_end_temp",
        "scheduled_slot_time",
        "plateau",
    ]
    assert current["outdated_format"] is False
    assert current["learning"] == {"used": True, "reason": "used"}
    assert current["duration_minutes"] == 120.0
    # Measured after the dead time: (19.0 - 17.2) °C over 100 minutes (#245)
    assert current["heating_slope"] == pytest.approx(1.08, abs=1e-3)
    assert current["avg_outdoor_temp"] == 4.2
    assert current["heating_phase_start"] == "2026-11-21T05:20:00+00:00"
    assert current["contextual_hour"] == 7


async def test_slopes_and_preheats(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    slopes = (await _call(client, type=f"{DOMAIN}/slopes", entry_id=DEVICE_ID))["result"]
    preheats = (await _call(client, type=f"{DOMAIN}/preheats", entry_id=DEVICE_ID))["result"]

    assert len(slopes["hours"]) == 24
    assert slopes["hours"][7]["cycles"] == 3
    assert slopes["global_lhs"] == pytest.approx((3.0 + 1.08 + 1.08) / 3, abs=1e-3)
    assert preheats["preheats"] == []
    assert preheats["outcomes"] == []
    assert preheats["confidence"]["confidence"] is None
    assert preheats["confidence"]["preheats_count"] == 0


async def test_exclude_outdated_then_learn_from_one_again(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    excluded = await _call(client, type=f"{DOMAIN}/cycles/exclude_outdated", entry_id=DEVICE_ID)
    slopes = (await _call(client, type=f"{DOMAIN}/slopes", entry_id=DEVICE_ID))["result"]

    assert excluded["result"] == {"excluded": 1}
    assert slopes["global_lhs"] == pytest.approx(1.08, abs=1e-3)

    included = await _call(
        client,
        type=f"{DOMAIN}/cycles/set_excluded",
        entry_id=DEVICE_ID,
        start_times=["2026-11-20T06:00:00+01:00"],
        excluded=False,
    )
    cycles = (await _call(client, type=f"{DOMAIN}/cycles", entry_id=DEVICE_ID))["result"]

    assert included["result"] == {"changed": 1}
    assert cycles["summary"]["excluded"] == 0


async def test_set_excluded_reports_the_reason(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    await _call(
        client,
        type=f"{DOMAIN}/cycles/set_excluded",
        entry_id=DEVICE_ID,
        start_times=["2026-11-21T05:00:00+00:00"],
        excluded=True,
    )
    cycles = (await _call(client, type=f"{DOMAIN}/cycles", entry_id=DEVICE_ID))["result"]

    assert cycles["cycles"][1]["excluded"] is True
    assert cycles["cycles"][1]["exclusion_reason"] == "user"
    assert cycles["cycles"][1]["learning"] == {"used": False, "reason": "excluded"}
    stack.on_learning_changed.assert_awaited()


async def test_unknown_entry_is_not_found(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    response = await _call(client, type=f"{DOMAIN}/cycles", entry_id="nope")

    assert response["success"] is False
    assert response["error"]["code"] == "not_found"


async def test_invalid_start_time_is_refused(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    response = await _call(
        client,
        type=f"{DOMAIN}/cycles/set_excluded",
        entry_id=DEVICE_ID,
        start_times=["yesterday"],
        excluded=True,
    )

    assert response["success"] is False
    assert response["error"]["code"] == "invalid_format"


async def test_only_an_administrator_changes_exclusions(
    hass: HomeAssistant,
    stack: LearningStack,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)

    read = await _call(client, type=f"{DOMAIN}/cycles", entry_id=DEVICE_ID)
    write = await _call(client, type=f"{DOMAIN}/cycles/exclude_outdated", entry_id=DEVICE_ID)

    assert read["success"] is True
    assert write["success"] is False
    assert write["error"]["code"] == "unauthorized"
    assert await stack.exclusion_storage.get_exclusions(DEVICE_ID) == ()


async def test_preheats_return_the_measured_arrivals(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    """The card reads the arrivals of driven preheats and the confidence (#301)."""
    stack.arrival_store.outcomes = [
        make_preheat_outcome(-5.0, days_ago=2, now=STACK_NOW),
        make_preheat_outcome(25.0, days_ago=1, now=STACK_NOW, reached=False),
    ]
    client = await hass_ws_client(hass)

    result = (await _call(client, type=f"{DOMAIN}/preheats", entry_id=DEVICE_ID))["result"]

    latest, earlier = result["outcomes"]
    assert latest["error_minutes"] == 25.0
    assert latest["reached"] is False
    assert latest["within_tolerance"] is False
    assert earlier["error_minutes"] == -5.0
    assert result["confidence"]["preheats_count"] == 2
    assert result["confidence"]["within_tolerance_count"] == 1
    # -5 min scores 0.99, 25 min late 0.47; weighted by age, then scaled for two preheats
    assert result["confidence"]["confidence"] == pytest.approx(0.29, abs=0.01)
    assert result["confidence"]["priority"] == "comfort"
