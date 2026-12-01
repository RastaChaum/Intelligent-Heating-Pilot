"""Derive the prediction confidence from the measured arrivals of driven preheats (#301)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from statistics import fmean, median

from ..constants import (
    ARRIVAL_FULL_CONFIDENCE_PREHEATS,
    ARRIVAL_SCORE_ASYMMETRY,
    ARRIVAL_SCORE_HALF_WIDTH_MINUTES,
    ARRIVAL_TOLERANCE_MINUTES,
    ARRIVAL_WEIGHT_HALF_LIFE_DAYS,
)
from ..value_objects.preheat_arrival import (
    ArrivalPriority,
    PredictionConfidence,
    PreheatOutcome,
)

_SECONDS_PER_DAY = 86400.0
_HALF = 0.5


class PredictionConfidenceService:
    """Tell how close to its slot IHP gets the room to its target.

    Each measured preheat scores on a bell curve of its arrival error: 100 % on the slot,
    50 % at the half-width (30 minutes, wider for a slow room), close to 0 % beyond twice
    it. The bell is slightly narrower on the side the priority punishes: lateness for
    comfort, earliness for economy. A step at a tolerance would score 14 minutes like a
    perfect arrival and 16 minutes like three hours; the bell rewards every improvement.

    The confidence is the mean score, each preheat weighted by its age (half as much every
    ``ARRIVAL_WEIGHT_HALF_LIFE_DAYS``), then scaled down while fewer than
    ``ARRIVAL_FULL_CONFIDENCE_PREHEATS`` are measured. The error statistics are plain,
    unweighted: they describe what happened, not what to expect. Preheats left out (a user
    change, a disturbance) are ignored altogether.
    """

    def __init__(self, priority: ArrivalPriority = ArrivalPriority.COMFORT) -> None:
        """Initialize the service.

        Args:
            priority: Which miss is punished more: lateness (comfort) or earliness (economy).
        """
        self._priority = priority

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
                priority=self._priority,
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
            priority=self._priority,
        )

    def arrival_score(self, outcome: PreheatOutcome) -> float:
        """Score one arrival between 0.0 and 1.0 on the asymmetric bell.

        Args:
            outcome: A measured preheat.

        Returns:
            ``0.5 ** (error / half_width) ** 2``, with the half-width of the error's side.
        """
        error = outcome.error_minutes
        half_width = self._half_width(outcome.tolerance_minutes, late=error > 0)
        return float(_HALF ** ((error / half_width) ** 2))

    def _half_width(self, tolerance_minutes: float, late: bool) -> float:
        """Half-width of one side of the bell: narrower on the side the priority punishes."""
        base = ARRIVAL_SCORE_HALF_WIDTH_MINUTES * tolerance_minutes / ARRIVAL_TOLERANCE_MINUTES
        punished_late = self._priority is ArrivalPriority.COMFORT
        if late == punished_late:
            return base / ARRIVAL_SCORE_ASYMMETRY
        return base * ARRIVAL_SCORE_ASYMMETRY

    def _confidence(self, counted: Sequence[PreheatOutcome], now: datetime) -> float:
        """Age-weighted mean score, scaled by how many preheats back it."""
        weights = [self._weight(o, now) for o in counted]
        scored = sum(w * self.arrival_score(o) for w, o in zip(weights, counted, strict=True))
        mean_score = scored / sum(weights)
        evidence = min(1.0, len(counted) / ARRIVAL_FULL_CONFIDENCE_PREHEATS)
        return max(0.0, min(1.0, mean_score * evidence))

    @staticmethod
    def _weight(outcome: PreheatOutcome, now: datetime) -> float:
        """Weight of a preheat by its age; a slot in the future (clock change) weighs fully."""
        age_days = max(0.0, (now - outcome.slot_time).total_seconds() / _SECONDS_PER_DAY)
        return float(_HALF ** (age_days / ARRIVAL_WEIGHT_HALF_LIFE_DAYS))
