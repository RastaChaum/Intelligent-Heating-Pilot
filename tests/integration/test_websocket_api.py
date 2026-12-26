"""Integration tests of the WebSocket API read by the IHP card (#329).

Runs the commands through Home Assistant's real WebSocket stack against a device whose
learning runs on in-memory storage.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.intelligent_heating_pilot.application.use_cases import (
    CompareCycleDetectionUseCase,
    LearningResetError,
)
from custom_components.intelligent_heating_pilot.const import (
    CONF_CLIMATE_ENTITY,
    CONF_SCHEDULER_ENTITIES,
    DOMAIN,
)
from custom_components.intelligent_heating_pilot.domain.interfaces.device_config_reader_interface import (
    DeviceConfig,
)
from custom_components.intelligent_heating_pilot.domain.services.contextual_lhs_calculator_service import (
    ContextualLHSCalculatorService,
)
from custom_components.intelligent_heating_pilot.domain.services.rise_cycle_extraction_service import (
    RiseCycleExtractionService,
)
from custom_components.intelligent_heating_pilot.domain.services.rise_identification_service import (
    RiseIdentificationService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects import HeatingCycle
from custom_components.intelligent_heating_pilot.domain.value_objects.cycle_detection_mode import (
    CycleDetectionMode,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataSet,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.relearn_scope import (
    RelearnScope,
)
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
from tests.unit.domain.fixtures import ClimateHistoryBuilder, make_preheat_outcome, ramp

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
    assert current["learning"] == {"used": True, "reason": "used", "can_be_included": False}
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
    assert cycles["cycles"][1]["learning"] == {
        "used": False,
        "reason": "excluded",
        "can_be_included": True,
    }
    stack.on_learning_changed.assert_awaited()


async def test_including_a_cycle_already_learned_from_changes_nothing(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    response = await _call(
        client,
        type=f"{DOMAIN}/cycles/include",
        entry_id=DEVICE_ID,
        start_times=["2026-11-21T05:00:00+00:00"],
    )

    assert response["result"] == {"changed": 0}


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


RISE_DAY = datetime(2026, 11, 28, tzinfo=UTC)


def _rise_history() -> HistoricalDataSet:
    """A setpoint step at 05:33 and a room warming by 1 °C/h after 45 minutes of dead time."""
    history = ClimateHistoryBuilder(RISE_DAY, "climate.bedroom")
    history.state(240).target(240, 17.0).indoor(240, 17.0).target(333, 19.5)
    for minute in range(333, 571, 5):
        history.state(minute, action="heating")
    history.indoor_curve(333, 570, ramp(17.0, 378, 1.0))
    return history.build()


def _with_detection(hass: HomeAssistant, stack: LearningStack) -> None:
    """Let the device compare its detection modes on a fixed history."""

    async def read_history(_start: datetime, _end: datetime) -> HistoricalDataSet:
        return _rise_history()

    hass.data[DOMAIN][DEVICE_ID]._cycle_detection = CompareCycleDetectionUseCase(
        device_id=DEVICE_ID,
        read_history=read_history,
        detectors={
            CycleDetectionMode.RISE_FIT: RiseCycleExtractionService(RiseIdentificationService())
        },
        learning_mode=lambda: CycleDetectionMode.RISE_FIT,
        contextual_lhs_calculator=ContextualLHSCalculatorService(local_tz=UTC),
        exclusion_storage=stack.exclusion_storage,
    )


async def test_instances_name_the_detection_modes(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    """The card offers the modes a device can compare (#351)."""
    client = await hass_ws_client(hass)
    before = await _call(client, type=f"{DOMAIN}/instances")
    _with_detection(hass, stack)

    after = await _call(client, type=f"{DOMAIN}/instances")

    assert before["result"]["instances"][0]["detection"] is None
    assert after["result"]["instances"][0]["detection"] == {
        "modes": ["rise_fit"],
        "learning_mode": "rise_fit",
    }


async def test_detect_returns_the_cycles_of_a_mode_and_every_summary(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    """The card lists the cycles a mode detects on the period it shows (#351)."""
    _with_detection(hass, stack)
    client = await hass_ws_client(hass)

    response = await _call(
        client,
        type=f"{DOMAIN}/cycles/detect",
        entry_id=DEVICE_ID,
        start_time="2026-11-28T00:00:00+00:00",
        end_time="2026-11-29T00:00:00+00:00",
        mode="rise_fit",
    )

    result = response["result"]
    assert result["mode"] == result["learning_mode"] == "rise_fit"
    assert result["start_time"] == "2026-11-28T00:00:00+00:00"
    (cycle,) = result["cycles"]
    assert cycle["id"] == "2026-11-28T05:33:00+00:00"
    assert cycle["learning"] == {"used": True, "reason": "used", "can_be_included": False}
    assert cycle["heating_slope"] == pytest.approx(1.0, abs=0.05)
    assert cycle["fit"]["rmse"] < 0.1
    assert cycle["fit"]["r_squared"] > 0.9
    assert result["summary"]["total"] == result["summary"]["used"] == 1
    (summary,) = result["summaries"]
    assert summary["mode"] == "rise_fit"
    assert summary["median_dead_time_minutes"] == pytest.approx(45.0, abs=5.0)
    assert summary["reasons"] == {"used": 1}


async def test_detect_refuses_a_period_too_long(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    _with_detection(hass, stack)
    client = await hass_ws_client(hass)

    response = await _call(
        client,
        type=f"{DOMAIN}/cycles/detect",
        entry_id=DEVICE_ID,
        start_time="2026-11-01T00:00:00+00:00",
        end_time="2026-11-29T00:00:00+00:00",
        mode="rise_fit",
    )

    assert response["success"] is False
    assert response["error"]["code"] == "invalid_format"


async def test_detect_before_the_device_is_loaded_is_not_found(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    response = await _call(
        client,
        type=f"{DOMAIN}/cycles/detect",
        entry_id=DEVICE_ID,
        start_time="2026-11-28T00:00:00+00:00",
        end_time="2026-11-29T00:00:00+00:00",
        mode="thresholds",
    )

    assert response["success"] is False
    assert response["error"]["code"] == "not_found"


def _with_learning_mode_choice(hass: HomeAssistant) -> AsyncMock:
    """Let the device change its learning mode; the relearning is only recorded."""
    from custom_components.intelligent_heating_pilot.application.use_cases import (
        ChooseLearningModeUseCase,
    )
    from custom_components.intelligent_heating_pilot.domain.services.switchable_cycle_detector import (
        SwitchableCycleDetector,
    )
    from tests.unit.application.use_cases.test_choose_learning_mode_use_case import _Store

    coordinator = hass.data[DOMAIN][DEVICE_ID]
    detector = SwitchableCycleDetector(
        {mode: AsyncMock() for mode in CycleDetectionMode}, CycleDetectionMode.THRESHOLDS
    )
    relearn = AsyncMock()
    coordinator._cycle_detector = detector
    coordinator._learning_mode_choice = ChooseLearningModeUseCase(
        DEVICE_ID, detector, _Store(), relearn
    )
    return relearn


async def test_an_administrator_chooses_the_learning_mode(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    """The card switches the mode a device learns from (#351)."""
    relearn = _with_learning_mode_choice(hass)
    client = await hass_ws_client(hass)

    changed = await _call(
        client, type=f"{DOMAIN}/cycles/set_learning_mode", entry_id=DEVICE_ID, mode="rise_fit"
    )
    again = await _call(
        client, type=f"{DOMAIN}/cycles/set_learning_mode", entry_id=DEVICE_ID, mode="rise_fit"
    )

    assert changed["result"] == {"changed": True, "learning_mode": "rise_fit"}
    assert again["result"] == {"changed": False, "learning_mode": "rise_fit"}
    relearn.assert_awaited_once()


async def test_only_an_administrator_chooses_the_learning_mode(
    hass: HomeAssistant,
    stack: LearningStack,
    hass_ws_client: Any,
    hass_read_only_access_token: str,
) -> None:
    relearn = _with_learning_mode_choice(hass)
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _call(
        client, type=f"{DOMAIN}/cycles/set_learning_mode", entry_id=DEVICE_ID, mode="rise_fit"
    )

    assert response["error"]["code"] == "unauthorized"
    relearn.assert_not_awaited()


async def test_the_learning_mode_cannot_change_before_the_device_is_loaded(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    client = await hass_ws_client(hass)

    response = await _call(
        client, type=f"{DOMAIN}/cycles/set_learning_mode", entry_id=DEVICE_ID, mode="rise_fit"
    )

    assert response["error"]["code"] == "not_found"


async def test_preheats_give_the_confidence_of_each_learning_mode(
    hass: HomeAssistant, stack: LearningStack, hass_ws_client: Any
) -> None:
    """The card compares the learning modes on arrivals (#351)."""
    from dataclasses import replace

    stack.arrival_store.outcomes = [
        make_preheat_outcome(-5.0, days_ago=2, now=STACK_NOW),
        replace(
            make_preheat_outcome(3.0, days_ago=1, now=STACK_NOW),
            learning_mode=CycleDetectionMode.RISE_FIT,
        ),
    ]
    client = await hass_ws_client(hass)

    result = (await _call(client, type=f"{DOMAIN}/preheats", entry_id=DEVICE_ID))["result"]

    by_mode = result["confidence_by_mode"]
    assert set(by_mode) == {"thresholds", "rise_fit"}
    assert by_mode["rise_fit"]["preheats_count"] == 1
    assert by_mode["rise_fit"]["median_error_minutes"] == 3.0
    assert result["outcomes"][0]["learning_mode"] == "rise_fit"


RELEARN = {"type": f"{DOMAIN}/cycles/relearn", "entry_id": DEVICE_ID}


@pytest.fixture
def relearn(hass: HomeAssistant, stack: LearningStack) -> Iterator[AsyncMock]:
    """The relearning of the loaded device, recorded rather than run."""
    with patch.object(hass.data[DOMAIN][DEVICE_ID], "async_relearn", AsyncMock()) as mock:
        yield mock


@pytest.mark.parametrize(
    ("options", "scope"),
    [
        ({}, RelearnScope.HISTORY),
        ({"forget": False}, RelearnScope.HISTORY),
        ({"forget": True}, RelearnScope.EVERYTHING),
    ],
)
async def test_an_administrator_relearns_from_the_history(
    relearn: AsyncMock, hass_ws_client: Any, options: dict[str, bool], scope: RelearnScope
) -> None:
    """Nothing the recorder no longer has is forgotten unless asked (#352)."""
    client = await hass_ws_client()

    response = await _call(client, **RELEARN, **options)

    relearn.assert_awaited_once_with(scope)
    assert response["result"] == {"forgotten": scope is RelearnScope.EVERYTHING}


async def test_an_incomplete_reset_is_reported(relearn: AsyncMock, hass_ws_client: Any) -> None:
    relearn.side_effect = LearningResetError(["LHS"])
    client = await hass_ws_client()

    response = await _call(client, **RELEARN, forget=True)

    assert response["error"]["code"] == "home_assistant_error"


async def test_only_an_administrator_relearns(
    hass: HomeAssistant, relearn: AsyncMock, hass_ws_client: Any, hass_read_only_access_token: str
) -> None:
    client = await hass_ws_client(hass, hass_read_only_access_token)

    response = await _call(client, **RELEARN)

    assert response["error"]["code"] == "unauthorized"
    relearn.assert_not_awaited()


@pytest.mark.parametrize("oldest", [datetime(2026, 11, 10, 4, 12, tzinfo=UTC), None])
async def test_the_cycles_come_with_the_start_of_the_recorder_history(
    stack: LearningStack, hass_ws_client: Any, oldest: datetime | None
) -> None:
    """The card warns that the cycles before it cannot be learned again."""
    client = await hass_ws_client()

    with patch(
        "custom_components.intelligent_heating_pilot.infrastructure.websocket_api."
        "oldest_recorded_time",
        return_value=oldest,
    ):
        response = await _call(client, type=f"{DOMAIN}/cycles", entry_id=DEVICE_ID)

    expected = oldest.isoformat() if oldest else None
    assert response["result"]["history_start"] == expected
