"""The extraction queue hands the history it read to what else learns from it (#332)."""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import AsyncMock, Mock

from custom_components.intelligent_heating_pilot.domain.interfaces.heating_cycle_service_interface import (
    MissingHistoryError,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.recording_extraction_queue import (
    RecordingExtractionQueue,
)

DAY = date(2026, 12, 10)
CYCLE = Mock()


def _history(key: HistoricalDataKey) -> HistoricalDataSet:
    record = HistoricalMeasurement(datetime(2026, 12, 10, 12), 20.0, {}, "climate.room")
    return HistoricalDataSet(data={key: [record]})


class Extraction:
    """A queue for one day, noting what it stored, explored and handed over."""

    def __init__(
        self,
        history: HistoricalDataSet | None = None,
        cycles: AsyncMock | None = None,
        error: Exception | None = None,
    ) -> None:
        self.stored: list = []
        self.explored: list = []
        self.hand_over = AsyncMock(side_effect=error)
        self.history = history or _history(HistoricalDataKey.HEATING_STATE)
        self.queue = RecordingExtractionQueue(
            device_id="entry",
            entity_id="climate.room",
            historical_adapters=[
                Mock(fetch_all_historical_data=AsyncMock(return_value=self.history))
            ],
            heating_cycle_service=Mock(
                extract_heating_cycles=cycles or AsyncMock(return_value=[CYCLE])
            ),
            on_cycles_extracted=self.stored.extend,
            on_period_explored=lambda start, end: self.explored.append((start, end)),
            on_history_read=self.hand_over,
        )

    async def run(self) -> Extraction:
        await self.queue.populate_queue(DAY, DAY)
        await self.queue.run_queue()
        return self


async def test_the_history_is_handed_over_with_its_bounds() -> None:
    extraction = await Extraction().run()

    extraction.hand_over.assert_awaited_once()
    history, start, end = extraction.hand_over.await_args.args
    assert history.data == extraction.history.data
    assert (start.date(), end.date()) == (DAY, DAY)
    assert extraction.explored == [(DAY, DAY)]


async def test_it_is_handed_over_when_no_cycle_is_found() -> None:
    extraction = await Extraction(cycles=AsyncMock(return_value=[])).run()

    extraction.hand_over.assert_awaited_once()
    assert extraction.explored == [(DAY, DAY)]


async def test_it_is_handed_over_for_a_climate_without_heating_state() -> None:
    extraction = await Extraction(history=_history(HistoricalDataKey.INDOOR_TEMP)).run()

    extraction.hand_over.assert_awaited_once()
    assert extraction.stored == []


async def test_a_failure_keeps_the_cycles_and_leaves_the_day_to_retry() -> None:
    extraction = await Extraction(error=OSError("No space left on device")).run()

    assert extraction.stored == [CYCLE]
    assert extraction.explored == []


async def test_a_failure_leaves_a_day_without_cycle_history_to_retry_too() -> None:
    extraction = await Extraction(
        cycles=AsyncMock(side_effect=MissingHistoryError("purged")), error=OSError("full")
    ).run()

    assert extraction.explored == []


async def test_a_failure_does_not_outlive_its_period() -> None:
    extraction = await Extraction(error=OSError("full")).run()
    extraction.hand_over.side_effect = None

    await extraction.run()

    assert extraction.explored == [(DAY, DAY)]
