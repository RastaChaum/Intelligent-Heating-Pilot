"""Slot start times read from a scheduler, on the clock of the home.

Schedulers publish the start of their next slot in several forms. ha-chauffage's "Next change"
is a timestamp sensor, which Home Assistant always states in UTC; other schedulers give the
home's local time, with or without an offset. The learning files each heating cycle under an
hour of the home's clock, and a slot reads its learned slope under the hour of its own wall
clock (see ``contextual_hour``). A slot start left in UTC would read the hour one or two hours
before its own, outside UTC (#365). Every scheduler reader brings its slot start to the home's
time zone here, whatever form it came in.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from homeassistant.util import dt as dt_util


def parse_slot_start(raw: Any) -> datetime | None:
    """Read a slot start and put it on the clock of the home.

    Args:
        raw: The start as a scheduler publishes it: a datetime or an ISO 8601 string, with or
            without an offset. A start without an offset is read as the home's local time.

    Returns:
        The same instant in the home's time zone, or None when there is no start or it is not
        a date and time.
    """
    parsed = raw if isinstance(raw, datetime) else _parse(raw)
    return dt_util.as_local(parsed) if parsed is not None else None


def _parse(raw: Any) -> datetime | None:
    return dt_util.parse_datetime(str(raw)) if raw else None
