"""Outcome of reading days again from the recorder on request (#352)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class ReextractionReport:
    """What a requested re-extraction found and stored.

    Attributes:
        start_date: First day read again (inclusive).
        end_date: Last day read again (inclusive).
        cycles_found: Heating cycles found on these days.
        cycles_added: Those that were not stored yet, and now are.
        failed_days: Days that could not be processed. They stay unexplored, so the next
            refreshes read them again without a new request.
    """

    start_date: date
    end_date: date
    cycles_found: int
    cycles_added: int
    failed_days: tuple[date, ...] = ()
