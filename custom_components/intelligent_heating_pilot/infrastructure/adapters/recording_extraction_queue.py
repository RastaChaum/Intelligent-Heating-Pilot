"""Recording extraction queue for incremental, configurable-period data loading.

This module implements a sequential, asynchronous extraction queue that loads
historical entity data from the Home Assistant Recorder one configurable period
at a time. This prevents overwhelming the Recorder and keeps Home Assistant
responsive during the initial cache population.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections import deque
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, time, timedelta
from typing import TYPE_CHECKING, Any

try:
    from homeassistant.util import dt as dt_util
except ImportError:
    dt_util = None  # type: ignore[assignment]  # optional import: tests run without HA

from ...const import DEFAULT_TASK_RANGE_DAYS
from ...domain.interfaces.heating_cycle_service_interface import MissingHistoryError
from ...domain.services.cycle_reconciliation import HistoryCoverage, history_coverage
from ...domain.services.history_reading import read_period_history
from ...domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
)
from ...domain.value_objects.recording_extraction_task import (
    ExtractionTaskState,
    RecordingExtractionTask,
)

if TYPE_CHECKING:
    from ...domain.interfaces.heating_cycle_service_interface import IHeatingCycleService
    from ...domain.interfaces.historical_data_adapter_interface import IHistoricalDataAdapter
    from ...domain.value_objects.heating import HeatingCycle

_LOGGER = logging.getLogger(__name__)

QUEUE_YIELD_SECONDS = 10.0


class HistoryFetchError(Exception):
    """Raised when the history of a period could not be read from the Recorder.

    Kept apart from errors raised while extracting cycles from a history that was
    read: both leave their period unexplored, to be retried, but a failed read (Recorder
    timeout, database closed, entity not ready yet) is not retried day by day at once.
    """


async def _call(callback: Callable[..., Awaitable[None] | None] | None, *args: Any) -> None:
    """Call an optional callback, sync or async."""
    if callback is None:
        return
    result = callback(*args)
    if inspect.isawaitable(result):
        await result


class RecordingExtractionQueue:
    """Queue-based orchestrator for incremental Recorder data extraction.

    This service manages asynchronous extraction of historical entity data
    from the Home Assistant Recorder, processing one configurable period at
    a time to:
    1. Prevent timeout/freezing of Home Assistant during large queries
    2. Load data incrementally into cache (progressive model availability)
    3. Respect the RecorderAccessQueue serialization (avoid concurrent access)

    The extraction period length is configurable via `task_range_days` to allow
    users to tune the load according to their machine's capabilities.

    Lifecycle:
    - populate_queue(start_date, end_date): Create extraction tasks
    - run_queue(): Execute tasks sequentially in the background
    - cancel_queue(): Stop ongoing extraction
    - get_progress(): Query extraction status

    The extracted cycles are passed to a callback function for progressive
    cache population (do NOT wait for all extraction to complete before
    building ML models).
    """

    def __init__(
        self,
        device_id: str,
        entity_id: str,
        historical_adapters: list[IHistoricalDataAdapter],
        heating_cycle_service: IHeatingCycleService | None = None,
        on_cycles_extracted: Callable[[list[HeatingCycle]], Awaitable[None] | None] | None = None,
        on_period_explored: Callable[[date, date], Awaitable[None] | None] | None = None,
        task_range_days: int = DEFAULT_TASK_RANGE_DAYS,
        extraction_semaphore: asyncio.Semaphore | None = None,
        device_name: Callable[[], str] | None = None,
        on_history_read: Callable[[HistoricalDataSet, datetime, datetime], Awaitable[None]]
        | None = None,
    ) -> None:
        """Initialize the extraction queue.

        Args:
            device_id: IHP device identifier
            entity_id: Entity ID to extract data from (e.g. a climate or sensor entity)
            historical_adapters: List of adapters to fetch historical data
            heating_cycle_service: Service used to extract heating cycles from raw data
            on_cycles_extracted: Callback function called after each period's extraction
                                with the extracted cycles list. If it raises, the
                                period is left unexplored
            on_period_explored: Callback called after each period is explored
                               with (start_date, end_date), regardless of cycle count.
                               Not called for days left to retry
            task_range_days: Number of days covered by each extraction task.
                             Increase to reduce task count (less pauses, more data per query).
                             Decrease on low-powered machines. Default: 7.
            extraction_semaphore: Optional global semaphore to limit concurrent extractions
                                across all devices (OOM prevention).
            device_name: Gives the name of the device in the logs; its entity ID by default.
            on_history_read: Called with the history of each period and its bounds, before the
                cycles are extracted and whether or not there are any. If it raises, the
                cycles are still stored but the period is left unexplored (#332).
        """
        self._device_id = device_id
        self._entity_id = entity_id
        self._historical_adapters = historical_adapters
        self._heating_cycle_service = heating_cycle_service
        self._on_cycles_extracted = on_cycles_extracted
        self._on_period_explored = on_period_explored
        self._extraction_semaphore = extraction_semaphore
        self._device_name = device_name or (lambda: entity_id)
        self._on_history_read = on_history_read
        self._history_error: Exception | None = None

        if task_range_days < 1:
            raise ValueError(
                f"task_range_days must be at least 1 day for RecordingExtractionQueue; got {task_range_days}"
            )
        self._task_range_days = task_range_days

        self._queue: deque[RecordingExtractionTask] = deque()
        self._is_running = False
        self._extraction_start_date: date | None = None
        self._extraction_end_date: date | None = None
        self._extracted_count = 0
        self._failed_count = 0
        self._cancel_requested = False
        self._warned_no_hvac_action = False
        self._coverage: HistoryCoverage | None = None

        _LOGGER.debug(
            "Initialized RecordingExtractionQueue for device=%s, entity=%s, task_range_days=%d",
            device_id,
            entity_id,
            task_range_days,
        )

    async def populate_queue(self, start_date: date, end_date: date) -> int:
        """Populate the queue with extraction tasks covering the given date range.

        Creates one RecordingExtractionTask per period of `task_range_days` days.
        Does NOT start extraction (call run_queue() to start).

        Args:
            start_date: Start date (inclusive)
            end_date: End date (inclusive)

        Returns:
            Number of tasks created

        Raises:
            RuntimeError: If queue extraction is already running
        """
        _LOGGER.debug("Entering RecordingExtractionQueue.populate_queue")

        if self._is_running:
            _LOGGER.error("Cannot populate queue while extraction is running")
            raise RuntimeError("Cannot populate queue while extraction is running")

        self._extraction_start_date = start_date
        self._extraction_end_date = end_date
        self._extracted_count = 0
        self._failed_count = 0
        self._cancel_requested = False

        # Clear existing queue
        self._queue.clear()

        # Create tasks, each covering task_range_days days
        current_date = start_date
        task_count = 0
        while current_date <= end_date:
            period_end = min(current_date + timedelta(days=self._task_range_days - 1), end_date)
            task = RecordingExtractionTask(
                start_date=current_date,
                end_date=period_end,
                device_id=self._device_id,
                state=ExtractionTaskState.PENDING,
            )
            self._queue.append(task)
            task_count += 1
            current_date += timedelta(days=self._task_range_days)

        _LOGGER.info(
            "Populated extraction queue with %d tasks from %s to %s (period=%d days each)",
            task_count,
            start_date,
            end_date,
            self._task_range_days,
        )
        _LOGGER.debug("Exiting RecordingExtractionQueue.populate_queue")
        return task_count

    async def run_queue(self) -> None:
        """Execute all queued extraction tasks sequentially.

        This is an asynchronous, long-running operation. When awaited, it will
        process the entire queue (or until cancelled) before returning, while
        cooperatively yielding control to the event loop between tasks to keep
        Home Assistant responsive.

        Callers that must not be blocked until the queue completes should
        schedule this method as a background task, for example:

            asyncio.create_task(queue.run_queue())

        Extracted cycles for each period are passed to the callback function (if
        provided) for progressive cache population.
        Raises:
            RuntimeError: If extraction is already running
        """
        _LOGGER.debug("Entering RecordingExtractionQueue.run_queue")

        if self._is_running:
            _LOGGER.error("Extraction queue is already running")
            raise RuntimeError("Extraction queue is already running")

        self._is_running = True
        _LOGGER.info(
            "Starting extraction queue: %d tasks from %s to %s",
            len(self._queue),
            self._extraction_start_date,
            self._extraction_end_date,
        )

        # Yield once to ensure the task is visible as running before processing.
        await asyncio.sleep(0)

        try:
            while self._queue and not self._cancel_requested:
                # Get next task
                task = self._queue.popleft()

                _LOGGER.debug(
                    "Processing extraction task for period=%s to %s (task %d/%d)",
                    task.start_date,
                    task.end_date,
                    self._extracted_count + self._failed_count + 1,
                    self._extracted_count + self._failed_count + len(self._queue) + 1,
                )

                if await self._process_period(task.start_date, task.end_date):
                    self._extracted_count += 1
                else:
                    self._failed_count += 1

                # Pause between tasks to let the Recorder breathe
                if self._queue:
                    await asyncio.sleep(QUEUE_YIELD_SECONDS)

            if self._cancel_requested:
                _LOGGER.info("Extraction queue cancelled by user")
            else:
                _LOGGER.info(
                    "Extraction queue complete: %d extracted, %d failed",
                    self._extracted_count,
                    self._failed_count,
                )

        finally:
            self._is_running = False
            _LOGGER.debug("Exiting RecordingExtractionQueue.run_queue")

    @property
    def coverage(self) -> HistoryCoverage | None:
        """Span whose history was read in full for the cycles being handed over."""
        return self._coverage

    async def _process_period(self, start_date: date, end_date: date) -> bool:
        """Extract a period, hand over its cycles, then mark it explored.

        A period is marked explored only once its cycles are stored, or once its history
        proved to hold none: an explored day is never extracted again, so marking it after
        any other error would lose its cycles for good (#352).

        Args:
            start_date: First day (inclusive) of the period
            end_date: Last day (inclusive) of the period

        Returns:
            True if the whole period was extracted and its cycles stored
        """
        try:
            cycles = await self._extract_period_in_turn(start_date, end_date)
        except HistoryFetchError as exc:
            # Not split into days: a struggling Recorder would only get more queries.
            self._leave_unexplored(start_date, end_date, "its history could not be read", exc)
            return False
        except MissingHistoryError as exc:
            _LOGGER.warning(
                "[%s] No usable history from %s to %s, explored without heating cycles: %s",
                self._device_name(),
                start_date,
                end_date,
                exc,
            )
            if self._left_by_history_error(start_date, end_date):
                return False
            await self._mark_explored(start_date, end_date)
            return False
        except Exception as exc:
            if start_date < end_date:
                return await self._process_day_by_day(start_date, end_date, exc)
            self._leave_unexplored(start_date, end_date, "cycle extraction failed", exc)
            return False

        _LOGGER.info(
            "Extraction completed for period=%s to %s: %d cycles extracted",
            start_date,
            end_date,
            len(cycles),
        )
        try:
            if cycles:
                await _call(self._on_cycles_extracted, cycles)
        except Exception as exc:
            self._leave_unexplored(start_date, end_date, "its cycles could not be stored", exc)
            return False
        if self._left_by_history_error(start_date, end_date):
            return False
        return await self._mark_explored(start_date, end_date)

    async def _hand_over_history(
        self, history: HistoricalDataSet, start_time: datetime, end_time: datetime
    ) -> None:
        """Hand the history over; an error is kept, so that the cycles are still extracted."""
        self._history_error = None
        try:
            await _call(self._on_history_read, history, start_time, end_time)
        except Exception as exc:
            self._history_error = exc

    def _left_by_history_error(self, start_date: date, end_date: date) -> bool:
        """Leave a period unexplored if what else is learned from its history failed."""
        if self._history_error is None:
            return False
        self._leave_unexplored(
            start_date, end_date, "its cooling could not be learned", self._history_error
        )
        return True

    async def _process_day_by_day(self, start_date: date, end_date: date, error: Exception) -> bool:
        """Extract the days of a failed period one by one.

        One day that cannot be processed must not cost its neighbours their cycles (#352).

        Args:
            start_date: First day (inclusive) of the period
            end_date: Last day (inclusive) of the period
            error: What made the whole period fail, for the log

        Returns:
            True if every day was extracted
        """
        _LOGGER.warning(
            "[%s] Extraction failed from %s to %s, retrying day by day: %s",
            self._device_name(),
            start_date,
            end_date,
            error,
        )
        complete = True
        for offset in range((end_date - start_date).days + 1):
            if offset:
                await asyncio.sleep(QUEUE_YIELD_SECONDS)
            if self._cancel_requested:
                return False
            day = start_date + timedelta(days=offset)
            complete = await self._process_period(day, day) and complete
        return complete

    def _leave_unexplored(
        self, start_date: date, end_date: date, reason: str, error: Exception
    ) -> None:
        """Log the days of a period that a later refresh will read again."""
        _LOGGER.warning(
            "[%s] %s to %s left unexplored to retry later, %s: %s",
            self._device_name(),
            start_date,
            end_date,
            reason,
            error,
        )

    async def _mark_explored(self, start_date: date, end_date: date) -> bool:
        """Report a period as explored; False if that could not be recorded."""
        try:
            await _call(self._on_period_explored, start_date, end_date)
        except Exception as exc:
            self._leave_unexplored(start_date, end_date, "it could not be marked explored", exc)
            return False
        return True

    async def _extract_period_in_turn(self, start_date: date, end_date: date) -> list[HeatingCycle]:
        """Extract a period under the semaphore shared by all devices, if any.

        It limits concurrent extractions across ALL devices, to prevent OOM kills when
        8+ devices extract simultaneously.
        """
        if self._extraction_semaphore is None:
            return await self._extract_period(start_date, end_date)
        _LOGGER.debug("Waiting for extraction semaphore (device=%s)", self._device_id)
        async with self._extraction_semaphore:
            return await self._extract_period(start_date, end_date)

    async def cancel_queue(self) -> None:
        """Cancel ongoing extraction.

        Sets a flag to stop processing remaining tasks after the current
        task completes.
        """
        _LOGGER.debug("Entering RecordingExtractionQueue.cancel_queue")
        _LOGGER.info("Cancellation requested for extraction queue")
        self._cancel_requested = True
        _LOGGER.debug("Exiting RecordingExtractionQueue.cancel_queue")

    async def get_progress(self) -> tuple[int, int, bool]:
        """Get current extraction progress.

        Returns:
            A tuple of (extracted_count, total_count, is_running)
        """
        total_count = self._extracted_count + self._failed_count + len(self._queue)
        return self._extracted_count, total_count, self._is_running

    async def _extract_period(self, start_date: date, end_date: date) -> list[HeatingCycle]:
        """Extract historical data for a given period from the Recorder.

        Args:
            start_date: First day (inclusive) of the period to extract
            end_date: Last day (inclusive) of the period to extract

        Returns:
            List of extracted HeatingCycle objects for the period

        Raises:
            HistoryFetchError: If the history of the period could not be read
            MissingHistoryError: If that history lacks the data cycles are detected from
            Exception: If cycle extraction fails on the history that was read
                (all are handled by _process_period())
        """
        _LOGGER.debug(
            "Extracting data from Recorder for period=%s to %s, device=%s, entity=%s",
            start_date,
            end_date,
            self._device_id,
            self._entity_id,
        )

        if self._heating_cycle_service is None:
            raise RuntimeError("HeatingCycleService is required for extraction")

        # Create time window for this period using HA local timezone to avoid
        # midnight boundary shifts on non-UTC installations.
        local_tz = dt_util.get_default_time_zone() if dt_util is not None else UTC
        start_time = datetime.combine(start_date, time.min).replace(tzinfo=local_tz)
        end_time = datetime.combine(end_date, time.max).replace(tzinfo=local_tz)

        historical_data_set = await self._fetch_period_history(start_time, end_time)
        self._coverage = history_coverage(historical_data_set, end_time)
        await self._hand_over_history(historical_data_set, start_time, end_time)

        if self._lacks_heating_state(historical_data_set):
            self._warn_no_hvac_action()
            return []

        cycles = await self._heating_cycle_service.extract_heating_cycles(
            device_id=self._device_id,
            history_data_set=historical_data_set,
            start_time=start_time,
            end_time=end_time,
        )

        _LOGGER.debug(
            "Extracted %d cycles from Recorder for %s to %s",
            len(cycles),
            start_date,
            end_date,
        )

        return cycles

    @staticmethod
    def _lacks_heating_state(history: HistoricalDataSet) -> bool:
        """Tell whether a climate recorded its temperatures but never its heating state.

        Cycles are delimited by ``hvac_action``: without it there is nothing to extract, and
        guessing from the HVAC mode would count a whole ``heat`` period as heating (#252).
        """
        return (
            HistoricalDataKey.HEATING_STATE not in history.data
            and HistoricalDataKey.INDOOR_TEMP in history.data
        )

    def _warn_no_hvac_action(self) -> None:
        """Explain once why this climate is preheated but not learned from."""
        if self._warned_no_hvac_action:
            return
        self._warned_no_hvac_action = True
        _LOGGER.warning(
            "%s does not publish hvac_action, so IHP cannot tell when it heats and learns no "
            "heating cycle from it. Preheating still works with the default or configured "
            "slope.",
            self._entity_id,
        )

    async def _fetch_period_history(
        self, start_time: datetime, end_time: datetime
    ) -> HistoricalDataSet:
        """Read and merge the history of every adapter for a period.

        A failure of any adapter fails the whole period: extracting cycles from a
        partial history would mark the period explored and lose its missing data
        for good. Optional sources (outdoor temperature) absorb their own failures.

        Args:
            start_time: Start of the period
            end_time: End of the period

        Returns:
            The merged history of all adapters

        Raises:
            HistoryFetchError: If any adapter fails to read the period
        """
        try:
            return await read_period_history(
                self._historical_adapters, self._entity_id, start_time, end_time
            )
        except Exception as exc:
            raise HistoryFetchError(
                f"Cannot read history of {self._entity_id} "
                f"from {start_time.date()} to {end_time.date()}: {exc}"
            ) from exc
