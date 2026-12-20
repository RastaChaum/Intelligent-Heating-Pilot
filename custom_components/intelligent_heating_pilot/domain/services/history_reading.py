"""Read the history of a period from every historical data adapter of a device."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from ..interfaces.historical_data_adapter_interface import IHistoricalDataAdapter
from ..value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)


async def read_period_history(
    adapters: Sequence[IHistoricalDataAdapter],
    entity_id: str,
    start_time: datetime,
    end_time: datetime,
) -> HistoricalDataSet:
    """Read and merge the history of every adapter for a period.

    Shared by the cycle extraction and the comparison of detection modes (#351), so both
    detect cycles on the same data.

    Args:
        adapters: Adapters of the device (climate, scheduled slots, outdoor temperature).
        entity_id: The climate entity the adapters read.
        start_time: Start of the period.
        end_time: End of the period.

    Returns:
        The merged history of all adapters.

    Raises:
        Exception: Whatever an adapter raises: a partial history is never returned.
    """
    combined: dict[HistoricalDataKey, list[HistoricalMeasurement]] = {}
    for adapter in adapters:
        adapter_data = await adapter.fetch_all_historical_data(
            entity_id=entity_id, start_time=start_time, end_time=end_time
        )
        if adapter_data is None or not adapter_data.data:
            continue
        for key, measurements in adapter_data.data.items():
            if measurements:
                combined.setdefault(key, []).extend(measurements)
    return HistoricalDataSet(data=combined)
