"""Shared fixtures for the infrastructure adapter tests."""

from __future__ import annotations

from collections.abc import Iterator
from zoneinfo import ZoneInfo

import pytest
from homeassistant.util import dt as dt_util

HOME_TIME_ZONE = ZoneInfo("Europe/Paris")


@pytest.fixture
def home_in_paris() -> Iterator[ZoneInfo]:
    """Set Home Assistant's time zone to Europe/Paris for one test, then restore it.

    Tests default to UTC, where a slot read in UTC and one read on the home's clock agree:
    a time zone away from UTC tells them apart.
    """
    previous = dt_util.DEFAULT_TIME_ZONE
    dt_util.set_default_time_zone(HOME_TIME_ZONE)
    yield HOME_TIME_ZONE
    dt_util.set_default_time_zone(previous)
