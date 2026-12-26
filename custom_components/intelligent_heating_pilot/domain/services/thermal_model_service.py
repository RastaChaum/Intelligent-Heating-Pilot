"""Learn how a room cools from its cooling segments, and predict it (#332)."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from statistics import median

from ..constants import (
    COOLING_DISPLAY_MINUTES,
    COOLING_MAX_SHAPE,
    COOLING_MIN_SEGMENTS,
    COOLING_MIN_SHAPE,
    COOLING_SAMPLE_MINUTES,
    COOLING_SHAPE_STEP,
)
from ..value_objects.cooling import (
    CoolingForecast,
    CoolingModel,
    CoolingReport,
    CoolingSegment,
    CoolingStatus,
    ForecastOutcome,
)

MINUTES_PER_HOUR = 60.0
# How much better a shape must fit to be preferred to one closer to a straight line
_FIT_IMPROVEMENT = 1e-9

# Minutes after the stop, and what ``rate * hours ** shape`` was measured to be by then
_Point = tuple[int, float]


class ThermalModelService:
    """Fits and applies the cooling model of a room. Stateless."""

    def learn(self, segments: Sequence[CoolingSegment]) -> CoolingModel | None:
        """Fit the model on the segments of a room.

        Segments with an outdoor temperature are preferred. The others only serve while there
        are too few of them, so a room without an outdoor source still learns its drop in °C.

        Args:
            segments: The segments to learn from.

        Returns:
            The model, or None with too few usable segments.
        """
        with_outdoor = [points for s in segments if (points := _gap_points(s))]
        if len(with_outdoor) >= COOLING_MIN_SEGMENTS:
            gaps = [gap for s in segments if (gap := _segment_gap(s)) is not None]
            return _fit(with_outdoor, uses_outdoor=True, usual_gap=median(gaps))
        in_degrees = [
            [(sample.minutes, s.start_temp - sample.indoor_temp) for sample in s.samples]
            for s in segments
            if s.samples and not s.has_outdoor_temp
        ]
        if len(in_degrees) >= COOLING_MIN_SEGMENTS:
            return _fit(in_degrees, uses_outdoor=False, usual_gap=None)
        return None

    def predict_temperature(
        self,
        model: CoolingModel | None,
        room_temp: float,
        outdoor_temp: float | None,
        minutes: float,
    ) -> CoolingForecast:
        """Predict the room temperature some time after its heater stops.

        Args:
            model: The learned model, if any.
            room_temp: Room temperature when the heater stops, in °C.
            outdoor_temp: Outdoor temperature expected meanwhile, in °C, if known.
            minutes: Time after the stop.

        Returns:
            The temperature in °C, or why it is not known.
        """
        if (refusal := _refusal(model, outdoor_temp)) is not None or model is None:
            return refusal or CoolingForecast(ForecastOutcome.NOT_LEARNED)
        if minutes > model.max_minutes:
            return CoolingForecast(ForecastOutcome.BEYOND_LEARNED_RANGE)
        gap = room_temp - outdoor_temp if outdoor_temp is not None else 0.0
        return CoolingForecast(
            ForecastOutcome.KNOWN, value=room_temp - _drop(model, gap, max(minutes, 0.0))
        )

    def time_to_cool(
        self,
        model: CoolingModel | None,
        room_temp: float,
        floor_temp: float,
        outdoor_temp: float | None,
    ) -> CoolingForecast:
        """Predict how long a room takes to fall to a temperature once its heater stops.

        Args:
            model: The learned model, if any.
            room_temp: Room temperature when the heater stops, in °C.
            floor_temp: Temperature the room must not fall below, in °C.
            outdoor_temp: Outdoor temperature expected meanwhile, in °C, if known.

        Returns:
            The duration in minutes; beyond the learned range, how long the room is known to
            stay above the floor; or why neither is known.
        """
        if (refusal := _refusal(model, outdoor_temp)) is not None or model is None:
            return refusal or CoolingForecast(ForecastOutcome.NOT_LEARNED)
        if floor_temp >= room_temp:
            return CoolingForecast(ForecastOutcome.KNOWN, value=0.0)
        minutes = _minutes_to_floor(model, room_temp, floor_temp, outdoor_temp)
        if minutes is None or minutes > model.max_minutes:
            return CoolingForecast(
                ForecastOutcome.BEYOND_LEARNED_RANGE, at_least_minutes=float(model.max_minutes)
            )
        return CoolingForecast(ForecastOutcome.KNOWN, value=minutes)

    def report(self, segments_count: int, model: CoolingModel | None) -> CoolingReport:
        """Describe the learning of a room, in °C lost for its usual indoor-outdoor gap.

        Args:
            segments_count: Number of stored segments.
            model: The learned model, if any.

        Returns:
            What the sensor shows.
        """
        losses: dict[int, float] = {}
        if model is not None:
            losses = {
                minutes: _drop(model, model.usual_gap or 0.0, minutes)
                for minutes in COOLING_SAMPLE_MINUTES
                if minutes <= model.max_minutes
            }
        lost = losses.get(COOLING_DISPLAY_MINUTES)
        if segments_count == 0:
            status = CoolingStatus.NO_SEGMENT
        else:
            status = CoolingStatus.LEARNED if lost is not None else CoolingStatus.LEARNING
        return CoolingReport(status, lost, tuple(losses.items()), segments_count, model)


def _gap_points(segment: CoolingSegment) -> list[_Point]:
    """The usable samples of a segment, as ``-ln(share of the gap left)``."""
    points = []
    for sample in segment.samples:
        gap = segment.gap_at_start(sample)
        if gap is not None and sample.avg_outdoor_temp is not None:
            share = (sample.indoor_temp - sample.avg_outdoor_temp) / gap
            points.append((sample.minutes, -math.log(share)))
    return points


def _segment_gap(segment: CoolingSegment) -> float | None:
    """The gap of a segment at its first usable sample."""
    gaps = (segment.gap_at_start(sample) for sample in segment.samples)
    return next((gap for gap in gaps if gap is not None), None)


def _fit(
    segments: Sequence[Sequence[_Point]], uses_outdoor: bool, usual_gap: float | None
) -> CoolingModel:
    """Fit the rate and the shape together, minimising the sum of absolute errors.

    Absolute errors keep a minority of odd nights (a window nobody reported) from moving the
    result. For a given shape the best rate is a weighted median, so only shapes are searched.
    """
    points = [point for segment in segments for point in segment]
    best: tuple[float, float, float] | None = None
    for shape in _shapes():
        rate = max(_best_rate(points, shape), 0.0)
        error = sum(abs(value - rate * math.pow(_hours(m), shape)) for m, value in points)
        if best is None or error < best[0] - _FIT_IMPROVEMENT:
            best = (error, rate, shape)
    assert best is not None  # noqa: S101  there is at least one shape
    reached = sorted((max(m for m, _ in segment) for segment in segments), reverse=True)
    return CoolingModel(
        rate=best[1],
        shape=best[2],
        uses_outdoor=uses_outdoor,
        max_minutes=reached[COOLING_MIN_SEGMENTS - 1],
        segments_count=len(segments),
        usual_gap=usual_gap,
    )


def _shapes() -> list[float]:
    """Shapes to try, closest to 1 first: it is kept when the data cannot tell."""
    steps = round((COOLING_MAX_SHAPE - COOLING_MIN_SHAPE) / COOLING_SHAPE_STEP)
    shapes = [round(COOLING_MIN_SHAPE + i * COOLING_SHAPE_STEP, 4) for i in range(steps + 1)]
    return sorted(shapes, key=lambda shape: abs(shape - 1.0))


def _best_rate(points: Iterable[_Point], shape: float) -> float:
    """The rate minimising the absolute errors for a shape: a weighted median."""
    ratios = sorted(
        (value / math.pow(_hours(m), shape), math.pow(_hours(m), shape)) for m, value in points
    )
    half, passed = sum(weight for _, weight in ratios) / 2, 0.0
    for ratio, weight in ratios:
        passed += weight
        if passed >= half:
            return ratio
    return 0.0


def _hours(minutes: float) -> float:
    return minutes / MINUTES_PER_HOUR


def _refusal(model: CoolingModel | None, outdoor_temp: float | None) -> CoolingForecast | None:
    """Why the model cannot answer, if it cannot."""
    if model is None:
        return CoolingForecast(ForecastOutcome.NOT_LEARNED)
    if model.uses_outdoor and outdoor_temp is None:
        return CoolingForecast(ForecastOutcome.NO_OUTDOOR_TEMP)
    return None


def _drop(model: CoolingModel, gap: float, minutes: float) -> float:
    """°C lost after some time; the gap only matters to a model that uses it."""
    progress = model.rate * math.pow(_hours(minutes), model.shape)
    return gap * (1.0 - math.exp(-progress)) if model.uses_outdoor else progress


def _minutes_to_floor(
    model: CoolingModel, room_temp: float, floor_temp: float, outdoor_temp: float | None
) -> float | None:
    """The inverse of the model, None if the room never falls to the floor."""
    progress = room_temp - floor_temp
    if model.uses_outdoor:
        if outdoor_temp is None or floor_temp <= outdoor_temp:
            return None
        progress = math.log((room_temp - outdoor_temp) / (floor_temp - outdoor_temp))
    if model.rate <= 0:
        return None
    # Through the logarithm: a power of floats may be typed as complex
    return math.exp(math.log(progress / model.rate) / model.shape) * MINUTES_PER_HOUR
