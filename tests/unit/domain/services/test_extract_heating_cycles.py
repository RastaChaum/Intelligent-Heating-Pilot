"""Integration tests for HeatingCycleService.extract_heating_cycles method."""

from datetime import datetime, timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.services.heating_cycle_service import (
    HeatingCycleService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating import HeatingCycle
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)


def m(
    timestamp: datetime,
    value: float | str | bool,
    hvac_action: str | None = None,
    hvac_mode: str | None = None,
    device_id: str = "test.device",
    preset_mode: str | None = None,
) -> HistoricalMeasurement:
    """Helper to create HistoricalMeasurement with optional climate attributes."""
    attrs = {}
    if hvac_action:
        attrs["hvac_action"] = hvac_action
    if hvac_mode:
        attrs["hvac_mode"] = hvac_mode
    if preset_mode:
        attrs["preset_mode"] = preset_mode
    return HistoricalMeasurement(timestamp, value, attrs, device_id)


@pytest.fixture
def service():
    """Create HeatingCycleService for testing."""
    return HeatingCycleService(
        temp_delta_threshold=0.5,
        cycle_split_duration_minutes=0,
        min_cycle_duration_minutes=5,
        max_cycle_duration_minutes=300,
    )


@pytest.fixture
def service_with_splitting():
    """Create HeatingCycleService with cycle splitting enabled."""
    return HeatingCycleService(
        temp_delta_threshold=0.5,
        cycle_split_duration_minutes=30,  # Split cycles longer than 30 minutes
        min_cycle_duration_minutes=5,
        max_cycle_duration_minutes=300,
    )


@pytest.fixture
def base_time():
    """Base timestamp for tests."""
    return datetime(2024, 1, 1, 12, 0, 0)


class TestExtractSingleHeatingCycle:
    """Test extraction of a single complete heating cycle."""

    @pytest.mark.asyncio
    async def test_single_cycle_start_to_end(self, service, base_time):
        """Given a single heating cycle from start to end, extracts one HeatingCycle."""
        # Build timeline: start -> heat for 30 min -> reach target -> stop
        # Threshold is 0.5°C, so cycle ends when indoor >= (target - 0.5)
        t0 = base_time
        t1 = t0 + timedelta(minutes=10)  # Mode ON, heating active, temp below target
        t2 = t0 + timedelta(minutes=25)  # Still heating, temp at 19.2°C (below 19.5 threshold)
        t3 = t0 + timedelta(minutes=35)  # Reached target threshold, heating stops
        t4 = t0 + timedelta(minutes=45)  # After cycle ends

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),  # 20.0 - 19.0 = 1.0 > 0.5 threshold
                    m(t2, 19.2),  # 20.0 - 19.2 = 0.8 > 0.5 threshold, still heating
                    m(t3, 19.6),  # 20.0 - 19.6 = 0.4 < 0.5 threshold -> cycle ends
                    m(t4, 20.1),
                ],
                HistoricalDataKey.TARGET_TEMP: [
                    m(t0, 20.0),
                    m(t1, 20.0),
                    m(t2, 20.0),
                    m(t3, 20.0),
                    m(t4, 20.0),
                ],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, False, hvac_action="off", hvac_mode="off"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),  # START CYCLE
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),
                    m(t3, False, hvac_action="heating", hvac_mode="heat"),  # END CYCLE
                    m(t4, False, hvac_action="off", hvac_mode="heat"),
                ],
            }
        )

        cycles = await service.extract_heating_cycles(
            "my_device_id", dataset, t0, t4 + timedelta(minutes=5)
        )

        assert len(cycles) == 1
        cycle = cycles[0]
        assert cycle.start_time == t1
        assert cycle.end_time == t3
        assert cycle.start_temp == pytest.approx(19.0)
        assert cycle.end_temp == pytest.approx(19.6)
        assert cycle.target_temp == 20.0

    @pytest.mark.asyncio
    async def test_cycle_ends_on_mode_disabled(self, service, base_time):
        """Given heating active but mode disabled, cycle ends."""
        t0 = base_time
        t1 = t0 + timedelta(minutes=5)
        t2 = t0 + timedelta(minutes=10)
        t3 = t0 + timedelta(minutes=15)  # Mode disabled even though heating is active

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),  # 19.0 < 20.0 - 0.5, start cycle
                    m(t2, 19.2),  # Still below threshold
                    m(t3, 19.3),  # Still below threshold
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2, t3]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, False, hvac_action="off", hvac_mode="off"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),  # START
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),
                    m(t3, True, hvac_action="heating", hvac_mode="off"),  # Mode disabled -> END
                ],
            }
        )

        cycles = await service.extract_heating_cycles(
            "my_device_id", dataset, t0, t3 + timedelta(minutes=5)
        )

        assert len(cycles) == 1
        assert cycles[0].end_time == t3


class TestExtractMultipleCycles:
    """Test extraction of multiple heating cycles with no overlap."""

    @pytest.mark.asyncio
    async def test_two_consecutive_cycles_no_overlap(self, service, base_time):
        """Given two heating cycles in sequence, extracts both without overlap."""
        # Cycle 1: t1-t3 (ends at temperature threshold)
        # Cycle 2: t4-t6 (same logic)
        t0 = base_time
        t1 = t0 + timedelta(minutes=5)
        t2 = t0 + timedelta(minutes=10)
        t3 = t0 + timedelta(minutes=15)  # Cycle 1 ends here
        t4 = t0 + timedelta(minutes=20)
        t5 = t0 + timedelta(minutes=25)
        t6 = t0 + timedelta(minutes=30)
        t7 = t0 + timedelta(minutes=40)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),  # Cycle 1: 19.0 < 20.0 - 0.5, start
                    m(t2, 19.3),  # Cycle 1: still below threshold
                    m(t3, 19.6),  # Cycle 1: 19.6 >= 20.0 - 0.5, END
                    m(t4, 19.0),  # Cool down and re-start
                    m(t5, 19.3),  # Cycle 2: below threshold
                    m(t6, 19.6),  # Cycle 2: 19.6 >= 20.0 - 0.5, END
                    m(t7, 19.7),  # OUT OF CYLE
                ],
                HistoricalDataKey.TARGET_TEMP: [
                    m(t, 20.0) for t in [t0, t1, t2, t3, t4, t5, t6, t7]
                ],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, False, hvac_action="off", hvac_mode="off"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),  # CYCLE 1 START
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),
                    m(
                        t3, False, hvac_action="heating", hvac_mode="heat"
                    ),  # CYCLE 1 END (threshold + mode off)
                    m(t4, True, hvac_action="heating", hvac_mode="heat"),  # CYCLE 2 START
                    m(t5, True, hvac_action="heating", hvac_mode="heat"),
                    m(t6, False, hvac_action="heating", hvac_mode="heat"),  # CYCLE 2 END
                ],
            }
        )

        cycles = await service.extract_heating_cycles(
            "my_device_id", dataset, t0, t6 + timedelta(minutes=5)
        )

        assert len(cycles) == 2
        assert cycles[0].start_time == t1
        assert cycles[0].end_time == t3
        assert cycles[1].start_time == t4
        assert cycles[1].end_time == t6
        # Verify no overlap
        assert cycles[0].end_time <= cycles[1].start_time

    @pytest.mark.asyncio
    async def test_measurements_not_shared_between_cycles(self, service, base_time):
        """Verify that no HistoricalMeasurement timestamp is shared between adjacent cycles."""
        t0 = base_time
        t1 = t0 + timedelta(minutes=10)
        t2 = t0 + timedelta(minutes=20)
        t3 = t0 + timedelta(minutes=30)
        t4 = t0 + timedelta(minutes=40)
        t5 = t0 + timedelta(minutes=50)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),  # Cycle 1 starts (19.0 < 20.0 - 0.5)
                    m(t2, 19.2),  # Still in cycle 1
                    m(t3, 19.6),  # Cycle 1 ends (19.6 >= 20.0 - 0.5)
                    m(t4, 18.8),  # Cool down enough for cycle 2 to start
                    m(t5, 19.0),  # Cycle 2: still below threshold
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2, t3, t4, t5]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, False, hvac_action="off", hvac_mode="off"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),  # CYCLE 1 START
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),
                    m(
                        t3, True, hvac_action="heating", hvac_mode="heat"
                    ),  # Still heating when reaching threshold
                    m(
                        t4, True, hvac_action="heating", hvac_mode="heat"
                    ),  # CYCLE 2 START (18.8 < 19.5)
                    m(t5, False, hvac_action="off", hvac_mode="heat"),  # CYCLE 2 END
                ],
            }
        )

        cycles = await service.extract_heating_cycles(
            "my_device_id", dataset, t0, t5 + timedelta(minutes=5)
        )

        assert len(cycles) == 2
        assert cycles[0].start_time == t1
        assert cycles[0].end_time == t3
        assert cycles[1].start_time == t4
        # Verify no overlap
        assert cycles[0].end_time <= cycles[1].start_time


class TestExtractWithCycleSplitting:
    """Test cycle splitting for ML data augmentation."""

    @pytest.mark.asyncio
    async def test_long_cycle_split_into_subcycles(self, service_with_splitting, base_time):
        """Given cycle longer than split_duration, splits into multiple sub-cycles."""
        # Create a 90-minute cycle that should split into 3 sub-cycles (30 min each)
        t0 = base_time
        t1 = t0 + timedelta(minutes=10)  # Heating starts
        t2 = t0 + timedelta(minutes=40)  # After 30 min of heating
        t3 = t0 + timedelta(minutes=70)  # After 60 min of heating
        t4 = t0 + timedelta(minutes=110)  # After 100 min of heating
        t5 = t0 + timedelta(minutes=190)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 15.0),
                    m(t1, 16.0),
                    m(t2, 17.5),
                    m(t3, 19.0),
                    m(t4, 20.5),
                    m(t5, 20.5),
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2, t3, t4, t5]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, False, hvac_action="off", hvac_mode="off"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),
                    m(t2, False, hvac_action="off", hvac_mode="heat"),  # END
                    m(t3, True, hvac_action="heating", hvac_mode="heat"),
                    m(t4, False, hvac_action="off", hvac_mode="heat"),  # END
                    m(t5, False, hvac_action="off", hvac_mode="heat"),
                ],
            }
        )

        cycles = await service_with_splitting.extract_heating_cycles(
            "my_device_id", dataset, t0, t3 + timedelta(minutes=5)
        )

        # 100-min cycle (t1 → t4) with a 30-min dead time (first 0.2 °C rise at t2): its
        # 70-min heating phase splits into 30 + 30 + 10 min, the first sub-cycle also
        # covering the dead time (#245)
        assert len(cycles) == 3
        # Verify sub-cycles are contiguous and cover the full time range
        total_duration = sum((c.end_time - c.start_time).total_seconds() / 60.0 for c in cycles)
        expected_duration = (t4 - t1).total_seconds() / 60.0
        assert total_duration == pytest.approx(expected_duration, rel=0.1)

    @pytest.mark.asyncio
    async def test_short_cycle_not_split(self, service_with_splitting, base_time):
        """Given cycle shorter than split_duration, does not split."""
        t0 = base_time
        t1 = t0 + timedelta(minutes=10)  # Heating starts
        t2 = t0 + timedelta(minutes=35)  # After 25 min (less than 30-min split threshold)
        t3 = t0 + timedelta(minutes=45)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),
                    m(t2, 20.5),
                    m(t3, 20.5),
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2, t3]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, False, hvac_action="off", hvac_mode="off"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),  # START
                    m(t2, False, hvac_action="off", hvac_mode="heat"),  # END
                    m(t3, False, hvac_action="off", hvac_mode="heat"),
                ],
            }
        )

        cycles = await service_with_splitting.extract_heating_cycles(
            "my_device_id", dataset, t0, t3 + timedelta(minutes=5)
        )

        # Should not split (25 min < 30 min threshold)
        assert len(cycles) == 1


class TestSplitFromDeadTimeEnd:
    """Sub-cycles split the heating phase, from the end of the dead time (#218, #245).

    Interpolating from the cycle start spread the dead time over every sub-cycle, and
    the first one then removed it a second time: its slope was inflated, or 0 once the
    dead time outlasted it, which also dropped the dead time from learning.
    """

    @staticmethod
    def _parent(base_time, dead_time, dead_time_end_temp, duration=138.0, end_temp=19.8):
        return HeatingCycle(
            device_id="my_device_id",
            start_time=base_time,
            end_time=base_time + timedelta(minutes=duration),
            target_temp=20.0,
            end_temp=end_temp,
            start_temp=18.0,
            dead_time_cycle_minutes=dead_time,
            dead_time_end_temp=dead_time_end_temp,
        )

    def test_first_sub_cycle_covers_dead_time_and_one_split(
        self, service_with_splitting, base_time
    ):
        """The first sub-cycle starts with the cycle and ends one split after the dead time."""
        parent = self._parent(base_time, dead_time=42.0, dead_time_end_temp=18.2)

        first, *others = service_with_splitting._split_into_cycles(
            parent, HistoricalDataSet(data={}), 30
        )

        assert first.start_time == base_time
        assert first.start_temp == 18.0
        assert first.end_time == base_time + timedelta(minutes=72)
        assert first.dead_time_cycle_minutes == 42.0
        assert first.dead_time_end_temp == 18.2
        assert all(c.dead_time_cycle_minutes is None for c in others)
        assert all(c.dead_time_end_temp is None for c in others)

    def test_every_sub_cycle_has_the_heating_phase_slope(self, service_with_splitting, base_time):
        """18.2 → 19.8 °C in the 96 min after the dead time is 1.0 °C/h for every sub-cycle."""
        parent = self._parent(base_time, dead_time=42.0, dead_time_end_temp=18.2)

        cycles = service_with_splitting._split_into_cycles(parent, HistoricalDataSet(data={}), 30)

        assert len(cycles) == 4  # 30 + 30 + 30 + 6 min of heating phase
        assert [c.avg_heating_slope for c in cycles] == pytest.approx([1.0] * 4)

    def test_sub_cycles_are_contiguous_and_cover_the_cycle(self, service_with_splitting, base_time):
        """No gap, no overlap: each sub-cycle starts where and at the temperature the previous ended."""
        parent = self._parent(base_time, dead_time=42.0, dead_time_end_temp=18.2)

        cycles = service_with_splitting._split_into_cycles(parent, HistoricalDataSet(data={}), 30)

        for previous, current in zip(cycles, cycles[1:], strict=False):
            assert current.start_time == previous.end_time
            assert current.start_temp == pytest.approx(previous.end_temp)
        assert cycles[-1].end_time == parent.end_time
        assert cycles[-1].end_temp == parent.end_temp

    def test_heating_phase_not_longer_than_split_is_not_split(
        self, service_with_splitting, base_time
    ):
        """A 70-min cycle with a 42-min dead time heats 28 min: shorter than a split."""
        parent = self._parent(
            base_time, dead_time=42.0, dead_time_end_temp=18.2, duration=70.0, end_temp=18.7
        )

        cycles = service_with_splitting._split_into_cycles(parent, HistoricalDataSet(data={}), 30)

        assert cycles == [parent]

    def test_without_dead_time_split_from_cycle_start(self, service_with_splitting, base_time):
        """Without a dead time the whole cycle is the heating phase, as before."""
        parent = self._parent(base_time, dead_time=None, dead_time_end_temp=None, end_temp=19.38)

        cycles = service_with_splitting._split_into_cycles(parent, HistoricalDataSet(data={}), 30)

        assert [c.end_time - c.start_time for c in cycles] == [timedelta(minutes=30)] * 4 + [
            timedelta(minutes=18)
        ]
        assert [c.avg_heating_slope for c in cycles] == pytest.approx([0.6] * 5)
        assert all(c.dead_time_cycle_minutes is None for c in cycles)


class TestExtractEdgeCases:
    """Test edge cases and boundary conditions."""

    @pytest.mark.asyncio
    async def test_unfinished_cycle_at_end(self, service, base_time):
        """Given heating active at end of dataset, includes unfinished cycle."""
        t0 = base_time
        t1 = t0 + timedelta(minutes=10)
        t2 = t0 + timedelta(minutes=20)  # End of data (still heating)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),  # 19.0 < 20.0 - 0.5, start cycle
                    m(t2, 19.2),  # Still below threshold at end of dataset
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, False, hvac_action="off", hvac_mode="off"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),  # START
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),  # Still active at end
                ],
            }
        )

        end_time = t2 + timedelta(minutes=5)
        cycles = await service.extract_heating_cycles("my_device_id", dataset, t0, end_time)

        assert len(cycles) == 1
        assert cycles[0].start_time == t1
        assert cycles[0].end_time == end_time  # Uses dataset end_time

    @pytest.mark.asyncio
    async def test_too_short_cycle_rejected(self, service, base_time):
        """Given cycle shorter than min_cycle_duration, rejects it."""
        t0 = base_time
        t1 = t0 + timedelta(minutes=1)  # Very short cycle
        t2 = t0 + timedelta(minutes=3)
        t3 = t0 + timedelta(minutes=10)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),
                    m(t2, 19.5),
                    m(t3, 19.5),
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2, t3]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, False, hvac_action="off", hvac_mode="off"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),  # START
                    m(
                        t2, False, hvac_action="off", hvac_mode="heat"
                    ),  # END after 2 min (< 5 min min)
                    m(t3, False, hvac_action="off", hvac_mode="heat"),
                ],
            }
        )

        cycles = await service.extract_heating_cycles(
            "my_device_id", dataset, t0, t3 + timedelta(minutes=5)
        )

        # Should reject the short cycle (2 min < 5 min minimum)
        assert len(cycles) == 0

    @pytest.mark.asyncio
    async def test_missing_temperature_data_falls_back_to_prior(self, service, base_time):
        """Given missing temperature at some timestamps, falls back to prior measurement."""
        t0 = base_time
        t1 = t0 + timedelta(minutes=5)
        t2 = t0 + timedelta(minutes=10)
        t3 = t0 + timedelta(minutes=15)
        t4 = t0 + timedelta(minutes=20)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    # Missing at t1 → _get_value_at_time(t1) returns t0's value (18.0)
                    m(t2, 19.2),  # Temperature updated at t2
                    # m(t3, 19.5),  # At threshold
                    # m(t4, 19.0),  # Below threshold
                ],
                HistoricalDataKey.TARGET_TEMP: [
                    m(t0, 20.0),
                    m(t1, 20.0),
                    m(t2, 20.0),
                    m(t3, 20.0),
                    m(t4, 20.0),
                ],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, False, hvac_action="off", hvac_mode="off"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),  # START
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),  # Continues heating
                    m(t3, True, hvac_action="heating", hvac_mode="heat"),  # At threshold
                    m(t4, False, hvac_action="off", hvac_mode="heat"),  # END
                ],
            }
        )

        cycles = await service.extract_heating_cycles(
            "my_device_id", dataset, t0, t4 + timedelta(minutes=5)
        )

        # Cycle detection uses closest prior temp when exact timestamp is unavailable.
        # At t1: mode=True, temp=18.0 (from t0 fallback), delta=2.0 > 0.5 → START
        # At t2-t3: continues heating, reaches threshold
        # At t4: mode off → END
        assert len(cycles) == 1
        assert cycles[0].start_time == t1  # Starts at t1 (even with fallback temp)
        assert cycles[0].start_temp == 18.0  # uses t0 temp fallback (18.0)
        assert cycles[0].end_time == t4 + timedelta(minutes=5)  # Ends at t4
        assert cycles[0].end_temp == 19.2  # uses t2 temp fallback (19.2)

    @pytest.mark.asyncio
    async def test_empty_dataset_raises_error(self, service, base_time):
        """Given dataset without required keys, raises ValueError."""
        dataset = HistoricalDataSet(data={})

        with pytest.raises(ValueError, match="Missing critical historical data"):
            await service.extract_heating_cycles(
                "my_device_id", dataset, base_time, base_time + timedelta(hours=1)
            )

    @pytest.mark.asyncio
    async def test_cycle_split_duration_parameter_override(self, service, base_time):
        """Given cycle_split_duration_minutes parameter, overrides instance setting."""
        t0 = base_time
        t1 = t0 + timedelta(minutes=5)
        t2 = t0 + timedelta(minutes=45)  # 45-min cycle
        t3 = t0 + timedelta(minutes=48)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 18.5),
                    m(t2, 20.4),
                    m(t3, 20.4),
                ],
                HistoricalDataKey.TARGET_TEMP: [
                    m(t0, 20.0),
                    m(t1, 20.0),
                    m(t2, 20.0),
                    m(t3, 20.0),
                ],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, True, hvac_action="heating", hvac_mode="heat"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),
                    m(t2, False, hvac_action="off", hvac_mode="heat"),
                    m(t3, False, hvac_action="off", hvac_mode="heat"),
                ],
            }
        )

        # Service without splitting should return 1 cycle
        cycles = await service.extract_heating_cycles("my_device_id", dataset, t0, t3)
        assert len(cycles) == 1

        # Same service with cycle_split_duration_minutes parameter should split the cycle
        cycles_split = await service.extract_heating_cycles(
            "my_device_id", dataset, t0, t3, cycle_split_duration_minutes=15
        )
        # 45-minute cycle split at 15-minute intervals = 3 sub-cycles + 1 remainder of 3 minutes
        assert len(cycles_split) == 3

    @pytest.mark.asyncio
    async def test_explicit_none_split_parameter_uses_instance_default(self, service, base_time):
        """Given cycle_split_duration_minutes=None (legacy cache data), falls back to instance default without errors."""
        # This test ensures backward compatibility with legacy cache entries where split=None
        t0 = base_time
        t1 = t0 + timedelta(minutes=10)
        t2 = t0 + timedelta(minutes=40)
        t3 = t0 + timedelta(minutes=50)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 18.5),
                    m(t2, 20.4),
                    m(t3, 20.4),
                ],
                HistoricalDataKey.TARGET_TEMP: [
                    m(t0, 20.0),
                    m(t1, 20.0),
                    m(t2, 20.0),
                    m(t3, 20.0),
                ],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, True, hvac_action="heating", hvac_mode="heat"),
                    m(t1, True, hvac_action="heating", hvac_mode="heat"),
                    m(t2, False, hvac_action="off", hvac_mode="heat"),
                    m(t3, False, hvac_action="off", hvac_mode="heat"),
                ],
            }
        )

        # Service with instance default split=None, and explicitly passing None
        # Should not raise TypeError on None > 0 comparison
        cycles = await service.extract_heating_cycles(
            "my_device_id", dataset, t0, t3, cycle_split_duration_minutes=None
        )

        # Should return 1 cycle (no splitting since instance default is None)
        assert len(cycles) == 1
        assert cycles[0].start_time == t0
        # Verify no TypeError was raised during extraction


# =============================================================================
# TestExtractHeatingCyclesGracePeriod
# =============================================================================


class TestExtractHeatingCyclesGracePeriod:
    """RED-phase tests for grace period logic in extract_heating_cycles.

    The grace period allows brief heating interruptions (safety / frost-protection cutoffs)
    to be ignored when they are shorter than `safety_shutoff_grace_minutes`.  Without it,
    a short OFF blip causes the cycle to be split into two micro-cycles whose effective
    duration is near-zero, generating aberrant dead-time and slope values.

    The logic is documented as a skeleton in HeatingCycleService (Developer TODO).
    ALL tests in this class are expected to FAIL (RED) until the Developer implements
    the grace-period state machine.
    """

    @pytest.fixture
    def service_with_grace(self):
        """HeatingCycleService with 10-minute grace period enabled."""
        return HeatingCycleService(
            temp_delta_threshold=0.5,
            cycle_split_duration_minutes=0,
            min_cycle_duration_minutes=5,
            max_cycle_duration_minutes=300,
            safety_shutoff_grace_minutes=10,
        )

    @pytest.fixture
    def service_no_grace(self):
        """HeatingCycleService with grace period disabled (grace = 0)."""
        return HeatingCycleService(
            temp_delta_threshold=0.5,
            cycle_split_duration_minutes=0,
            min_cycle_duration_minutes=5,
            max_cycle_duration_minutes=300,
            safety_shutoff_grace_minutes=0,
        )

    @pytest.fixture
    def base_time(self):
        """Base timestamp for grace period tests."""
        return datetime(2024, 1, 1, 7, 0, 0)

    @pytest.mark.asyncio
    async def test_short_interruption_within_grace_does_not_split_cycle(
        self, service_with_grace, base_time
    ):
        """A brief OFF (5 min < grace=10 min) must not split the active cycle.

        Given: heating active from t0, mode OFF for 5 min at t1, resumes at t2, ends at t3
        When: grace=10 min
        Then: exactly 1 cycle is extracted (t0 → t3)

        # RED: FAILS with current code (no grace logic → 2 cycles extracted)
        # PASSES once Developer implements grace-period state machine
        """
        t0 = base_time
        t1 = t0 + timedelta(minutes=20)  # Brief OFF starts here
        t2 = t0 + timedelta(minutes=25)  # OFF for only 5 min → within grace
        t3 = t0 + timedelta(minutes=40)  # Heating ends

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),
                    m(t2, 19.1),
                    m(t3, 19.6),
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2, t3]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, True, hvac_action="heating", hvac_mode="heat"),  # START cycle
                    m(t1, False, hvac_action="off", hvac_mode="off"),  # Brief OFF
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),  # Resumes
                    m(t3, False, hvac_action="off", hvac_mode="heat"),  # END cycle
                ],
            }
        )

        cycles = await service_with_grace.extract_heating_cycles(
            "my_device", dataset, t0, t3 + timedelta(minutes=5)
        )

        # Grace period: the brief interruption must be absorbed — single cycle expected
        assert len(cycles) == 1, (
            f"Expected 1 cycle (grace absorbs 5-min interruption), got {len(cycles)}"
        )
        assert cycles[0].start_time == t0
        assert cycles[0].end_time == t3

    @pytest.mark.asyncio
    async def test_long_interruption_exceeds_grace_splits_cycle(
        self, service_with_grace, base_time
    ):
        """An OFF period longer than grace (15 min > grace=10 min) must split the cycle.

        Given: heating active from t0, mode OFF for 15 min at t1, resumes at t2, ends at t3
        When: grace=10 min
        Then: 2 cycles are extracted (t0→t1 and t2→t3)

        # RED: This test currently passes accidentally (no grace logic, so OFF always splits).
        # Its purpose is to act as a regression guard — it must STAY passing after the fix.
        # Marking as RED here to document expected behaviour under the full implementation.
        """
        t0 = base_time
        t1 = t0 + timedelta(minutes=20)  # Long OFF starts
        t2 = t0 + timedelta(minutes=35)  # OFF for 15 min > grace
        t3 = t0 + timedelta(minutes=50)  # Second cycle ends

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),
                    m(t2, 18.8),  # Temp dropped during long OFF
                    m(t3, 19.5),
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2, t3]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, True, hvac_action="heating", hvac_mode="heat"),  # START cycle 1
                    m(t1, False, hvac_action="off", hvac_mode="off"),  # Long OFF
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),  # START cycle 2
                    m(t3, False, hvac_action="off", hvac_mode="heat"),  # END cycle 2
                ],
            }
        )

        cycles = await service_with_grace.extract_heating_cycles(
            "my_device", dataset, t0, t3 + timedelta(minutes=5)
        )

        # Long interruption exceeds grace → 2 independent cycles
        assert len(cycles) == 2, f"Expected 2 cycles (long interruption > grace), got {len(cycles)}"

    @pytest.mark.asyncio
    async def test_grace_zero_any_interruption_terminates_cycle(self, service_no_grace, base_time):
        """With grace=0, even a 5-minute OFF must immediately terminate the cycle.

        This verifies that disabling the grace period restores the original behaviour:
        any mode-off event closes the active cycle.

        Given: heating active from t0, mode OFF for 5 min at t1, resumes at t2
        When: grace=0
        Then: 2 cycles extracted (OFF at t1 terminates cycle 1)

        # RED: FAILS with current code only after grace is implemented;
        # kept here as a regression guard for the zero-grace edge case.
        # Will PASS with fix once grace=0 path explicitly disables the grace window.
        """
        t0 = base_time
        t1 = t0 + timedelta(minutes=20)
        t2 = t0 + timedelta(minutes=25)  # 5-min OFF — short, but grace=0
        t3 = t0 + timedelta(minutes=40)

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.0),
                    m(t2, 19.1),
                    m(t3, 19.6),
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2, t3]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, True, hvac_action="heating", hvac_mode="heat"),
                    m(t1, False, hvac_action="off", hvac_mode="off"),  # grace=0 → must end
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),
                    m(t3, False, hvac_action="off", hvac_mode="heat"),
                ],
            }
        )

        cycles = await service_no_grace.extract_heating_cycles(
            "my_device", dataset, t0, t3 + timedelta(minutes=5)
        )

        # grace=0: OFF at t1 must terminate cycle 1 immediately → 2 cycles
        assert len(cycles) == 2, (
            f"Expected 2 cycles with grace=0 (OFF terminates immediately), got {len(cycles)}"
        )

    @pytest.mark.asyncio
    async def test_interruption_returns_on_before_grace_expires_cycle_continues(
        self, service_with_grace, base_time
    ):
        """Heating resumes within the grace window → single cycle, slope computed on full span.

        Given: cycle starts t0, OFF for 3 min at t1 (3 < grace=10), back ON at t2, ends t3
        Then:  1 cycle from t0 to t3 (the 3-min gap is absorbed)
              slope is computed on the full span (not on two sub-spans)

        # RED: FAILS with current code (no grace logic)
        # PASSES once Developer implements grace-period state machine
        """
        t0 = base_time
        t1 = t0 + timedelta(minutes=15)  # Brief OFF
        t2 = t0 + timedelta(minutes=18)  # Back ON — only 3 min later
        t3 = t0 + timedelta(minutes=35)  # Cycle ends

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t1, 19.2),
                    m(t2, 19.1),  # Slight dip during 3-min OFF
                    m(t3, 19.6),
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t, 20.0) for t in [t0, t1, t2, t3]],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, True, hvac_action="heating", hvac_mode="heat"),
                    m(t1, False, hvac_action="off", hvac_mode="off"),  # 3-min blip
                    m(t2, True, hvac_action="heating", hvac_mode="heat"),
                    m(t3, False, hvac_action="off", hvac_mode="heat"),
                ],
            }
        )

        cycles = await service_with_grace.extract_heating_cycles(
            "my_device", dataset, t0, t3 + timedelta(minutes=5)
        )

        assert len(cycles) == 1, (
            f"Expected 1 cycle (3-min blip absorbed by 10-min grace), got {len(cycles)}"
        )
        # The single cycle must span from the original start to the final end
        assert cycles[0].start_time == t0
        assert cycles[0].end_time == t3


# =============================================================================
# TestExtractDeadTime
# =============================================================================


class TestExtractDeadTime:
    """Dead time of extracted cycles is searched within the parent cycle only (issue #185)."""

    @pytest.mark.asyncio
    async def test_rise_after_cycle_end_gives_no_dead_time(self, service, base_time):
        """Given a cycle closed by mode OFF before any rise, a later rise is not its dead time."""
        t0 = base_time
        t_end = t0 + timedelta(minutes=20)  # Mode OFF closes the cycle
        t_later = t0 + timedelta(minutes=120)  # Rise from a later heating episode

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(t0, 18.0),
                    m(t0 + timedelta(minutes=10), 18.1),
                    m(t_later, 18.6),
                ],
                HistoricalDataKey.TARGET_TEMP: [m(t0, 20.0)],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, True, hvac_action="heating", hvac_mode="heat"),  # START
                    m(t_end, False, hvac_action="off", hvac_mode="off"),  # END
                ],
            }
        )

        cycles = await service.extract_heating_cycles(
            "my_device_id", dataset, t0, t_later + timedelta(minutes=5)
        )

        assert len(cycles) == 1
        assert cycles[0].end_time == t_end
        assert cycles[0].dead_time_cycle_minutes is None

    @pytest.mark.asyncio
    async def test_split_cycle_keeps_parent_dead_time_on_first_sub_cycle(
        self, service_with_splitting, base_time
    ):
        """Given a rise after the first split duration, the first sub-cycle still carries it.

        The rise at +40 min comes after the first 30 minutes but inside the 90-min parent
        cycle, so it is the parent's dead time. The first sub-cycle covers it plus one
        split duration of heating phase (#245).
        """
        t0 = base_time
        t_rise = t0 + timedelta(minutes=40)
        t_end = t0 + timedelta(minutes=90)  # Target threshold reached

        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [m(t0, 18.0), m(t_rise, 18.3), m(t_end, 19.6)],
                HistoricalDataKey.TARGET_TEMP: [m(t0, 20.0)],
                HistoricalDataKey.HEATING_STATE: [
                    m(t0, True, hvac_action="heating", hvac_mode="heat"),  # START
                    m(t_rise, True, hvac_action="heating", hvac_mode="heat"),
                    m(t_end, False, hvac_action="off", hvac_mode="heat"),  # END
                ],
            }
        )

        cycles = await service_with_splitting.extract_heating_cycles(
            "my_device_id", dataset, t0, t_end + timedelta(minutes=5)
        )

        assert len(cycles) == 2  # 50-min heating phase: 30 + 20 min
        assert cycles[0].end_time == t_rise + timedelta(minutes=30)
        assert cycles[0].dead_time_cycle_minutes == pytest.approx(40.0)
        assert all(c.dead_time_cycle_minutes is None for c in cycles[1:])


def _heating(timestamp: datetime, preset_mode: str = "comfort") -> HistoricalMeasurement:
    """VTherm record while heating, with its recorded preset."""
    return m(timestamp, True, hvac_action="heating", hvac_mode="heat", preset_mode=preset_mode)


def _idle(timestamp: datetime, preset_mode: str = "comfort") -> HistoricalMeasurement:
    """VTherm record while not heating, with its recorded preset."""
    return m(timestamp, True, hvac_action="idle", hvac_mode="heat", preset_mode=preset_mode)


class TestExtractLearningStatus:
    """Each extracted cycle records whether it was disturbed and warmed the room (#255)."""

    @staticmethod
    def _dataset(
        base_time: datetime,
        states: list[HistoricalMeasurement],
        targets: list[HistoricalMeasurement] | None = None,
    ) -> HistoricalDataSet:
        """Room heating from 18.0 °C, gaining 0.3 °C after 20 min and 19.6 °C at 90 min."""
        return HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(base_time, 18.0),
                    m(base_time + timedelta(minutes=20), 18.3),
                    m(base_time + timedelta(minutes=60), 19.0),
                    m(base_time + timedelta(minutes=90), 19.6),
                ],
                HistoricalDataKey.TARGET_TEMP: targets or [m(base_time, 20.0)],
                HistoricalDataKey.HEATING_STATE: states,
            }
        )

    @staticmethod
    async def _extract(service, dataset, base_time) -> list[HeatingCycle]:
        return await service.extract_heating_cycles(
            "my_device_id", dataset, base_time - timedelta(hours=1), base_time + timedelta(hours=3)
        )

    @pytest.mark.asyncio
    async def test_undisturbed_cycle_that_warmed_the_room(self, service, base_time):
        """Without a disturbance preset, the status is known: not disturbed, heating phase seen."""
        dataset = self._dataset(
            base_time, [_heating(base_time), _heating(base_time + timedelta(minutes=90))]
        )

        (cycle,) = await self._extract(service, dataset, base_time)

        assert cycle.disturbed is False
        assert cycle.heating_phase_observed is True

    @pytest.mark.asyncio
    async def test_safety_preset_during_the_cycle_marks_it_disturbed(self, service, base_time):
        """VTherm keeps the target in safety mode, so the cycle goes on while disturbed."""
        dataset = self._dataset(
            base_time,
            [
                _heating(base_time),
                _heating(base_time + timedelta(minutes=30), preset_mode="safety"),
                _heating(base_time + timedelta(minutes=45)),
                _heating(base_time + timedelta(minutes=90)),
            ],
        )

        (cycle,) = await self._extract(service, dataset, base_time)

        assert cycle.end_time == base_time + timedelta(minutes=90)
        assert cycle.disturbed is True

    @pytest.mark.asyncio
    async def test_load_shedding_that_ends_the_cycle_marks_it_disturbed(self, service, base_time):
        """The power preset drops the target, ending the cycle on the disturbed record."""
        shedding = base_time + timedelta(minutes=60)
        dataset = self._dataset(
            base_time,
            [_heating(base_time), _idle(shedding, preset_mode="power")],
            targets=[m(base_time, 20.0), m(shedding, 16.0)],
        )

        (cycle,) = await self._extract(service, dataset, base_time)

        assert cycle.end_time == shedding
        assert cycle.disturbed is True

    @pytest.mark.asyncio
    async def test_disturbance_outside_the_cycle_is_ignored(self, service, base_time):
        """A safety preset recorded before the start or after the end does not count."""
        dataset = self._dataset(
            base_time,
            [
                _idle(base_time - timedelta(minutes=30), preset_mode="safety"),
                _heating(base_time),
                _heating(base_time + timedelta(minutes=90)),
                _idle(base_time + timedelta(minutes=100), preset_mode="safety"),
            ],
        )

        (cycle,) = await self._extract(service, dataset, base_time)

        assert cycle.disturbed is False

    @pytest.mark.asyncio
    async def test_disturbance_preset_ignores_case(self, service, base_time):
        """Preset values are compared like hvac_action and hvac_mode: case-insensitively."""
        dataset = self._dataset(
            base_time,
            [
                _heating(base_time, preset_mode="Safety"),
                _heating(base_time + timedelta(minutes=90)),
            ],
        )

        (cycle,) = await self._extract(service, dataset, base_time)

        assert cycle.disturbed is True

    @pytest.mark.asyncio
    async def test_records_without_preset_are_not_disturbed(self, service, base_time):
        """A non-VTherm climate records no preset: its cycles are never marked disturbed."""
        dataset = self._dataset(
            base_time,
            [
                m(base_time, True, hvac_action="heating", hvac_mode="heat"),
                m(base_time + timedelta(minutes=90), True, hvac_action="heating", hvac_mode="heat"),
            ],
        )

        (cycle,) = await self._extract(service, dataset, base_time)

        assert cycle.disturbed is False

    @pytest.mark.asyncio
    async def test_cycle_that_never_gained_the_threshold_has_no_heating_phase(
        self, service, base_time
    ):
        """A room gaining only 0.1 °C before heating stops has no observed heating phase."""
        t_off = base_time + timedelta(minutes=40)
        dataset = HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(base_time, 18.0),
                    m(base_time + timedelta(minutes=30), 18.1),
                ],
                HistoricalDataKey.TARGET_TEMP: [m(base_time, 20.0)],
                HistoricalDataKey.HEATING_STATE: [
                    _heating(base_time),
                    m(t_off, False, hvac_action="off", hvac_mode="off"),
                ],
            }
        )

        (cycle,) = await self._extract(service, dataset, base_time)

        assert cycle.dead_time_cycle_minutes is None
        assert cycle.heating_phase_observed is False
        assert cycle.disturbed is False

    @pytest.mark.asyncio
    async def test_sub_cycles_inherit_the_status_of_their_cycle(
        self, service_with_splitting, base_time
    ):
        """A disturbed cycle stays disturbed in every sub-cycle, wherever the disturbance was."""
        dataset = self._dataset(
            base_time,
            [
                _heating(base_time),
                _heating(base_time + timedelta(minutes=80), preset_mode="safety"),
                _heating(base_time + timedelta(minutes=90)),
            ],
        )

        cycles = await self._extract(service_with_splitting, dataset, base_time)

        assert len(cycles) > 1, "The cycle should have been split"
        assert all(c.disturbed is True for c in cycles)
        assert all(c.heating_phase_observed is True for c in cycles)


class TestExtractInterruptionBridge:
    """A load shedding or a target drop shorter than the grace period does not end the cycle.

    Issue #260: brief load sheddings and window openings split a preheat into fragments.
    """

    SHED_AT = 30
    POWER_TEMPERATURE = 16.0

    @pytest.fixture
    def service_with_grace(self):
        """HeatingCycleService with the 10-minute default grace period of the options."""
        return HeatingCycleService(
            temp_delta_threshold=0.5,
            min_cycle_duration_minutes=5,
            max_cycle_duration_minutes=300,
            safety_shutoff_grace_minutes=10,
        )

    @staticmethod
    def _at(base_time: datetime, minutes: int) -> datetime:
        return base_time + timedelta(minutes=minutes)

    def _dataset(
        self,
        base_time: datetime,
        states: list[HistoricalMeasurement],
        targets: list[tuple[int, float]],
    ) -> HistoricalDataSet:
        """Room heating from 18.0 °C, gaining 0.3 °C after 20 min and 19.6 °C at 90 min."""
        return HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(base_time, 18.0),
                    m(self._at(base_time, 20), 18.3),
                    m(self._at(base_time, 60), 19.0),
                    m(self._at(base_time, 90), 19.6),
                ],
                HistoricalDataKey.TARGET_TEMP: [
                    m(self._at(base_time, minutes), target) for minutes, target in targets
                ],
                HistoricalDataKey.HEATING_STATE: states,
            }
        )

    def _shed_for(self, base_time: datetime, minutes: int, preset: str = "power"):
        """Records and targets of a cycle shed for the given minutes at SHED_AT."""
        resume = self.SHED_AT + minutes
        states = [
            _heating(base_time),
            _idle(self._at(base_time, self.SHED_AT), preset_mode=preset),
            _heating(self._at(base_time, resume)),
            _heating(self._at(base_time, 90)),
        ]
        targets = [(0, 20.0), (self.SHED_AT, self.POWER_TEMPERATURE), (resume, 20.0)]
        return states, targets

    @staticmethod
    async def _extract(service, dataset, base_time) -> list[HeatingCycle]:
        return await service.extract_heating_cycles(
            "my_device_id", dataset, base_time - timedelta(hours=1), base_time + timedelta(hours=3)
        )

    @pytest.mark.asyncio
    async def test_brief_load_shedding_is_bridged(self, service_with_grace, base_time):
        """A 2-minute load shedding leaves a single cycle, measured from its real start."""
        states, targets = self._shed_for(base_time, 2)

        cycles = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert [(c.start_time, c.end_time) for c in cycles] == [
            (base_time, self._at(base_time, 90))
        ]
        assert cycles[0].dead_time_cycle_minutes == pytest.approx(20.0)

    @pytest.mark.asyncio
    async def test_bridged_load_shedding_does_not_disturb_the_cycle(
        self, service_with_grace, base_time
    ):
        """The power records of a bridged load shedding do not exclude the cycle (#255)."""
        states, targets = self._shed_for(base_time, 2)

        (cycle,) = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert cycle.disturbed is False

    @pytest.mark.asyncio
    async def test_load_shedding_preset_ignores_case(self, service_with_grace, base_time):
        """The power preset is compared case-insensitively, like the disturbance presets."""
        states, targets = self._shed_for(base_time, 2, preset="Power")

        (cycle,) = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert cycle.end_time == self._at(base_time, 90)
        assert cycle.disturbed is False

    @pytest.mark.asyncio
    async def test_long_load_shedding_ends_the_cycle_when_it_started(
        self, service_with_grace, base_time
    ):
        """A load shedding outlasting the grace period ends the cycle, disturbed."""
        states, targets = self._shed_for(base_time, 15)

        cycles = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert cycles[0].end_time == self._at(base_time, self.SHED_AT)
        assert cycles[0].disturbed is True

    @pytest.mark.asyncio
    async def test_without_grace_period_load_shedding_ends_the_cycle(self, service, base_time):
        """With a grace period of 0, a load shedding ends the cycle at once, as before."""
        states, targets = self._shed_for(base_time, 2)

        cycles = await self._extract(service, self._dataset(base_time, states, targets), base_time)

        assert cycles[0].end_time == self._at(base_time, self.SHED_AT)
        assert cycles[0].disturbed is True

    @pytest.mark.asyncio
    async def test_history_ending_during_load_shedding_ends_the_cycle_when_it_started(
        self, service_with_grace, base_time
    ):
        """No record after the shedding: the cycle ends when the shedding started."""
        states = [
            _heating(base_time),
            _idle(self._at(base_time, self.SHED_AT), preset_mode="power"),
            _idle(self._at(base_time, self.SHED_AT + 2), preset_mode="power"),
        ]
        targets = [(0, 20.0), (self.SHED_AT, self.POWER_TEMPERATURE)]

        (cycle,) = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert cycle.end_time == self._at(base_time, self.SHED_AT)
        assert cycle.disturbed is True

    @pytest.mark.asyncio
    async def test_safety_preset_still_disturbs_a_bridged_cycle(
        self, service_with_grace, base_time
    ):
        """Only the bridged power records are ignored: safety mode still excludes the cycle."""
        states, targets = self._shed_for(base_time, 2)
        states.insert(-1, _heating(self._at(base_time, 60), preset_mode="safety"))

        (cycle,) = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert cycle.end_time == self._at(base_time, 90)
        assert cycle.disturbed is True

    @pytest.mark.asyncio
    async def test_brief_window_target_drop_is_bridged(self, service_with_grace, base_time):
        """A target dropped for 2 minutes without the power preset (open window) is bridged."""
        states, targets = self._shed_for(base_time, 2, preset="comfort")

        cycles = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert [(c.start_time, c.end_time) for c in cycles] == [
            (base_time, self._at(base_time, 90))
        ]
        assert cycles[0].disturbed is False

    @pytest.mark.asyncio
    async def test_long_window_target_drop_ends_the_cycle_when_it_dropped(
        self, service_with_grace, base_time
    ):
        """A window left open longer than the grace period ends the cycle, undisturbed."""
        states, targets = self._shed_for(base_time, 15, preset="comfort")

        cycles = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert cycles[0].end_time == self._at(base_time, self.SHED_AT)
        assert cycles[0].disturbed is False

    @pytest.mark.asyncio
    async def test_target_lowered_for_good_ends_the_cycle_when_it_dropped(
        self, service_with_grace, base_time
    ):
        """The schedule moved to eco: once the grace period expires, the cycle ends at the drop."""
        states = [
            _heating(base_time),
            _idle(self._at(base_time, self.SHED_AT), preset_mode="eco"),
            _idle(self._at(base_time, self.SHED_AT + 15), preset_mode="eco"),
        ]
        targets = [(0, 20.0), (self.SHED_AT, 18.0)]

        (cycle,) = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert cycle.end_time == self._at(base_time, self.SHED_AT)
        assert cycle.disturbed is False

    @pytest.mark.asyncio
    async def test_slightly_lowered_target_does_not_interrupt_the_cycle(
        self, service_with_grace, base_time
    ):
        """A target lowered without reaching the room goes on, and ends at the new target."""
        states = [
            _heating(base_time),
            _heating(self._at(base_time, self.SHED_AT)),
            _heating(self._at(base_time, 60)),
            _heating(self._at(base_time, 90)),
        ]
        targets = [(0, 20.0), (self.SHED_AT, 19.5)]

        (cycle,) = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert cycle.end_time == self._at(base_time, 60)

    @pytest.mark.asyncio
    async def test_shedding_followed_by_a_lower_target_ends_the_cycle_when_it_started(
        self, service_with_grace, base_time
    ):
        """The schedule moved to eco during the shedding: the cycle ends at the shedding."""
        resume = self.SHED_AT + 2
        states = [
            _heating(base_time),
            _idle(self._at(base_time, self.SHED_AT), preset_mode="power"),
            _idle(self._at(base_time, resume), preset_mode="eco"),
        ]
        targets = [(0, 20.0), (self.SHED_AT, self.POWER_TEMPERATURE), (resume, 18.0)]

        (cycle,) = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert cycle.end_time == self._at(base_time, self.SHED_AT)
        assert cycle.disturbed is True

    @pytest.mark.asyncio
    async def test_hvac_off_during_load_shedding_is_one_interruption(
        self, service_with_grace, base_time
    ):
        """Shedding then hvac off, 4 minutes in all: bridged as a single interruption."""
        states = [
            _heating(base_time),
            _idle(self._at(base_time, self.SHED_AT), preset_mode="power"),
            m(self._at(base_time, self.SHED_AT + 1), False, hvac_action="off", hvac_mode="off"),
            _heating(self._at(base_time, self.SHED_AT + 4)),
            _heating(self._at(base_time, 90)),
        ]
        targets = [(0, 20.0), (self.SHED_AT, self.POWER_TEMPERATURE), (self.SHED_AT + 4, 20.0)]

        (cycle,) = await self._extract(
            service_with_grace, self._dataset(base_time, states, targets), base_time
        )

        assert (cycle.start_time, cycle.end_time) == (base_time, self._at(base_time, 90))
        assert cycle.disturbed is False


class TestPlateauStart:
    """The heating phase ends at the first plateau of the cycle (#267).

    A plateau is a reading after which the room gains less than 0.1 °C for at least
    60 minutes, all within the cycle.
    """

    @staticmethod
    def _history(base_time, readings):
        return HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: [
                    m(base_time + timedelta(minutes=minute), value) for minute, value in readings
                ]
            }
        )

    def _plateau(self, service, base_time, readings, end_minutes=240.0):
        return service._find_plateau_start(
            base_time,
            base_time + timedelta(minutes=end_minutes),
            self._history(base_time, readings),
        )

    def test_first_reading_followed_by_an_hour_without_rise(self, service, base_time):
        """19.6 °C at 60 min, then nothing above 19.69 °C: the plateau starts at 60 min."""
        readings = [(0, 19.0), (30, 19.3), (60, 19.6), (90, 19.65), (150, 19.6), (200, 19.68)]

        plateau = self._plateau(service, base_time, readings)

        assert plateau == (base_time + timedelta(minutes=60), 19.6)

    def test_a_rise_of_exactly_the_tolerance_is_not_a_plateau(self, service, base_time):
        """19.6 → 19.7 °C within the hour is still a rise, despite floating-point error."""
        readings = [(0, 19.6), (50, 19.7), (200, 19.7)]

        plateau = self._plateau(service, base_time, readings)

        assert plateau == (base_time + timedelta(minutes=50), 19.7)

    def test_flat_stretch_shorter_than_an_hour_before_the_end_is_not_a_plateau(
        self, service, base_time
    ):
        """A room flat for the last 40 minutes of the cycle keeps its full window."""
        readings = [(0, 19.0), (30, 19.5), (60, 19.7)]

        assert self._plateau(service, base_time, readings, end_minutes=100.0) is None

    def test_steady_rise_has_no_plateau(self, service, base_time):
        """A room gaining 0.1 °C every 20 minutes, slowly, is never on a plateau."""
        readings = [(minute, round(19.0 + 0.1 * minute / 20, 1)) for minute in range(0, 241, 20)]

        assert self._plateau(service, base_time, readings) is None

    def test_readings_before_the_heating_phase_or_after_the_cycle_are_ignored(
        self, service, base_time
    ):
        """Only readings from the heating phase start to the cycle end are searched."""
        readings = [(-30, 18.0), (0, 19.0), (30, 19.5), (60, 19.9), (130, 21.0)]

        plateau = self._plateau(service, base_time, readings, end_minutes=125.0)

        assert plateau == (base_time + timedelta(minutes=60), 19.9)

    def test_unparsable_reading_is_ignored(self, service, base_time):
        """A reading that is not a number neither starts nor breaks a plateau."""
        readings = [(0, 19.0), (30, "unavailable"), (60, 19.0), (130, 19.05)]

        plateau = self._plateau(service, base_time, readings)

        assert plateau == (base_time, 19.0)

    def test_no_readings_gives_no_plateau(self, service, base_time):
        """Without indoor readings, the heating phase ends with the cycle."""
        assert self._plateau(service, base_time, []) is None


class TestExtractPlateauCycle:
    """An extracted cycle records where its plateau starts (#267)."""

    @staticmethod
    def _plateau_history(base_time):
        """18.0 °C, +0.2 °C at 30 min, 19.2 °C at 90 min, flat until heating stops at 210 min."""
        indoor = [
            m(base_time, 18.0),
            m(base_time + timedelta(minutes=30), 18.2),
            m(base_time + timedelta(minutes=60), 18.7),
            m(base_time + timedelta(minutes=90), 19.2),
            m(base_time + timedelta(minutes=150), 19.25),
            m(base_time + timedelta(minutes=210), 19.2),
        ]
        states = [
            m(base_time, "heat", hvac_action="heating", hvac_mode="heat"),
            m(base_time + timedelta(minutes=210), "off", hvac_action="idle", hvac_mode="off"),
        ]
        targets = [m(base_time, 20.0)]
        return HistoricalDataSet(
            data={
                HistoricalDataKey.INDOOR_TEMP: indoor,
                HistoricalDataKey.TARGET_TEMP: targets,
                HistoricalDataKey.HEATING_STATE: states,
            }
        )

    @pytest.mark.asyncio
    async def test_cycle_records_its_plateau_and_keeps_its_end(self, service, base_time):
        """The cycle ends when heating stops, its slope only covers 30 → 90 min."""
        cycles = await service.extract_heating_cycles(
            "test.device",
            self._plateau_history(base_time),
            base_time,
            base_time + timedelta(hours=6),
        )

        assert len(cycles) == 1
        cycle = cycles[0]
        assert cycle.end_time == base_time + timedelta(minutes=210)
        assert cycle.plateau_start_time == base_time + timedelta(minutes=90)
        assert cycle.plateau_start_temp == 19.2
        assert cycle.dead_time_cycle_minutes == pytest.approx(30.0)
        assert cycle.avg_heating_slope == pytest.approx(1.0)

    def test_sub_cycles_cover_the_heating_phase_up_to_the_plateau(
        self, service_with_splitting, base_time
    ):
        """Sub-cycles stop where the plateau starts and do not carry it themselves."""
        parent = HeatingCycle(
            device_id="my_device_id",
            start_time=base_time,
            end_time=base_time + timedelta(minutes=210),
            target_temp=20.0,
            end_temp=19.2,
            start_temp=18.0,
            dead_time_cycle_minutes=30.0,
            dead_time_end_temp=18.2,
            plateau_start_time=base_time + timedelta(minutes=90),
            plateau_start_temp=19.2,
        )

        cycles = service_with_splitting._split_into_cycles(parent, HistoricalDataSet(data={}), 30)

        assert [c.end_time for c in cycles] == [
            base_time + timedelta(minutes=60),
            base_time + timedelta(minutes=90),
        ]
        assert cycles[-1].end_temp == pytest.approx(19.2)
        assert [c.avg_heating_slope for c in cycles] == pytest.approx([1.0, 1.0])
        assert all(c.plateau_start_time is None for c in cycles)
        assert all(c.plateau_start_temp is None for c in cycles)


class TestExtractCycleLongerThanMaximum:
    """A cycle longer than the maximum duration is cut at it, not discarded."""

    @staticmethod
    def _service(max_minutes: int) -> HeatingCycleService:
        return HeatingCycleService(
            temp_delta_threshold=0.5,
            min_cycle_duration_minutes=5,
            max_cycle_duration_minutes=max_minutes,
        )

    @staticmethod
    async def _extract(service, states, base_time, target: float = 20.0) -> list[HeatingCycle]:
        """Room heating from 18.0 °C, gaining 0.3 °C after 20 min and 19.6 °C at 90 min."""
        dataset = TestExtractLearningStatus._dataset(base_time, states, [m(base_time, target)])
        return await service.extract_heating_cycles(
            "my_device_id", dataset, base_time - timedelta(hours=1), base_time + timedelta(hours=3)
        )

    @pytest.mark.asyncio
    async def test_cycle_as_long_as_the_maximum_is_not_cut(self, base_time):
        """The maximum is included: a 90-minute cycle with a 90-minute maximum is kept whole."""
        states = [_heating(base_time), _heating(base_time + timedelta(minutes=90))]

        (cycle,) = await self._extract(self._service(90), states, base_time)

        assert cycle.end_time == base_time + timedelta(minutes=90)
        assert cycle.end_temp == pytest.approx(19.6)

    @pytest.mark.asyncio
    async def test_longer_cycle_is_cut_with_the_temperature_read_at_the_cut(self, base_time):
        """The cut cycle ends at the maximum, with the last reading before it."""
        states = [_heating(base_time), _heating(base_time + timedelta(minutes=90))]

        (cycle,) = await self._extract(self._service(60), states, base_time)

        assert cycle.end_time == base_time + timedelta(minutes=60)
        assert cycle.end_temp == pytest.approx(19.0)
        assert cycle.dead_time_cycle_minutes == pytest.approx(20.0)
        assert cycle.avg_heating_slope == pytest.approx(1.05)

    @pytest.mark.asyncio
    async def test_disturbance_after_the_cut_is_ignored(self, base_time):
        """A safety preset recorded after the cut does not disturb the cut cycle."""
        states = [
            _heating(base_time),
            _heating(base_time + timedelta(minutes=75), preset_mode="safety"),
            _heating(base_time + timedelta(minutes=90)),
        ]

        (cycle,) = await self._extract(self._service(60), states, base_time)

        assert cycle.end_time == base_time + timedelta(minutes=60)
        assert cycle.disturbed is False

    @pytest.mark.asyncio
    async def test_cycle_unfinished_when_the_data_ends_is_cut_too(self, base_time):
        """A cycle still heating when the data ends is cut at the maximum, not discarded."""
        states = [_heating(base_time), _heating(base_time + timedelta(minutes=90))]

        cycles = await self._extract(self._service(60), states, base_time, target=22.0)

        assert [c.end_time for c in cycles] == [base_time + timedelta(minutes=60)]
