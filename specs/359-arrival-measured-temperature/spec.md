---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: approved
---

# Feature Specification: A Preheat's Arrival Is Measured on the Room Sensor

**Feature Branch**: `fix/issue-359-arrival-measured-temperature`
**Created**: 2026-12-06
**Status**: Approved
**Input**: GitHub issue #359 — "A preheat's arrival is measured on the smoothed temperature and
interpolated, so an on-time room is reported late"

## Context

Since #301, IHP measures when each preheat it drives gets the room to its target. The arrival error
feeds the card's last preheat badge and the prediction confidence, and since #351 the comparison of
learning modes.

The tracker reads the room temperature the anticipation reads: Versatile Thermostat's `ema_temp`
since #258. That smoothing keeps the anticipated start from following the sensor's last digit, but
it lags the room. The arrival time is then interpolated between the last reading below the arrival
level and the first one at or above it.

### What the history shows (06/12, living room, slot 09:15 local, target 20 °C, IHP v0.9.0)

| Time | `current_temperature` | `ema_temp` |
|---|---|---|
| 08:45 | 19.8 | 19.6 |
| 09:09:33 | **20.0** | 19.8 |
| 09:15 (slot) | 20.0 | 19.8 |
| 09:54:04 | 20.2 | 20.01 |

Recorded: `error_minutes: 15.8`, `gap_at_slot: 0.2`. The 19.9 °C arrival level is placed at
09:30:45, between `ema_temp` 19.8 at 09:09:33 and 20.01 at 09:54:04. The room arrived at 09:09:33,
5.5 minutes early.

## Clarifications

### Session 2026-12-06

- Q: Which temperature measures the arrival? → A: The thermostat's measured room temperature,
  `current_temperature`. The anticipation keeps `ema_temp` (#258): a toggling reading must not move
  the start, but the arrival is a fact about the room, and the sensor is what saw it.
- Q: Who reads it? → A: The arrival tracker, from the climate data reader it already uses for
  disturbances (`IClimateDataReader.get_measured_temperature()`). It no longer takes the
  anticipation's temperature, so the two cannot be mixed up again.
- Q: Interpolate or not? → A: Not. A room sensor reports on change and holds its value until the
  next report, so the time of the first reading at or above the level is when the room got there.
  Interpolating across a hold invents a time no reading supports: across 45 minutes here, and in
  the other direction with the raw sensor (19.8 held since before 08:45).
- Q: What times the readings? → A: Unchanged: the anticipation cycle that reads them. A
  recalculation runs on every change of `ema_temp`, which VTherm recomputes on each sensor report,
  so a sensor report is read within the same cycle. Triggering on raw changes is out of scope
  (#258 decision).
- Q: A thermostat without `current_temperature`? → A: No reading is taken; a preheat without any
  reading is not measured, as today when the room temperature is unknown.
- Q: Already recorded outcomes? → A: Kept as they are. They age out with the retention.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — An on-time room is reported on time (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a preheat for a 09:15 slot with a target of 20 °C, **When** the sensor reads 19.8 °C
   then 20.0 °C at 09:09:33 while the smoothed temperature stays at 19.8 °C, **Then** the preheat
   is recorded 5.5 minutes early, reached, with no gap at the slot.
2. **Given** the sensor reads 19.0 °C at 06:00 and 20.0 °C at 06:50 for a 07:00 slot, **When** the
   slot passes, **Then** the preheat is recorded 10 minutes early (the reading's time, not an
   interpolation).

### Edge Cases

- A room already at its target at the first reading arrives at that reading.
- A room never reaching the level within the hour after its slot is late by the hour, or by the
  projection from its gap and slope when larger, as before.
- A thermostat without a measured temperature records no reading.

## Requirements *(mandatory)*

- **FR-001**: `IClimateDataReader` MUST provide `get_measured_temperature()`, the climate's
  `current_temperature` now, `None` when unavailable or not a number.
- **FR-002**: `TrackPreheatArrivalUseCase.follow()` MUST read the room temperature from its
  climate reader, not take it as an argument.
- **FR-003**: `ArrivalMeasurementService.arrival_time()` MUST return the time of the first reading
  at or above the arrival level, without interpolation.
- **FR-004**: The anticipation MUST keep reading `ema_temp` (#258 unchanged).
- **FR-005**: The CHANGELOG and the user documentation MUST describe the measurement.

## Success Criteria *(mandatory)*

- **SC-001**: Replayed on 06/12, the living room's preheat is recorded at −5.5 minutes.
- **SC-002**: The full test suite, ruff and mypy pass.
