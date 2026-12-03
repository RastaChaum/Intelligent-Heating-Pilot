"""Unit tests for reading the history of a period from every adapter of a device (#351)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from custom_components.intelligent_heating_pilot.domain.services.history_reading import (
    read_period_history,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)

START = datetime(2026, 11, 28, tzinfo=UTC)
END = START + timedelta(days=1)
ENTITY = "climate.living_room"


def _adapter(data: dict[HistoricalDataKey, list[HistoricalMeasurement]] | None) -> AsyncMock:
    adapter = AsyncMock()
    adapter.fetch_all_historical_data.return_value = (
        HistoricalDataSet(data=data) if data is not None else None
    )
    return adapter


def _reading(minute: int, value: float) -> HistoricalMeasurement:
    return HistoricalMeasurement(START + timedelta(minutes=minute), value, {}, ENTITY)


async def test_the_histories_of_all_adapters_are_merged() -> None:
    climate = _adapter({HistoricalDataKey.INDOOR_TEMP: [_reading(0, 18.0)]})
    weather = _adapter(
        {
            HistoricalDataKey.OUTDOOR_TEMP: [_reading(0, 4.0)],
            HistoricalDataKey.INDOOR_TEMP: [_reading(5, 18.1)],
        }
    )

    history = await read_period_history([climate, weather], ENTITY, START, END)

    assert [m.value for m in history.data[HistoricalDataKey.INDOOR_TEMP]] == [18.0, 18.1]
    assert [m.value for m in history.data[HistoricalDataKey.OUTDOOR_TEMP]] == [4.0]
    climate.fetch_all_historical_data.assert_awaited_once_with(
        entity_id=ENTITY, start_time=START, end_time=END
    )


async def test_adapters_without_data_add_nothing() -> None:
    adapters = [_adapter(None), _adapter({}), _adapter({HistoricalDataKey.INDOOR_TEMP: []})]

    history = await read_period_history(adapters, ENTITY, START, END)

    assert history.data == {}


async def test_an_adapter_failure_is_not_hidden() -> None:
    failing = AsyncMock()
    failing.fetch_all_historical_data.side_effect = RuntimeError("recorder down")

    with pytest.raises(RuntimeError, match="recorder down"):
        await read_period_history([_adapter({}), failing], ENTITY, START, END)
