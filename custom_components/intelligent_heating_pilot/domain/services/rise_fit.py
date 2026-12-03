"""Fit dead time and heating slope on a whole rise of the room temperature (#351).

The readings of a rise are resampled on a regular grid, last value held, then fitted with a
continuous piecewise-linear model::

    T(t) = a + b·t                          for t < h1         (dead time, b ≤ 0)
    T(t) = a + b·h1 + s·(t − h1)            for h1 ≤ t < h2    (heating ramp, s > 0)
    T(t) = a + b·h1 + s·(h2 − h1)           for t ≥ h2         (optional plateau)

For given hinges the model is linear in its parameters, so each pair of hinges is a small
least-squares problem. Prefix sums over the grid make each pair O(1): hinges are searched on a
coarse grid, then refined around the best pair. Four variants (flat or sloped first piece, with
or without a plateau) are compared with the Bayesian information criterion, so a plateau or a
sloped first piece is only kept when the data needs it.

Every reading weighs in: one outlier moves the fit by its share of the residuals instead of
deciding where the dead time ends (the 2026-11-28 living-room cycle).
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from ..constants import (
    RISE_HINGE_COARSE_STEP_MINUTES,
    RISE_MIN_PLATEAU_MINUTES,
    RISE_MIN_RAMP_MINUTES,
    RISE_RESAMPLE_STEP_MINUTES,
    RISE_RMSE_FLOOR_C,
)
from ..value_objects.heating_rise import RiseFit

MINUTES_PER_HOUR = 60.0
# Below this, a variance or a determinant is zero: the hinge leaves no point to fit on
_EPSILON = 1e-12
# Parameters of the simplest variant: start level, ramp slope, hinge
_BASE_PARAMETERS = 3


def resample_hold(
    readings: Sequence[tuple[datetime, float]],
    start: datetime,
    end: datetime,
    step_minutes: float = RISE_RESAMPLE_STEP_MINUTES,
    skipped: Sequence[tuple[datetime, datetime]] = (),
) -> list[float] | None:
    """Resample readings on a regular grid from start to end, last value held.

    A sensor only reports when its value changes: between two readings the room is at the
    last one. Resampling gives every minute the same weight, however often the sensor reports.
    Grid points within a skipped interval (a bridged load shedding, when the thermostat did
    not heat) are left out, so consecutive values are one step of heating time apart.

    Args:
        readings: (time, °C) pairs sorted by time.
        start: First grid point, the anchor of the rise.
        end: Last grid point at most.
        step_minutes: Grid step.
        skipped: Intervals, each from its start (included) to its end (excluded), to leave
            out.

    Returns:
        One value per grid point kept, or None when no reading is at or before ``start``: the
        level the rise starts from is then unknown.
    """
    times = [timestamp for timestamp, _ in readings]
    if bisect.bisect_right(times, start) == 0:
        return None
    step = timedelta(minutes=step_minutes)
    count = int((end - start) / step) + 1
    values: list[float] = []
    for index in range(count):
        moment = start + index * step
        if any(first <= moment < last for first, last in skipped):
            continue
        position = bisect.bisect_right(times, moment) - 1
        values.append(readings[position][1])
    return values


@dataclass(frozen=True)
class _Candidate:
    """A least-squares solution for one pair of hinges."""

    sse: float
    start_level: float
    pre_slope: float
    slope: float
    hinge: int
    plateau: int | None


class _PrefixSums:
    """Cumulative sums over the grid of 1, t, t², y, t·y and y², for O(1) range sums."""

    def __init__(self, values: Sequence[float], step_minutes: float) -> None:
        self.step = step_minutes
        self.count = len(values)
        self._sums: list[list[float]] = [[0.0] * (self.count + 1) for _ in range(6)]
        for index, value in enumerate(values):
            time = index * step_minutes
            terms = (1.0, time, time * time, value, time * value, value * value)
            for sums, term in zip(self._sums, terms, strict=True):
                sums[index + 1] = sums[index] + term

    def between(self, first: int, last: int) -> tuple[float, ...]:
        """Sums of 1, t, t², y, t·y and y² over the grid points [first, last)."""
        return tuple(sums[last] - sums[first] for sums in self._sums)


def _solve(sums: _PrefixSums, hinge: int, plateau: int | None, sloped: bool) -> _Candidate | None:
    """Least squares for one pair of hinges; None if degenerate or not a rise.

    The regressors are x(t), the ramp clamped to [0, h2 − h1], and z(t) = min(t, h1) for a
    sloped first piece. Since z = h1 wherever x ≠ 0, Σxz = h1·Σx.
    """
    n = sums.count
    end = plateau if plateau is not None else n
    h1 = hinge * sums.step
    length = end * sums.step - h1 if plateau is not None else 0.0
    c_a, t_a, tt_a, _, ty_a, _ = sums.between(0, hinge)
    c_b, t_b, tt_b, y_b, ty_b, _ = sums.between(hinge, end)
    c_c, _, _, y_c, _, _ = sums.between(end, n)
    _, _, _, s_y, _, s_yy = sums.between(0, n)

    s_x = (t_b - h1 * c_b) + length * c_c
    s_xx = (tt_b - 2 * h1 * t_b + h1 * h1 * c_b) + length * length * c_c
    s_xy = (ty_b - h1 * y_b) + length * y_c
    c_xx = s_xx - s_x * s_x / n
    c_xy = s_xy - s_x * s_y / n
    c_yy = s_yy - s_y * s_y / n

    if not sloped:
        if c_xx <= _EPSILON:
            return None
        slope = c_xy / c_xx
        sse = c_yy - slope * c_xy
        pre_slope, s_z = 0.0, 0.0
    else:
        s_z = t_a + h1 * (c_b + c_c)
        s_zz = tt_a + h1 * h1 * (c_b + c_c)
        s_zy = ty_a + h1 * (y_b + y_c)
        c_zz = s_zz - s_z * s_z / n
        c_zy = s_zy - s_z * s_y / n
        c_xz = h1 * s_x - s_x * s_z / n
        determinant = c_xx * c_zz - c_xz * c_xz
        if determinant <= _EPSILON:
            return None
        slope = (c_xy * c_zz - c_zy * c_xz) / determinant
        pre_slope = (c_zy * c_xx - c_xy * c_xz) / determinant
        if pre_slope >= 0:
            return None
        sse = c_yy - slope * c_xy - pre_slope * c_zy

    if slope <= 0:
        return None
    start_level = (s_y - slope * s_x - pre_slope * s_z) / n
    return _Candidate(max(sse, 0.0), start_level, pre_slope, slope, hinge, plateau)


def _hinge_pairs(
    n: int, step_minutes: float, hinges: range, plateaus: range | None
) -> list[tuple[int, int | None]]:
    """Valid (hinge, plateau start) index pairs: a ramp, and a plateau, long enough.

    Without ``plateaus`` the ramp runs to the last point.
    """
    min_ramp = math.ceil(RISE_MIN_RAMP_MINUTES / step_minutes)
    if plateaus is None:
        return [(hinge, None) for hinge in hinges if 0 <= hinge <= n - 1 - min_ramp]
    min_plateau = math.ceil(RISE_MIN_PLATEAU_MINUTES / step_minutes)
    return [
        (hinge, start)
        for hinge in hinges
        if hinge >= 0
        for start in plateaus
        if hinge + min_ramp <= start <= n - min_plateau
    ]


def _best(
    sums: _PrefixSums, pairs: list[tuple[int, int | None]], sloped: bool
) -> _Candidate | None:
    """The candidate with the lowest residuals among the given hinge pairs."""
    best: _Candidate | None = None
    for hinge, plateau in pairs:
        candidate = _solve(sums, hinge, plateau, sloped)
        if candidate is not None and (best is None or candidate.sse < best.sse):
            best = candidate
    return best


def _search(sums: _PrefixSums, plateau: bool, sloped: bool) -> _Candidate | None:
    """Best hinges of one variant: a coarse grid search, then a refinement around it."""
    n, step = sums.count, sums.step
    coarse = max(1, round(RISE_HINGE_COARSE_STEP_MINUTES / step))
    grid = range(0, n, coarse)
    coarse_best = _best(sums, _hinge_pairs(n, step, grid, grid if plateau else None), sloped)
    if coarse_best is None:
        return None
    hinges = _around(coarse_best.hinge, coarse)
    plateaus = _around(coarse_best.plateau, coarse) if coarse_best.plateau is not None else None
    fine_best = _best(sums, _hinge_pairs(n, step, hinges, plateaus), sloped)
    return fine_best if fine_best is not None and fine_best.sse <= coarse_best.sse else coarse_best


def _around(index: int, coarse: int) -> range:
    """Grid indices strictly closer to index than one coarse step."""
    return range(index - coarse + 1, index + coarse)


def _bic(candidate: _Candidate, n: int, parameters: int) -> float:
    """Bayesian information criterion of a candidate, with a floor on the residual level."""
    variance = max(candidate.sse / n, RISE_RMSE_FLOOR_C * RISE_RMSE_FLOOR_C)
    return n * math.log(variance) + parameters * math.log(n)


def fit_rise(
    values: Sequence[float], step_minutes: float = RISE_RESAMPLE_STEP_MINUTES
) -> RiseFit | None:
    """Fit the piecewise-linear rise model on resampled values.

    Args:
        values: Indoor temperature on a regular grid starting at the anchor.
        step_minutes: Grid step.

    Returns:
        The variant with the lowest BIC and its quality, or None when no variant has a
        rising ramp (a flat or falling room, or too few points).
    """
    if not values:
        return None
    origin = values[0]
    sums = _PrefixSums([value - origin for value in values], step_minutes)
    n = sums.count
    scored: list[tuple[float, _Candidate]] = []
    for sloped in (False, True):
        for plateau in (False, True):
            candidate = _search(sums, plateau, sloped)
            if candidate is not None:
                parameters = _BASE_PARAMETERS + int(sloped) + int(plateau)
                scored.append((_bic(candidate, n, parameters), candidate))
    if not scored:
        return None
    best = min(scored, key=lambda item: item[0])[1]
    return _to_fit(best, sums, origin)


def _to_fit(candidate: _Candidate, sums: _PrefixSums, origin: float) -> RiseFit:
    """The domain value of a candidate, with its quality."""
    n, step = sums.count, sums.step
    _, _, _, s_y, _, s_yy = sums.between(0, n)
    total = s_yy - s_y * s_y / n
    return RiseFit(
        dead_time_minutes=candidate.hinge * step,
        slope_per_hour=candidate.slope * MINUTES_PER_HOUR,
        pre_slope_per_hour=candidate.pre_slope * MINUTES_PER_HOUR,
        plateau_minutes=candidate.plateau * step if candidate.plateau is not None else None,
        start_level=candidate.start_level + origin,
        rmse=math.sqrt(candidate.sse / n),
        r_squared=1.0 - candidate.sse / total if total > _EPSILON else 0.0,
        grid_points=n,
        span_minutes=(n - 1) * step,
    )
