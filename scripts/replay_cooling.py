#!/usr/bin/env python3
"""Measure the cooling model (#332) on a recorded Home Assistant history.

Each night is predicted from the other nights of the same room, and compared with what was
measured. The report gives, per room:

- the nights that can be learned from, and why the other stops of the heater are not;
- the median error at each duration, next to a single coefficient (Newton's law);
- the same without the window sensor, then as if the thermostat did not publish hvac_action,
  which is what a standard climate would get.

Input: the JSON of the Home Assistant history API, with the climates, the outdoor source and the
window sensors in one file. Do not use ``minimal_response`` nor ``no_attributes``: the attributes
of the climates are needed.

    curl -s -H "Authorization: Bearer $HA_TOKEN" -o history.json \\
      "$HA_URL/api/history/period/2026-12-17T00:00:00+01:00?end_time=2026-12-27T00:00:00%2B01:00\\
    &filter_entity_id=climate.living_room,sensor.outdoor_temperature,\\
    binary_sensor.living_room_window_state"

    poetry run python scripts/replay_cooling.py history.json \\
      --latitude 47.2 --longitude -1.5 --outdoor sensor.outdoor_temperature \\
      --window climate.living_room=binary_sensor.living_room_window_state

A list of states, or a mapping of entity IDs to states, is accepted too.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from astral import Observer
from astral.sun import sunrise, sunset

from custom_components.intelligent_heating_pilot.domain.constants import COOLING_SAMPLE_MINUTES
from custom_components.intelligent_heating_pilot.domain.services.cooling_segment_detector import (
    CoolingSegmentDetector,
)
from custom_components.intelligent_heating_pilot.domain.services.thermal_model_service import (
    ThermalModelService,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.cooling import (
    CoolingDetection,
    CoolingSegment,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.daylight_period import (
    DaylightPeriod,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.historical_data import (
    HistoricalDataKey,
    HistoricalDataSet,
    HistoricalMeasurement,
)

State = dict[str, Any]


def states_by_entity(raw: Any) -> dict[str, list[State]]:
    """Group the states of a history export by entity, in time order."""
    if isinstance(raw, dict):
        groups = [[{"entity_id": key, **state} for state in states] for key, states in raw.items()]
    else:
        groups = [item if isinstance(item, list) else [item] for item in raw]
    entities: dict[str, list[State]] = {}
    for group in groups:
        # Home Assistant may name the entity in the first state of a group only
        entity_id = next((state["entity_id"] for state in group if state.get("entity_id")), None)
        for state in group:
            name = state.get("entity_id") or entity_id
            if name:
                entities.setdefault(name, []).append(state)
    for states in entities.values():
        states.sort(key=time_of)
    return entities


def time_of(state: State) -> datetime:
    """When a state was recorded, in UTC."""
    raw = state.get("last_updated") or state["last_changed"]
    time = datetime.fromisoformat(raw)
    return time.replace(tzinfo=UTC) if time.tzinfo is None else time.astimezone(UTC)


def number(value: Any) -> float | None:
    """A finite number, or None."""
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def room_history(
    climate: Sequence[State],
    outdoor: Sequence[State],
    window: Sequence[State],
    without_action: bool = False,
) -> HistoricalDataSet:
    """The history set IHP would read for a room, from exported states."""
    data: dict[HistoricalDataKey, list[HistoricalMeasurement]] = {}

    def add(key: HistoricalDataKey, state: State, value: Any, attributes: dict[str, Any]) -> None:
        if value is not None:
            data.setdefault(key, []).append(
                HistoricalMeasurement(time_of(state), value, attributes, state.get("entity_id", ""))
            )

    for state in climate:
        if state.get("state") in ("unavailable", "unknown"):
            continue
        attributes = dict(state.get("attributes") or {})
        attributes.setdefault("hvac_mode", state.get("state"))
        if without_action:
            attributes.pop("hvac_action", None)
        add(
            HistoricalDataKey.INDOOR_TEMP,
            state,
            number(attributes.get("current_temperature")),
            attributes,
        )
        add(HistoricalDataKey.TARGET_TEMP, state, number(attributes.get("temperature")), attributes)
    for state in outdoor:
        value = number(state.get("state"))
        if value is None:  # a weather entity keeps its temperature in an attribute
            value = number((state.get("attributes") or {}).get("temperature"))
        add(HistoricalDataKey.OUTDOOR_TEMP, state, value, {})
    for state in window:
        if state.get("state") in ("on", "off"):
            add(HistoricalDataKey.WINDOW_OPEN, state, state["state"] == "on", {})
    return HistoricalDataSet(data=data)


def daylight_between(
    start: datetime, end: datetime, latitude: float, longitude: float
) -> list[DaylightPeriod]:
    """Daylight periods over the history; a day without sunrise or sunset has none."""
    observer = Observer(latitude, longitude)
    periods = []
    day: date = start.date() - timedelta(days=1)
    while day <= end.date() + timedelta(days=1):
        with contextlib.suppress(ValueError):
            rise, fall = sunrise(observer, day), sunset(observer, day)
            if fall <= rise:  # far from Greenwich, the UTC day starts in daylight
                fall = sunset(observer, day + timedelta(days=1))
            periods.append(DaylightPeriod(rise, fall))
        day += timedelta(days=1)
    return periods


def newton_errors(segments: Sequence[CoolingSegment]) -> dict[int, list[float]]:
    """Errors of a single coefficient, fitted between the ends of the other segments."""
    rates: list[float | None] = []
    for segment in segments:
        sample = segment.samples[-1]
        gap = segment.gap_at_start(sample)
        rates.append(
            -math.log((sample.indoor_temp - sample.avg_outdoor_temp) / gap) / sample.minutes
            if gap is not None and sample.avg_outdoor_temp is not None
            else None
        )
    errors: dict[int, list[float]] = {}
    for index, segment in enumerate(segments):
        others = [r for i, r in enumerate(rates) if i != index and r is not None]
        if len(others) < 3:
            continue
        for sample in segment.samples:
            gap = segment.gap_at_start(sample)
            if gap is None or sample.avg_outdoor_temp is None:
                continue
            predicted = sample.avg_outdoor_temp + gap * math.exp(-median(others) * sample.minutes)
            errors.setdefault(sample.minutes, []).append(abs(predicted - sample.indoor_temp))
    return errors


def model_errors(segments: Sequence[CoolingSegment]) -> dict[int, list[float]]:
    """Errors of the shipped model, each segment being predicted from the others."""
    service = ThermalModelService()
    errors: dict[int, list[float]] = {}
    for index, segment in enumerate(segments):
        model = service.learn([*segments[:index], *segments[index + 1 :]])
        for sample in segment.samples:
            if model is not None and model.uses_outdoor and segment.gap_at_start(sample) is None:
                continue
            forecast = service.predict_temperature(
                model, segment.start_temp, sample.avg_outdoor_temp, sample.minutes
            )
            if forecast.value is not None:
                errors.setdefault(sample.minutes, []).append(
                    abs(forecast.value - sample.indoor_temp)
                )
    return errors


def print_errors(title: str, errors: dict[int, list[float]]) -> None:
    """Print the median error and the number of nights at each duration."""
    cells = (
        f"{median(errors[m]):.2f} ({len(errors[m])})" if m in errors else "-"
        for m in COOLING_SAMPLE_MINUTES
    )
    print(f"  {title:<24}" + "".join(f"{cell:>11}" for cell in cells))


def print_room(name: str, variants: Iterable[tuple[str, CoolingDetection]]) -> None:
    """Print the report of a room."""
    service = ThermalModelService()
    print(f"\n{name}")
    print(f"  {'median error in °C':<24}" + "".join(f"{m:>7} min" for m in COOLING_SAMPLE_MINUTES))
    details = []
    for title, detection in variants:
        segments = detection.segments
        print_errors(title, model_errors(segments))
        if not details:
            print_errors("single coefficient", newton_errors(segments))
        ends = Counter(segment.end_reason.value for segment in segments)
        left_out = Counter(rejection.value for rejection in detection.rejections)
        model = service.learn(segments)
        report = service.report(len(segments), model)
        lost = ", ".join(f"{m / 60:g} h: {loss:.1f}" for m, loss in report.lost_by_minutes)
        details.append(
            f"  {title}: {len(segments)} nights, ended by {dict(ends)}; left out {dict(left_out)}"
            + (f"\n    shape {model.shape:.2f}, °C lost: {lost}" if model else "\n    not learned")
        )
    print("\n".join(details))


def parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    """Read the command line."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("history", type=Path)
    parser.add_argument("--latitude", type=float, required=True)
    parser.add_argument("--longitude", type=float, required=True)
    parser.add_argument("--outdoor", help="outdoor temperature sensor or weather entity")
    parser.add_argument("--window", action="append", default=[], metavar="CLIMATE=BINARY_SENSOR")
    parser.add_argument("--until", help="end of the export, by default its last state")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """Replay the history of every climate of the export."""
    args = parse_args(argv)
    entities = states_by_entity(json.loads(args.history.read_text(encoding="utf-8")))
    climates = sorted(entity for entity in entities if entity.startswith("climate."))
    windows = dict(pair.split("=", 1) for pair in args.window)
    missing = [e for e in [args.outdoor, *windows, *windows.values()] if e and e not in entities]
    if not climates or missing:
        print(f"Missing from the export: {missing or 'any climate entity'}", file=sys.stderr)
        return 1

    times = [time_of(state) for states in entities.values() for state in states]
    until = time_of({"last_updated": args.until}) if args.until else max(times)
    daylight = daylight_between(min(times), until, args.latitude, args.longitude)
    detector = CoolingSegmentDetector()
    outdoor = entities.get(args.outdoor, []) if args.outdoor else []
    for climate in climates:
        window = entities.get(windows.get(climate, ""), [])
        histories = [("as recorded", room_history(entities[climate], outdoor, window))]
        if window:
            histories.append(("no window sensor", room_history(entities[climate], outdoor, [])))
        histories.append(
            ("no hvac_action", room_history(entities[climate], outdoor, [], without_action=True))
        )
        print_room(
            climate, [(title, detector.detect(h, daylight, until)) for title, h in histories]
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
