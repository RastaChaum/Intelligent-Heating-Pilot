"""Recorded histories of a cooling room, for the tests of the cooling model (#332)."""

from __future__ import annotations

import math
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from custom_components.intelligent_heating_pilot.domain.interfaces import (
    ICoolingSegmentStore,
    ISunReader,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cooling import (
    CoolingSample,
    CoolingSegment,
    CoolingSegmentEnd,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.daylight_period import (
    DaylightPeriod,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)

# A winter evening: the sun set long before, and rises at 07:45 UTC the next morning
STOP = datetime(2026, 12, 10, 22, 0, tzinfo=UTC)
ROOM_TEMP = 20.0
OUTDOOR_TEMP = 5.0
COMFORT = 20.0
ECO = 16.0


def daylight(first: datetime = STOP, days: int = 12) -> list[DaylightPeriod]:
    """Daylight from 07:45 to 16:15 UTC, from the day before the given one."""
    midnight = first.replace(hour=0, minute=0)
    return [
        DaylightPeriod(
            midnight + timedelta(days=day, hours=7, minutes=45),
            midnight + timedelta(days=day, hours=16, minutes=15),
        )
        for day in range(-1, days)
    ]


def left(hours: float, speed: float = 20.0, shape: float = 1.0) -> float:
    """Share of the indoor-outdoor gap left after some time."""
    return math.exp(-((hours / speed) ** shape))


def make_segment(
    night: int = 0,
    hours: float = 8.0,
    speed: float = 20.0,
    shape: float = 1.0,
    outdoor: float | None = OUTDOOR_TEMP,
    gap: float = ROOM_TEMP - OUTDOOR_TEMP,
) -> CoolingSegment:
    """The exact segment of a room following the model."""
    base = ROOM_TEMP - gap
    return CoolingSegment(
        start_time=STOP + timedelta(days=night),
        start_temp=ROOM_TEMP,
        duration_minutes=hours * 60,
        end_reason=CoolingSegmentEnd.HEATING_RESUMED,
        samples=tuple(
            CoolingSample(
                minutes,
                base + gap * left(minutes / 60, speed, shape),
                base if outdoor is not None else None,
            )
            for minutes in (30, 60, 90, 120, 180, 240, 360, 480)
            if minutes <= hours * 60
        ),
    )


class RoomHistory:
    """Builds the history set of a room, record by record."""

    def __init__(self) -> None:
        self.data: dict[HistoricalDataKey, list[HistoricalMeasurement]] = {}

    def add(
        self, key: HistoricalDataKey, time: datetime, value: Any, **attributes: Any
    ) -> RoomHistory:
        self.data.setdefault(key, []).append(
            HistoricalMeasurement(time, value, attributes, "climate.room")
        )
        return self

    def climate(
        self,
        time: datetime,
        temp: float,
        action: str | None = "idle",
        mode: str = "heat",
        target: float = ECO,
        preset: str | None = None,
    ) -> RoomHistory:
        """A state of the climate; without action, it does not publish hvac_action."""
        attributes: dict[str, Any] = {"hvac_mode": mode}
        if action is not None:
            attributes["hvac_action"] = action
        if preset is not None:
            attributes["preset_mode"] = preset
        self.add(HistoricalDataKey.INDOOR_TEMP, time, temp, **attributes)
        return self.add(HistoricalDataKey.TARGET_TEMP, time, target, **attributes)

    def outdoor(self, time: datetime, temp: float = OUTDOOR_TEMP) -> RoomHistory:
        return self.add(HistoricalDataKey.OUTDOOR_TEMP, time, temp)

    def window(self, time: datetime, is_open: bool) -> RoomHistory:
        return self.add(HistoricalDataKey.WINDOW_OPEN, time, is_open)

    def night(
        self,
        night: int = 0,
        hours: float = 4.0,
        action: bool = True,
        mode: str = "heat",
        speed: float = 20.0,
        shape: float = 1.0,
        resume: bool = True,
    ) -> RoomHistory:
        """A night: heating until 22:00, cooling with a record every 10 min, heating again."""
        stop = STOP + timedelta(days=night)
        self.climate(
            stop - timedelta(hours=1), ROOM_TEMP, "heating" if action else None, target=COMFORT
        )
        self.outdoor(stop - timedelta(hours=2))
        for step in range(int(hours * 6)):
            temp = OUTDOOR_TEMP + 15 * left(step / 6, speed, shape)
            self.climate(
                stop + timedelta(minutes=10 * step), temp, "idle" if action else None, mode
            )
        if resume:
            end = stop + timedelta(hours=hours)
            temp = OUTDOOR_TEMP + 15 * left(hours, speed, shape)
            self.climate(end, temp, "heating" if action else None, target=COMFORT)
        return self

    def build(self) -> HistoricalDataSet:
        return HistoricalDataSet(data=self.data)


class FakeSunReader(ISunReader):
    """The winter daylight of ``daylight()``."""

    async def get_daylight_periods(self, start: datetime, end: datetime) -> list[DaylightPeriod]:
        return daylight()


class InMemorySegmentStore(ICoolingSegmentStore):
    """Keeps the segments in memory; can fail like a full disk."""

    def __init__(self, segments: Sequence[CoolingSegment] = ()) -> None:
        self.segments = tuple(segments)
        self.fails = False
        self.saves = 0

    async def load(self) -> tuple[CoolingSegment, ...]:
        return self.segments

    async def replace(self, segments: tuple[CoolingSegment, ...]) -> None:
        if self.fails:
            raise OSError("No space left on device")
        self.saves += 1
        self.segments = segments
