"""Unit tests for parse_slot_start: a scheduler's slot start, on the clock of the home (#365)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from custom_components.intelligent_heating_pilot.domain.services.contextual_hour import (
    contextual_hour,
)
from custom_components.intelligent_heating_pilot.infrastructure.adapters.slot_time import (
    parse_slot_start,
)

pytestmark = pytest.mark.usefixtures("home_in_paris")


@pytest.mark.parametrize(
    ("raw", "local_hour", "offset_hours"),
    [
        ("2026-12-16T14:30:00+00:00", 15, 1),  # winter: UTC+1
        ("2026-07-16T13:30:00+00:00", 15, 2),  # summer: UTC+2
        ("2026-12-16T14:30:00Z", 15, 1),
    ],
)
def test_a_utc_start_is_read_on_the_home_clock(
    raw: str, local_hour: int, offset_hours: int
) -> None:
    start = parse_slot_start(raw)

    assert start is not None
    assert (start.hour, start.minute) == (local_hour, 30)
    assert start.utcoffset() == timedelta(hours=offset_hours)
    assert contextual_hour(start) == local_hour


def test_the_instant_is_kept() -> None:
    assert parse_slot_start("2026-12-16T14:30:00+00:00") == datetime(
        2026, 12, 16, 14, 30, tzinfo=UTC
    )


def test_a_start_with_the_home_offset_is_unchanged() -> None:
    start = parse_slot_start("2026-12-16T15:30:00+01:00")

    assert start is not None
    assert (start.hour, start.minute) == (15, 30)


def test_a_start_without_offset_is_the_home_local_time() -> None:
    start = parse_slot_start("2026-12-16T15:30:00")

    assert start is not None
    assert (start.hour, start.utcoffset()) == (15, timedelta(hours=1))


def test_a_datetime_is_brought_to_the_home_clock() -> None:
    start = parse_slot_start(datetime(2026, 12, 16, 14, 30, tzinfo=UTC))

    assert start is not None
    assert start.hour == 15


@pytest.mark.parametrize("raw", [None, "", "not a date", 0])
def test_no_start_or_a_bad_one_gives_none(raw: object) -> None:
    assert parse_slot_start(raw) is None
