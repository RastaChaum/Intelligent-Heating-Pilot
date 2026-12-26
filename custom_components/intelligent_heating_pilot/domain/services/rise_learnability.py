"""Whether an identified rise can be learned from (#351).

One explainable reason replaces the threshold verdicts of the current extraction
(``no_heating_phase``, ``no_heating_slope``): a rise whose fit is too poor is "not
identifiable". A rise whose slope is far above the device's usual slope was inflated by another
heat source during the demand (sun, cooking) and is excluded. A short burst of such heat is found by ``warming_anomaly`` (#310).
"""

from __future__ import annotations

import statistics
from dataclasses import replace

from ..constants import (
    RISE_IMPLAUSIBLE_SLOPE_RATIO,
    RISE_MAX_RMSE_C,
    RISE_MIN_AMPLITUDE_C,
    RISE_MIN_R_SQUARED,
    RISE_MIN_READINGS,
    RISE_PLAUSIBILITY_MIN_REFERENCES,
    TEMP_FLOAT_TOLERANCE_C,
)
from ..value_objects.heating_rise import HeatingRise, RiseFit, RiseVerdict


def fit_verdict(fit: RiseFit | None, readings: int) -> RiseVerdict:
    """Whether a fit identifies the rise well enough to learn from it.

    Args:
        fit: The fitted model, or None when no rising model could be fitted.
        readings: Indoor readings after the anchor.

    Returns:
        ``LEARNABLE``, or ``NOT_IDENTIFIABLE`` when there are too few readings, the residuals
        exceed sensor noise, the model explains too little of the variation or the room gained
        less than one sensor step or two.
    """
    if fit is None or readings < RISE_MIN_READINGS:
        return RiseVerdict.NOT_IDENTIFIABLE
    if fit.rmse > RISE_MAX_RMSE_C or fit.r_squared < RISE_MIN_R_SQUARED:
        return RiseVerdict.NOT_IDENTIFIABLE
    if fit.amplitude < RISE_MIN_AMPLITUDE_C - TEMP_FLOAT_TOLERANCE_C:
        return RiseVerdict.NOT_IDENTIFIABLE
    return RiseVerdict.LEARNABLE


def reference_slope(rises: list[HeatingRise]) -> float | None:
    """Median slope of the learnable rises, if there are enough of them to be a reference."""
    slopes = [rise.fit.slope_per_hour for rise in rises if rise.learnable and rise.fit]
    if len(slopes) < RISE_PLAUSIBILITY_MIN_REFERENCES:
        return None
    return statistics.median(slopes)


def flag_implausible_slopes(rises: list[HeatingRise], reference: float | None) -> list[HeatingRise]:
    """Mark the learnable rises whose slope is implausible against a reference slope.

    Args:
        rises: Identified rises.
        reference: The device's usual slope in °C/h; None skips the check.

    Returns:
        The rises, those above ``RISE_IMPLAUSIBLE_SLOPE_RATIO`` times the reference with the
        ``IMPLAUSIBLE_SLOPE`` verdict.
    """
    if reference is None or reference <= 0:
        return list(rises)
    limit = reference * RISE_IMPLAUSIBLE_SLOPE_RATIO
    return [
        replace(rise, verdict=RiseVerdict.IMPLAUSIBLE_SLOPE)
        if rise.learnable and rise.fit is not None and rise.fit.slope_per_hour > limit
        else rise
        for rise in rises
    ]
