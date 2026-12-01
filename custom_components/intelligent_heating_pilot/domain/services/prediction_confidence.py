"""Derive the prediction confidence from the measured arrivals of driven preheats (#301)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from statistics import fmean, median

from ..constants import (
    ARRIVAL_FULL_CONFIDENCE_PREHEATS,
    ARRIVAL_TOLERANCE_MINUTES,
    ARRIVAL_WEIGHT_HALF_LIFE_DAYS,
)
from ..value_objects.preheat_arrival import PredictionConfidence, PreheatOutcome

_SECONDS_PER_DAY = 86400.0


class PredictionConfidenceService:
    """Tell how often IHP got the room to its target on time.

    The confidence is the share of measured preheats that arrived within their tolerance,
    each weighted by its age (half as much every ``ARRIVAL_WEIGHT_HALF_LIFE_DAYS``), then
    scaled down while fewer than ``ARRIVAL_FULL_CONFIDENCE_PREHEATS`` are measured. The error
    statistics are plain, unweighted: they describe what happened, not what to expect.
    Preheats left out (a user change, a disturbance) are ignored altogether.
    """

    def calculate(self, outcomes: Sequence[PreheatOutcome], now: datetime) -> PredictionConfidence:
        """Return the confidence and the statistics of the measured preheats.

        Args:
            outcomes: Measured preheats, in any order.
            now: Current time (timezone-aware), to weigh preheats by age.

        Returns:
            The confidence; unknown (None) when no preheat counts.
        """
        counted = sorted((o for o in outcomes if o.counts), key=lambda o: o.slot_time)
        if not counted:
            return PredictionConfidence(
                confidence=None,
                preheats_count=0,
                within_tolerance_count=0,
                median_error_minutes=None,
                mean_error_minutes=None,
                mean_absolute_error_minutes=None,
                last_error_minutes=None,
                tolerance_minutes=ARRIVAL_TOLERANCE_MINUTES,
            )
        errors = [o.error_minutes for o in counted]
        return PredictionConfidence(
            confidence=self._confidence(counted, now),
            preheats_count=len(counted),
            within_tolerance_count=sum(1 for o in counted if o.within_tolerance),
            median_error_minutes=median(errors),
            mean_error_minutes=fmean(errors),
            mean_absolute_error_minutes=fmean(abs(e) for e in errors),
            last_error_minutes=errors[-1],
            tolerance_minutes=ARRIVAL_TOLERANCE_MINUTES,
        )

    def _confidence(self, counted: Sequence[PreheatOutcome], now: datetime) -> float:
        """Weighted share of on-time arrivals, scaled by how many preheats back it."""
        weights = [self._weight(o, now) for o in counted]
        on_time = sum(w for w, o in zip(weights, counted, strict=True) if o.within_tolerance)
        share = on_time / sum(weights)
        evidence = min(1.0, len(counted) / ARRIVAL_FULL_CONFIDENCE_PREHEATS)
        return max(0.0, min(1.0, share * evidence))

    @staticmethod
    def _weight(outcome: PreheatOutcome, now: datetime) -> float:
        """Weight of a preheat by its age; a slot in the future (clock change) weighs fully."""
        age_days = max(0.0, (now - outcome.slot_time).total_seconds() / _SECONDS_PER_DAY)
        return float(0.5 ** (age_days / ARRIVAL_WEIGHT_HALF_LIFE_DAYS))
