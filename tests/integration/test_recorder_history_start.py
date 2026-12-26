"""The start of the recorder history, before which a cycle cannot be learned again (#352)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
)

from custom_components.intelligent_heating_pilot.infrastructure.recorder_queue import (
    oldest_recorded_time,
)


async def test_the_history_starts_at_its_oldest_state(
    recorder_mock: Any, hass: HomeAssistant
) -> None:
    hass.states.async_set("climate.bedroom", "heat")
    await async_wait_recording_done(hass)

    oldest = oldest_recorded_time(hass)

    assert oldest is not None
    assert timedelta(0) <= datetime.now(UTC) - oldest < timedelta(minutes=1)


async def test_it_is_unknown_without_a_recorder(hass: HomeAssistant) -> None:
    assert oldest_recorded_time(hass) is None
