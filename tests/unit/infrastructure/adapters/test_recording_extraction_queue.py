"""Tests for RecordingExtractionQueue infrastructure adapter."""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from unittest.mock import AsyncMock, Mock, patch

import pytest

from custom_components.intelligent_heating_pilot.domain.interfaces.heating_cycle_service_interface import (
    MissingHistoryError,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating import (
    HeatingCycle,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.recording_extraction_task import (
    ExtractionTaskState,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.recording_extraction_queue import (
    HistoryFetchError,
    RecordingExtractionQueue,
)

# ============================================================================
# Fixtures
# ============================================================================


@pytest.fixture
def mock_historical_adapters() -> list:
    """Provide mock historical data adapters."""
    return []


@pytest.fixture
def mock_on_cycles_extracted() -> Mock:
    """Provide mock callback for extracted cycles."""
    return Mock()


@pytest.fixture
def extraction_queue(
    mock_historical_adapters: list,
    mock_on_cycles_extracted: Mock,
) -> RecordingExtractionQueue:
    """Create a RecordingExtractionQueue instance for testing."""
    return RecordingExtractionQueue(
        device_id="sensor.test_device",
        entity_id="climate.living_room",
        historical_adapters=mock_historical_adapters,
        on_cycles_extracted=mock_on_cycles_extracted,
    )


@pytest.fixture
def sample_heating_cycles() -> list[HeatingCycle]:
    """Provide sample heating cycles for extraction."""
    start_time = datetime(2024, 1, 15, 8, 0, 0)
    return [
        HeatingCycle(
            device_id="sensor.test_device",
            start_time=start_time,
            end_time=start_time + timedelta(hours=1),
            target_temp=21.0,
            end_temp=20.5,
            start_temp=18.0,
            tariff_details=None,
        ),
        HeatingCycle(
            device_id="sensor.test_device",
            start_time=start_time + timedelta(hours=2),
            end_time=start_time + timedelta(hours=3),
            target_temp=21.0,
            end_temp=20.8,
            start_temp=19.5,
            tariff_details=None,
        ),
    ]


# ============================================================================
# Queue Population Tests
# ============================================================================


class TestRecordingExtractionQueuePopulation:
    """Test queue population functionality."""

    @pytest.mark.asyncio
    async def test_populate_queue_creates_period_tasks(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that populate_queue creates one task per DEFAULT_TASK_RANGE_DAYS window."""
        # GIVEN: 15-day range = ceil(15/7) = 3 tasks (default period = 7 days)
        start_date = date(2024, 1, 10)
        end_date = date(2024, 1, 24)

        # WHEN
        task_count = await extraction_queue.populate_queue(start_date, end_date)

        # THEN
        expected_count = 3  # Jan 10-16, Jan 17-23, Jan 24
        assert task_count == expected_count

    @pytest.mark.asyncio
    async def test_populate_queue_with_custom_task_range_days(
        self, mock_historical_adapters: list, mock_on_cycles_extracted: Mock
    ) -> None:
        """Test that task_range_days parameter controls the task period size."""
        # GIVEN: A queue with 3-day periods
        queue = RecordingExtractionQueue(
            device_id="sensor.test_device",
            entity_id="sensor.some_entity",
            historical_adapters=mock_historical_adapters,
            on_cycles_extracted=mock_on_cycles_extracted,
            task_range_days=3,
        )

        # WHEN: 10-day range → ceil(10/3) = 4 tasks
        task_count = await queue.populate_queue(date(2024, 1, 10), date(2024, 1, 19))

        # THEN
        assert task_count == 4
        tasks = list(queue._queue)
        # First task: Jan 10-12; second: Jan 13-15; third: Jan 16-18; fourth: Jan 19 (capped)
        assert tasks[0].start_date == date(2024, 1, 10)
        assert tasks[0].end_date == date(2024, 1, 12)
        assert tasks[3].start_date == date(2024, 1, 19)
        assert tasks[3].end_date == date(2024, 1, 19)  # capped at end_date

    @pytest.mark.asyncio
    async def test_populate_queue_with_single_day(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test populate_queue with single day (start_date == end_date)."""
        # GIVEN
        start_date = date(2024, 1, 15)
        end_date = date(2024, 1, 15)

        # WHEN
        task_count = await extraction_queue.populate_queue(start_date, end_date)

        # THEN
        assert task_count == 1

    @pytest.mark.asyncio
    async def test_populate_queue_clears_previous_queue(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that populate_queue clears any previous tasks."""
        # GIVEN: First population (1 weekly task)
        await extraction_queue.populate_queue(date(2024, 1, 1), date(2024, 1, 7))

        # WHEN: Second population (3 weekly tasks: Jan 10, 17, 24)
        task_count = await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        # THEN: Should only have new tasks (3 weeks), not accumulated
        assert task_count == 3

    @pytest.mark.asyncio
    async def test_populate_queue_resets_counters(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that populate_queue resets extracted/failed counters."""
        # GIVEN: Simulate previous extraction
        extraction_queue._extracted_count = 5
        extraction_queue._failed_count = 2

        # WHEN
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 15))

        # THEN: Counters should be reset
        assert extraction_queue._extracted_count == 0
        assert extraction_queue._failed_count == 0

    @pytest.mark.asyncio
    async def test_populate_queue_raises_if_already_running(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that populate_queue raises RuntimeError if extraction is running."""
        # GIVEN: Mark queue as running
        extraction_queue._is_running = True

        # WHEN/THEN
        with pytest.raises(RuntimeError, match="Cannot populate queue while extraction is running"):
            await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 15))

    @pytest.mark.asyncio
    async def test_populate_queue_all_tasks_in_pending_state(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that all newly created tasks are in PENDING state."""
        # GIVEN
        start_date = date(2024, 1, 10)
        end_date = date(2024, 1, 12)

        # WHEN
        await extraction_queue.populate_queue(start_date, end_date)

        # THEN
        # Access internal queue to verify task states
        for task in extraction_queue._queue:
            assert task.state == ExtractionTaskState.PENDING
            assert task.error is None


# ============================================================================
# Queue Execution Tests
# ============================================================================


class TestRecordingExtractionQueueExecution:
    """Test queue execution (run_queue)."""

    @pytest.mark.asyncio
    async def test_run_queue_executes_tasks_sequentially(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that run_queue executes tasks one at a time, not in parallel."""
        # GIVEN: 15-day range → 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        # Track execution order
        execution_order = []

        # Mock _extract_period to track order
        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            execution_order.append(start_date)
            await asyncio.sleep(0.01)  # Small delay to ensure sequential
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        # Should be in date order, one task per 7-day window
        expected_order = [
            date(2024, 1, 10),
            date(2024, 1, 17),
            date(2024, 1, 24),
        ]
        assert execution_order == expected_order

    @pytest.mark.asyncio
    async def test_run_queue_raises_if_already_running(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that run_queue raises if already running."""
        # GIVEN
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 12))
        extraction_queue._is_running = True

        # WHEN/THEN
        with pytest.raises(RuntimeError, match="Extraction queue is already running"):
            await extraction_queue.run_queue()

    @pytest.mark.asyncio
    async def test_run_queue_with_empty_queue(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test run_queue with empty queue completes without error."""
        # GIVEN: Don't populate queue (it's empty)

        # WHEN/THEN: Should complete without error
        await extraction_queue.run_queue()

    @pytest.mark.asyncio
    async def test_run_queue_calls_callback_after_each_extraction(
        self,
        extraction_queue: RecordingExtractionQueue,
        mock_on_cycles_extracted: Mock,
        sample_heating_cycles: list[HeatingCycle],
    ) -> None:
        """Test that callback is invoked after each week's extraction."""
        # GIVEN: 15-day range → 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        # Make _extract_period return cycles for 2 of the 3 tasks
        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            if start_date == date(2024, 1, 10):
                return sample_heating_cycles[:1]
            elif start_date == date(2024, 1, 17):
                return sample_heating_cycles[1:]
            return []

        extraction_queue._extract_period = mock_extract_period
        mock_on_cycles_extracted.reset_mock()

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Callback should be called twice (for weeks with cycles)
        assert mock_on_cycles_extracted.call_count == 2

    @pytest.mark.asyncio
    async def test_run_queue_skips_callback_if_no_cycles_extracted(
        self,
        extraction_queue: RecordingExtractionQueue,
        mock_on_cycles_extracted: Mock,
    ) -> None:
        """Test that callback is not called when week has no cycles."""
        # GIVEN: Single weekly task
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 12))

        # _extract_period returns empty list
        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            return []

        extraction_queue._extract_period = mock_extract_period
        mock_on_cycles_extracted.reset_mock()

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Callback should never be called
        mock_on_cycles_extracted.assert_not_called()

    @pytest.mark.asyncio
    async def test_run_queue_does_not_block_ha_main_thread(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that run_queue yields control to event loop (asyncio.sleep(0))."""
        # GIVEN
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 12))

        # Track if control was yielded
        yield_detected = False

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            nonlocal yield_detected
            # This task should be able to run while extraction is ongoing
            yield_detected = True
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN/THEN
        # Should complete without blocking
        await extraction_queue.run_queue()
        assert yield_detected

    @pytest.mark.asyncio
    async def test_run_queue_increments_extracted_count(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that extracted_count increments for each successful extraction."""
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        assert extraction_queue._extracted_count == 3

    @pytest.mark.asyncio
    async def test_run_queue_increments_failed_count_on_error(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that failed_count increments when extraction raises exception."""
        # GIVEN: 3 weekly tasks
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            raise ValueError("Test extraction error")

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        assert extraction_queue._failed_count == 3
        assert extraction_queue._extracted_count == 0


# ============================================================================
# Queue Cancellation Tests
# ============================================================================


class TestRecordingExtractionQueueCancellation:
    """Test queue cancellation functionality."""

    @pytest.mark.asyncio
    async def test_cancel_queue_stops_extraction(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that cancel_queue stops processing remaining tasks."""
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        processing_count = 0

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            nonlocal processing_count
            processing_count += 1
            # After first task, request cancellation
            if processing_count == 1:
                await extraction_queue.cancel_queue()
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Should have processed only the first task before cancelling
        assert processing_count == 1

    @pytest.mark.asyncio
    async def test_cancel_queue_preserves_completed_tasks(
        self,
        extraction_queue: RecordingExtractionQueue,
        sample_heating_cycles: list[HeatingCycle],
    ) -> None:
        """Test that cancelled queue preserves count of completed tasks."""
        # GIVEN: 5 weekly tasks (Jan 1, 8, 15, 22, 29)
        await extraction_queue.populate_queue(date(2024, 1, 1), date(2024, 1, 29))

        processed = 0

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            nonlocal processed
            processed += 1
            if processed == 3:
                asyncio.create_task(extraction_queue.cancel_queue())
            return sample_heating_cycles if processed <= 3 else []

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        assert extraction_queue._extracted_count == 3
        assert extraction_queue._cancel_requested is True

    @pytest.mark.asyncio
    async def test_cancel_queue_multiple_calls_safe(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that calling cancel_queue multiple times is safe."""
        # WHEN/THEN: Should not raise
        await extraction_queue.cancel_queue()
        await extraction_queue.cancel_queue()
        await extraction_queue.cancel_queue()


# ============================================================================
# Progress Tracking Tests
# ============================================================================


class TestRecordingExtractionQueueProgress:
    """Test progress tracking functionality."""

    @pytest.mark.asyncio
    async def test_get_progress_returns_tuple(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that get_progress returns correct tuple format."""
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        # WHEN
        extracted, total, is_running = await extraction_queue.get_progress()

        # THEN
        assert isinstance(extracted, int)
        assert isinstance(total, int)
        assert isinstance(is_running, bool)
        assert extracted == 0
        assert total == 3
        assert is_running is False

    @pytest.mark.asyncio
    async def test_get_progress_during_extraction(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test get_progress while extraction is running."""
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        is_running_during = None
        task_counter = 0

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            nonlocal is_running_during, task_counter
            task_counter += 1
            # Check progress during extraction of task 2
            if task_counter == 2:
                _, _, is_running_during = await extraction_queue.get_progress()
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        # During extraction, is_running should be True
        assert is_running_during is True

    @pytest.mark.asyncio
    async def test_get_progress_after_completion(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test get_progress after queue completes."""
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        extracted, total, is_running = await extraction_queue.get_progress()
        assert extracted == 3
        assert total == 3
        assert is_running is False

    @pytest.mark.asyncio
    async def test_get_progress_total_count_includes_remaining(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that total count includes completed + failed + remaining."""
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        # Manually set state
        extraction_queue._extracted_count = 2
        extraction_queue._failed_count = 1
        # Queue still has all 3 items (no extraction has run)

        # WHEN
        extracted, total, _ = await extraction_queue.get_progress()

        # THEN
        # Total = extracted_count + failed_count + queue_length = 2 + 1 + 3 = 6
        assert extracted == 2
        assert total == 6  # 2 extracted + 1 failed + 3 remaining in queue


# ============================================================================
# Error Handling Tests
# ============================================================================


class TestRecordingExtractionQueueErrorHandling:
    """Test error handling in queue execution."""

    @pytest.mark.asyncio
    async def test_queue_continues_on_single_task_failure(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that queue continues processing after a task fails."""
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        failed_dates = []

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            if start_date == date(2024, 1, 17):
                failed_dates.append((start_date, end_date))
                raise ValueError("Extraction error for this week")
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        # Should have processed all 3 weeks, 1 failed, 2 succeeded
        assert extraction_queue._extracted_count == 2
        assert extraction_queue._failed_count == 1
        # The failed week is tried again day by day, and its first day fails again
        assert failed_dates == [
            (date(2024, 1, 17), date(2024, 1, 23)),
            (date(2024, 1, 17), date(2024, 1, 17)),
        ]

    @pytest.mark.asyncio
    async def test_queue_logs_error_on_failure(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that errors are logged when extraction fails."""
        # GIVEN
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 11))

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            raise TimeoutError("Recorder timeout")

        extraction_queue._extract_period = mock_extract_period

        # WHEN/THEN: Should complete without raising, but log error
        with patch(
            "custom_components.intelligent_heating_pilot.infrastructure.adapters.recording_extraction_queue._LOGGER"
        ) as mock_logger:
            await extraction_queue.run_queue()
            # Verify error was logged
            assert mock_logger.warning.called

    @pytest.mark.asyncio
    async def test_queue_is_running_flag_reset_on_completion(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that _is_running flag is reset after queue completes."""
        # GIVEN
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 11))

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        assert extraction_queue._is_running is False

    @pytest.mark.asyncio
    async def test_queue_is_running_flag_reset_even_on_error(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that _is_running flag is reset even if exception occurs."""
        # GIVEN
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 11))

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            raise RuntimeError("Unexpected error")

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Flag should be reset even after error
        assert extraction_queue._is_running is False


# ============================================================================
# State Consistency Tests
# ============================================================================


class TestRecordingExtractionQueueStateConsistency:
    """Test that queue maintains consistent state."""

    @pytest.mark.asyncio
    async def test_multiple_populate_and_run_cycles(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that queue can be populated and run multiple times."""

        # GIVEN
        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN/THEN: Run extraction twice
        # 3 weekly tasks: Jan 10, Jan 17, Jan 24
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))
        await extraction_queue.run_queue()
        assert extraction_queue._extracted_count == 3

        # Second run: populate with different range (5 weekly tasks: Feb 1, 8, 15, 22, 29)
        await extraction_queue.populate_queue(date(2024, 2, 1), date(2024, 2, 29))
        await extraction_queue.run_queue()
        assert (
            extraction_queue._extracted_count == 5
        )  # counter reset on populate; 5 new extractions

    @pytest.mark.asyncio
    async def test_queue_state_after_cancellation(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test queue state is consistent after cancellation."""
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        async def mock_extract_period(start_date: date, end_date: date) -> list[HeatingCycle]:
            if start_date == date(2024, 1, 17):
                await extraction_queue.cancel_queue()
            return []

        extraction_queue._extract_period = mock_extract_period

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        assert extraction_queue._is_running is False  # Flag should be reset
        assert extraction_queue._cancel_requested is True  # Flag should be set

    @pytest.mark.asyncio
    async def test_extract_period_not_called_when_queue_empty(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Test that _extract_period is never called when queue is empty."""
        # GIVEN
        mock_extract_period = AsyncMock()
        extraction_queue._extract_period = mock_extract_period

        # WHEN: Run queue without populating (empty queue)
        await extraction_queue.run_queue()

        # THEN
        mock_extract_period.assert_not_called()


# ============================================================================
# Critical Sequential Execution Tests (TDD Reinforcement)
# ============================================================================


class TestRecordingExtractionQueueSequentialityValidation:
    """Critical tests to VALIDATE true sequential execution (not just mocked order)."""

    @pytest.mark.asyncio
    async def test_sequential_execution_with_timing_verification(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Validate REAL sequential execution by tracking start and completion times.

        CRITICAL TEST: If implementation runs tasks in parallel, this will FAIL.
        Each task MUST complete before next one starts.
        """
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        execution_timeline = []

        async def mock_extract_with_timing(start_date: date, end_date: date) -> list[HeatingCycle]:
            """Track when each task starts and ends."""
            execution_timeline.append(("start", start_date))
            await asyncio.sleep(0.01)  # Simulate work (important for parallelism detection)
            execution_timeline.append(("end", start_date))
            return []

        extraction_queue._extract_period = mock_extract_with_timing

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Verify STRICT sequential pattern
        # Pattern MUST be: start_w1, end_w1, start_w2, end_w2, start_w3, end_w3
        # If parallel: start_w1, start_w2, start_w3, end_w1, end_w2, end_w3 ❌ FAILS THIS TEST
        expected_timeline = [
            ("start", date(2024, 1, 10)),
            ("end", date(2024, 1, 10)),
            ("start", date(2024, 1, 17)),
            ("end", date(2024, 1, 17)),
            ("start", date(2024, 1, 24)),
            ("end", date(2024, 1, 24)),
        ]
        assert execution_timeline == expected_timeline, (
            f"Tasks must be sequential (start→end→start→end→...). Got: {execution_timeline}"
        )

    @pytest.mark.asyncio
    async def test_no_overlapping_task_execution(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Verify that no two tasks execute simultaneously (strict serialization).

        This detects if implementation uses asyncio.gather or similar parallel approaches.
        """
        # GIVEN: 3 weekly tasks (Jan 10, Jan 17, Jan 24)
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        active_tasks = []
        max_concurrent = 0

        async def mock_extract_track_concurrency(
            start_date: date, end_date: date
        ) -> list[HeatingCycle]:
            nonlocal max_concurrent
            active_tasks.append(start_date)
            current_concurrent = len(active_tasks)
            max_concurrent = max(max_concurrent, current_concurrent)

            await asyncio.sleep(0.01)

            active_tasks.remove(start_date)
            return []

        extraction_queue._extract_period = mock_extract_track_concurrency

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Never more than 1 task active at a time
        assert max_concurrent == 1, (
            f"Tasks must NOT overlap. Maximum concurrent tasks was {max_concurrent}, expected 1"
        )

    @pytest.mark.asyncio
    async def test_tasks_execute_in_queued_order(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Verify tasks execute in the exact order they were queued.

        This validates FIFO semantics: first populated task must execute first.
        """
        # GIVEN: 5 weekly tasks (Jan 1, 8, 15, 22, 29)
        await extraction_queue.populate_queue(date(2024, 1, 1), date(2024, 1, 29))

        execution_order = []

        async def mock_extract_track_order(start_date: date, end_date: date) -> list[HeatingCycle]:
            execution_order.append(start_date)
            return []

        extraction_queue._extract_period = mock_extract_track_order

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Exact order, not shuffled or randomized
        expected_order = [
            date(2024, 1, 1),
            date(2024, 1, 8),
            date(2024, 1, 15),
            date(2024, 1, 22),
            date(2024, 1, 29),
        ]
        assert execution_order == expected_order, (
            f"Tasks must execute in queue order (FIFO). "
            f"Expected: {expected_order}, Got: {execution_order}"
        )


# ============================================================================
# Callback Validation Tests (TDD Reinforcement)
# ============================================================================


class TestRecordingExtractionQueueCallbackValidation:
    """Critical tests to VALIDATE callback receives correct cycles with correct dates."""

    @pytest.mark.asyncio
    async def test_callback_receives_correct_cycles_for_each_date(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Verify callback receives the EXACT cycles extracted for each date.

        CRITICAL: Callback must NOT mix cycles from different dates.
        """
        callbacks_received = []

        def on_cycles(cycles: list[HeatingCycle]) -> None:
            """Track what cycles callback received (synchronous)."""
            callbacks_received.append(list(cycles))

        extraction_queue._on_cycles_extracted = on_cycles

        # GIVEN: Create mock cycles with date markers in their contents
        cycle_jan10_a = HeatingCycle(
            device_id="sensor.test_device",
            start_time=datetime(2024, 1, 10, 8, 0),
            end_time=datetime(2024, 1, 10, 9, 0),
            target_temp=21.0,
            end_temp=20.5,
            start_temp=18.0,
            tariff_details=None,
        )
        cycle_jan10_b = HeatingCycle(
            device_id="sensor.test_device",
            start_time=datetime(2024, 1, 10, 10, 0),
            end_time=datetime(2024, 1, 10, 11, 0),
            target_temp=21.0,
            end_temp=20.6,
            start_temp=18.5,
            tariff_details=None,
        )
        cycle_jan11 = HeatingCycle(
            device_id="sensor.test_device",
            start_time=datetime(2024, 1, 11, 8, 0),
            end_time=datetime(2024, 1, 11, 9, 0),
            target_temp=21.0,
            end_temp=20.7,
            start_temp=18.2,
            tariff_details=None,
        )

        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 17))

        async def mock_extract_returns_cycles(
            start_date: date, end_date: date
        ) -> list[HeatingCycle]:
            if start_date == date(2024, 1, 10):
                return [cycle_jan10_a, cycle_jan10_b]
            elif start_date == date(2024, 1, 17):
                return [cycle_jan11]
            return []

        extraction_queue._extract_period = mock_extract_returns_cycles

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Callback received correct cycles in order
        assert len(callbacks_received) == 2, (
            f"Expected 2 callback invocations, got {len(callbacks_received)}"
        )

        # First callback: Jan 10 cycles
        assert len(callbacks_received[0]) == 2, (
            f"First callback should have 2 cycles, got {len(callbacks_received[0])}"
        )
        assert callbacks_received[0][0] == cycle_jan10_a
        assert callbacks_received[0][1] == cycle_jan10_b

        # Second callback: Jan 11 cycles
        assert len(callbacks_received[1]) == 1, (
            f"Second callback should have 1 cycle, got {len(callbacks_received[1])}"
        )
        assert callbacks_received[1][0] == cycle_jan11

    @pytest.mark.asyncio
    async def test_callback_not_invoked_for_empty_extraction_days(
        self,
        extraction_queue: RecordingExtractionQueue,
        mock_on_cycles_extracted: Mock,
    ) -> None:
        """Verify callback is ONLY invoked when cycles are actually extracted.

        Days with no cycles should NOT trigger callback (empty list not passed).
        """
        await extraction_queue.populate_queue(date(2024, 1, 10), date(2024, 1, 24))

        async def mock_extract_sparse(start_date: date, end_date: date) -> list[HeatingCycle]:
            """Only second week (Jan 17) has cycles; others are empty."""
            if start_date == date(2024, 1, 17):
                return [
                    HeatingCycle(
                        device_id="sensor.test_device",
                        start_time=datetime(2024, 1, 17, 8, 0),
                        end_time=datetime(2024, 1, 17, 9, 0),
                        target_temp=21.0,
                        end_temp=20.5,
                        start_temp=18.0,
                        tariff_details=None,
                    )
                ]
            return []  # Jan 10 and Jan 24 weeks have no cycles

        extraction_queue._extract_period = mock_extract_sparse
        mock_on_cycles_extracted.reset_mock()

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Callback invoked exactly once (only for Jan 11)
        assert mock_on_cycles_extracted.call_count == 1, (
            f"Callback should be invoked for 1 day with cycles, "
            f"got {mock_on_cycles_extracted.call_count} invocations"
        )

        # Verify the call received 1 cycle
        call_args = mock_on_cycles_extracted.call_args[0]
        cycles_passed = call_args[0]
        assert len(cycles_passed) == 1


# ============================================================================
# Cancellation Validation Tests (TDD Reinforcement)
# ============================================================================


class TestRecordingExtractionQueueCancellationValidation:
    """Critical tests to VALIDATE cancellation truly stops the queue."""

    @pytest.mark.asyncio
    async def test_cancellation_stops_at_task_boundary(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Verify cancellation stops cleanly at task boundaries (no partial tasks).

        CRITICAL: Current task must complete, but no new task should start.
        """
        # GIVEN: 5 weekly tasks (Jan 1, 8, 15, 22, 29)
        await extraction_queue.populate_queue(date(2024, 1, 1), date(2024, 1, 29))

        task_executions = []

        async def mock_extract_cancel_on_third(
            start_date: date, end_date: date
        ) -> list[HeatingCycle]:
            task_executions.append(start_date)

            # Request cancellation after third task
            if len(task_executions) == 3:
                await extraction_queue.cancel_queue()

            return []

        extraction_queue._extract_period = mock_extract_cancel_on_third

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Should have processed exactly 3 tasks before stopping
        assert len(task_executions) == 3, (
            f"Expected 3 tasks executed before cancellation, got {len(task_executions)}"
        )
        assert task_executions == [date(2024, 1, 1), date(2024, 1, 8), date(2024, 1, 15)]

    @pytest.mark.asyncio
    async def test_cancellation_with_partial_extraction_preserves_count(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Verify extraction count is accurate even after cancellation.

        If 2 of 5 tasks completed before cancel, extracted_count must be 2.
        """
        # GIVEN: 5 weekly tasks (Jan 1, 8, 15, 22, 29)
        await extraction_queue.populate_queue(date(2024, 1, 1), date(2024, 1, 29))

        processed = 0

        async def mock_extract_cancel_early(start_date: date, end_date: date) -> list[HeatingCycle]:
            nonlocal processed
            processed += 1

            # Request cancel after 2nd task
            if processed == 2:
                asyncio.create_task(extraction_queue.cancel_queue())

            return []

        extraction_queue._extract_period = mock_extract_cancel_early

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        assert extraction_queue._extracted_count == 2, (
            f"Extracted count should be 2 (tasks completed before cancel), "
            f"got {extraction_queue._extracted_count}"
        )
        assert extraction_queue._failed_count == 0
        assert extraction_queue._cancel_requested is True


# ============================================================================
# Progress Tracking Accuracy Tests (TDD Reinforcement)
# ============================================================================


class TestRecordingExtractionQueueProgressAccuracy:
    """Critical tests to VALIDATE progress counters are accurate."""

    @pytest.mark.asyncio
    async def test_progress_total_count_accuracy_during_extraction(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Verify total count remains accurate throughout extraction.

        total = extracted + failed + remaining_in_queue
        """
        # GIVEN: 6 weekly tasks (Jan 1, 8, 15, 22, 29, Feb 5)
        await extraction_queue.populate_queue(date(2024, 1, 1), date(2024, 2, 5))

        async def mock_extract_simple(start_date: date, end_date: date) -> list[HeatingCycle]:
            # Simple mock that returns empty cycles
            return []

        extraction_queue._extract_period = mock_extract_simple

        # WHEN
        await extraction_queue.run_queue()

        # THEN: Verify final state is accurate
        extracted, total, is_running = await extraction_queue.get_progress()

        # All 6 tasks should be extracted (6 extracted + 0 failed + 0 remaining = 6 total)
        assert extracted == 6, f"Expected 6 extracted tasks, got {extracted}"
        assert total == 6, f"Expected total count of 6, got {total}"
        assert is_running is False, "Queue should not be running after completion"

        # Verify counters directly
        assert extraction_queue._extracted_count == 6
        assert extraction_queue._failed_count == 0

    @pytest.mark.asyncio
    async def test_progress_count_survives_partial_failures(
        self, extraction_queue: RecordingExtractionQueue
    ) -> None:
        """Verify progress is accurate when some extractions fail.

        GIVEN: 6 weekly tasks, 2 fail
        EXPECTED: extracted=4, failed=2, total=6
        """
        # GIVEN: 6 weekly tasks (Jan 1, 8, 15, 22, 29, Feb 5)
        await extraction_queue.populate_queue(date(2024, 1, 1), date(2024, 2, 5))

        failure_dates = {date(2024, 1, 8), date(2024, 1, 29)}

        async def mock_extract_with_failures(
            start_date: date, end_date: date
        ) -> list[HeatingCycle]:
            if start_date in failure_dates:
                raise ValueError(f"Extraction failed for {start_date}")
            return []

        extraction_queue._extract_period = mock_extract_with_failures

        # WHEN
        await extraction_queue.run_queue()

        # THEN
        assert extraction_queue._extracted_count == 4, (
            f"Expected 4 successful extractions, got {extraction_queue._extracted_count}"
        )
        assert extraction_queue._failed_count == 2, (
            f"Expected 2 failed extractions, got {extraction_queue._failed_count}"
        )

        # Progress should reflect this
        extracted, total, is_running = await extraction_queue.get_progress()
        assert extracted == 4
        assert total == 6  # 4 + 2 + 0
        assert is_running is False

    @pytest.mark.asyncio
    async def test_on_period_explored_called_even_on_failure(self) -> None:
        """Verify on_period_explored is called for failed periods, not just successful ones.

        REGRESSION: Before this fix, failed/empty periods were never marked as explored,
        causing them to be retried on every HA restart indefinitely. This is critical
        for periods where the Recorder has purged data (beyond purge_keep_days) — they
        would generate a MissingHistoryError but still need to be marked as explored.
        """
        on_period_explored_calls: list[tuple[date, date]] = []

        async def capture_explored(start: date, end: date) -> None:
            on_period_explored_calls.append((start, end))

        queue = RecordingExtractionQueue(
            device_id="climate.test",
            entity_id="climate.vtherm",
            historical_adapters=[],
            on_cycles_extracted=None,
            on_period_explored=capture_explored,
            task_range_days=7,
        )

        start_date = date(2024, 1, 1)
        end_date = date(2024, 1, 7)
        await queue.populate_queue(start_date, end_date)

        # Mock _extract_period to raise MissingHistoryError (simulates Recorder returning no data)
        async def failing_extract(s: date, e: date) -> list:
            raise MissingHistoryError("missing REQUIRED data keys: indoor_temperature")

        queue._extract_period = failing_extract

        # WHEN: run queue
        await queue.run_queue()

        # THEN: on_period_explored was called despite the failure
        assert len(on_period_explored_calls) == 1, (
            f"Expected on_period_explored called once for the failed period, "
            f"got {len(on_period_explored_calls)} calls. "
            "Failed periods must be marked as explored to prevent infinite retries on restart."
        )
        assert on_period_explored_calls[0] == (start_date, end_date)

        # AND: the failure is counted
        assert queue._failed_count == 1


# ============================================================================
# History Read Failures (#187)
# ============================================================================


def _failing_adapter(error: BaseException) -> Mock:
    """Build a historical adapter whose single-query read raises ``error``."""
    adapter = Mock()
    adapter.fetch_all_historical_data = AsyncMock(side_effect=error)
    return adapter


def _empty_adapter() -> Mock:
    """Build a historical adapter whose read succeeds with no data (purged period)."""
    adapter = Mock()
    adapter.fetch_all_historical_data = AsyncMock(return_value=HistoricalDataSet(data={}))
    return adapter


def _queue_with(
    adapters: list,
    service: Mock,
    explored: list[tuple[date, date]],
    semaphore: asyncio.Semaphore | None = None,
) -> RecordingExtractionQueue:
    """Build a queue recording every period it marks explored."""

    async def capture_explored(start: date, end: date) -> None:
        explored.append((start, end))

    return RecordingExtractionQueue(
        device_id="climate.test",
        entity_id="climate.vtherm",
        historical_adapters=adapters,
        heating_cycle_service=service,
        on_period_explored=capture_explored,
        task_range_days=7,
        extraction_semaphore=semaphore,
    )


class TestRecordingExtractionQueueHistoryReadFailures:
    """A failed history read must leave its period unexplored so it is retried."""

    @pytest.mark.asyncio
    async def test_extract_period_raises_history_fetch_error_on_adapter_failure(self) -> None:
        """An adapter failure fails the whole period before any cycle extraction."""
        service = Mock()
        service.extract_heating_cycles = AsyncMock(return_value=[])
        queue = _queue_with([_failing_adapter(ValueError("Recorder timeout"))], service, [])

        with pytest.raises(HistoryFetchError):
            await queue._extract_period(date(2024, 1, 1), date(2024, 1, 7))

        service.extract_heating_cycles.assert_not_called()

    @pytest.mark.asyncio
    async def test_failed_read_leaves_period_unexplored(self) -> None:
        """The failed period is counted as failed and not marked explored."""
        explored: list[tuple[date, date]] = []
        service = Mock()
        service.extract_heating_cycles = AsyncMock(return_value=[])
        queue = _queue_with([_failing_adapter(ValueError("Recorder timeout"))], service, explored)
        await queue.populate_queue(date(2024, 1, 1), date(2024, 1, 7))

        await queue.run_queue()

        assert explored == []
        assert queue._failed_count == 1
        assert queue._extracted_count == 0

    @pytest.mark.asyncio
    async def test_failed_read_does_not_stop_following_periods(self) -> None:
        """Only the failed period is left unexplored; the next ones are still extracted."""
        explored: list[tuple[date, date]] = []
        adapter = Mock()
        adapter.fetch_all_historical_data = AsyncMock(
            side_effect=[ValueError("Recorder timeout"), HistoricalDataSet(data={})]
        )
        service = Mock()
        service.extract_heating_cycles = AsyncMock(return_value=[])
        queue = _queue_with([adapter], service, explored)
        await queue.populate_queue(date(2024, 1, 1), date(2024, 1, 14))

        await queue.run_queue()

        assert explored == [(date(2024, 1, 8), date(2024, 1, 14))]
        assert queue._failed_count == 1

    @pytest.mark.asyncio
    async def test_failure_of_any_adapter_fails_the_period(self) -> None:
        """A successful VTherm read does not hide another adapter's failure."""
        explored: list[tuple[date, date]] = []
        service = Mock()
        service.extract_heating_cycles = AsyncMock(return_value=[])
        queue = _queue_with(
            [_empty_adapter(), _failing_adapter(RuntimeError("DB closed"))], service, explored
        )
        await queue.populate_queue(date(2024, 1, 1), date(2024, 1, 7))

        await queue.run_queue()

        assert explored == []
        service.extract_heating_cycles.assert_not_called()

    @pytest.mark.asyncio
    async def test_extraction_failure_on_read_history_marks_period_explored(self) -> None:
        """A purged period (read succeeds, extraction rejects it) still ends the backfill."""
        explored: list[tuple[date, date]] = []
        service = Mock()
        service.extract_heating_cycles = AsyncMock(
            side_effect=MissingHistoryError("Missing critical historical data keys")
        )
        queue = _queue_with([_empty_adapter()], service, explored)
        await queue.populate_queue(date(2024, 1, 1), date(2024, 1, 7))

        await queue.run_queue()

        assert explored == [(date(2024, 1, 1), date(2024, 1, 7))]
        assert queue._failed_count == 1

    @pytest.mark.asyncio
    async def test_cancelled_read_propagates_and_leaves_period_unexplored(self) -> None:
        """A shutdown during a read stops the queue without marking the period."""
        explored: list[tuple[date, date]] = []
        semaphore = asyncio.Semaphore(1)
        service = Mock()
        service.extract_heating_cycles = AsyncMock(return_value=[])
        queue = _queue_with(
            [_failing_adapter(asyncio.CancelledError())], service, explored, semaphore
        )
        await queue.populate_queue(date(2024, 1, 1), date(2024, 1, 14))

        with pytest.raises(asyncio.CancelledError):
            await queue.run_queue()

        assert explored == []
        assert queue._is_running is False
        assert not semaphore.locked()


def _temperature_only_adapter() -> Mock:
    """Build an adapter for a climate that records temperatures but never hvac_action."""
    when = datetime(2024, 1, 1, 8, 0)
    adapter = Mock()
    adapter.fetch_all_historical_data = AsyncMock(
        return_value=HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    HistoricalMeasurement(
                        timestamp=when, value=19.0, attributes={}, entity_id="climate.trv"
                    )
                ],
                HistoricalDataKey.TARGET_TEMP: [
                    HistoricalMeasurement(
                        timestamp=when, value=21.0, attributes={}, entity_id="climate.trv"
                    )
                ],
            }
        )
    )
    return adapter


class TestClimateWithoutHvacAction:
    """A climate that never publishes hvac_action is preheated but cannot be learned from (#252)."""

    @pytest.mark.asyncio
    async def test_no_cycle_is_extracted_and_no_error_is_raised(self) -> None:
        service = Mock()
        service.extract_heating_cycles = AsyncMock(return_value=[])
        queue = _queue_with([_temperature_only_adapter()], service, [])

        cycles = await queue._extract_period(date(2024, 1, 1), date(2024, 1, 7))

        assert cycles == []
        service.extract_heating_cycles.assert_not_called()

    @pytest.mark.asyncio
    async def test_the_periods_are_explored_and_none_counts_as_failed(self) -> None:
        explored: list[tuple[date, date]] = []
        service = Mock()
        service.extract_heating_cycles = AsyncMock(return_value=[])
        queue = _queue_with([_temperature_only_adapter()], service, explored)
        await queue.populate_queue(date(2024, 1, 1), date(2024, 1, 14))

        await queue.run_queue()

        assert len(explored) == 2
        assert queue._failed_count == 0

    @pytest.mark.asyncio
    async def test_one_warning_explains_why_and_is_not_repeated(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        service = Mock()
        queue = _queue_with([_temperature_only_adapter()], service, [])

        with caplog.at_level(logging.WARNING):
            await queue._extract_period(date(2024, 1, 1), date(2024, 1, 7))
            await queue._extract_period(date(2024, 1, 8), date(2024, 1, 14))

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        assert "hvac_action" in warnings[0].getMessage()
        assert "climate.vtherm" in warnings[0].getMessage()
        assert not [r for r in caplog.records if r.levelno >= logging.ERROR]

    @pytest.mark.asyncio
    async def test_a_period_without_any_history_still_goes_through_the_service(self) -> None:
        service = Mock()
        service.extract_heating_cycles = AsyncMock(return_value=[])
        queue = _queue_with([_empty_adapter()], service, [])

        await queue._extract_period(date(2024, 1, 1), date(2024, 1, 7))

        service.extract_heating_cycles.assert_called_once()


# ============================================================================
# Days Explored Without Their Cycles (#352)
# ============================================================================

FIRST, MIDDLE, LAST = date(2026, 11, 28), date(2026, 11, 29), date(2026, 11, 30)


class TestDaysAreExploredOnlyOnceTheirCyclesAreStored:
    """An explored day is never read again, so an error must not mark it explored."""

    @staticmethod
    def _queue(
        extract: Mock, explored: list[tuple[date, date]], stored: AsyncMock
    ) -> RecordingExtractionQueue:
        async def capture_explored(start: date, end: date) -> None:
            explored.append((start, end))

        queue = RecordingExtractionQueue(
            device_id="entry_id",
            entity_id="climate.mezzanine",
            historical_adapters=[],
            on_cycles_extracted=stored,
            on_period_explored=capture_explored,
            task_range_days=3,
            device_name=lambda: "Mezzanine",
        )
        queue._extract_period = extract
        return queue

    @pytest.mark.asyncio
    async def test_a_storage_failure_leaves_the_period_unexplored(
        self, sample_heating_cycles: list[HeatingCycle]
    ) -> None:
        explored: list[tuple[date, date]] = []
        extract = AsyncMock(return_value=sample_heating_cycles)
        queue = self._queue(extract, explored, AsyncMock(side_effect=OSError("disk full")))
        await queue.populate_queue(FIRST, LAST)

        await queue.run_queue()

        assert explored == []
        assert queue.unexplored_days == (FIRST, MIDDLE, LAST)
        assert await queue.get_progress() == (0, 1, False)
        # Reading the history again would not help the storage
        extract.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_one_failing_day_does_not_cost_its_neighbours(
        self, sample_heating_cycles: list[HeatingCycle], caplog: pytest.LogCaptureFixture
    ) -> None:
        explored: list[tuple[date, date]] = []
        stored = AsyncMock()

        async def extract(start: date, end: date) -> list[HeatingCycle]:
            if start <= MIDDLE <= end:
                raise RuntimeError("unexpected reading")
            return sample_heating_cycles

        queue = self._queue(extract, explored, stored)
        await queue.populate_queue(FIRST, LAST)

        with caplog.at_level(logging.WARNING):
            await queue.run_queue()

        assert explored == [(FIRST, FIRST), (LAST, LAST)]
        assert queue.unexplored_days == (MIDDLE,)
        assert stored.await_count == 2
        assert "[Mezzanine] 2026-11-29 to 2026-11-29 left unexplored" in caplog.text

    @pytest.mark.asyncio
    async def test_a_transient_error_costs_nothing(self) -> None:
        explored: list[tuple[date, date]] = []
        extract = AsyncMock(side_effect=[RuntimeError("busy"), [], [], []])
        queue = self._queue(extract, explored, AsyncMock())
        await queue.populate_queue(FIRST, LAST)

        await queue.run_queue()

        assert explored == [(FIRST, FIRST), (MIDDLE, MIDDLE), (LAST, LAST)]
        assert queue.unexplored_days == ()
        assert await queue.get_progress() == (1, 1, False)

    @pytest.mark.asyncio
    async def test_a_purged_period_is_explored_with_a_warning(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        explored: list[tuple[date, date]] = []
        extract = AsyncMock(side_effect=MissingHistoryError("no indoor temperature"))
        queue = self._queue(extract, explored, AsyncMock())
        await queue.populate_queue(FIRST, LAST)

        with caplog.at_level(logging.WARNING):
            await queue.run_queue()

        assert explored == [(FIRST, LAST)]
        assert queue.unexplored_days == ()
        extract.assert_awaited_once()
        assert "[Mezzanine] No usable history from 2026-11-28 to 2026-11-30" in caplog.text

    @pytest.mark.asyncio
    async def test_a_cancelled_queue_stops_between_days(self) -> None:
        explored: list[tuple[date, date]] = []

        async def extract(start: date, end: date) -> list[HeatingCycle]:
            if start < end:
                raise RuntimeError("bad week")
            await queue.cancel_queue()
            return []

        queue = self._queue(extract, explored, AsyncMock())
        await queue.populate_queue(FIRST, LAST)

        await queue.run_queue()

        assert explored == [(FIRST, FIRST)]
