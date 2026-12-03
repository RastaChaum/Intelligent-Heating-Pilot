"""Interface of the identification of heating rises from the temperature response (#351)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime

from ..value_objects.heating_rise import HeatingRise
from ..value_objects.historical_data import HistoricalDataSet


class ICycleIdentifier(ABC):
    """Identifies the rises of a room: anchored on a heating demand, fitted as a whole."""

    @abstractmethod
    async def identify_rises(
        self,
        device_id: str,
        history_data_set: HistoricalDataSet,
        start_time: datetime,
        end_time: datetime,
        reference_slope: float | None = None,
    ) -> list[HeatingRise]:
        """Identify the rises anchored within a time range.

        Args:
            device_id: Device the rises belong to.
            history_data_set: Climate history with heating states, targets and indoor
                temperatures.
            start_time: Earliest anchor.
            end_time: End of the data.
            reference_slope: The device's usual heating slope in °C/h, to flag implausible
                slopes; None skips that check.

        Returns:
            The rises in time order, each with its fit and verdict.
        """
