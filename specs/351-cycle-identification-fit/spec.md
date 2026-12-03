---
stage: implementation
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: approved
---

# Feature Specification: Identify Heating Cycles From the Temperature Response

**Feature Branch**: `feature/issue-351-cycle-detection-modes`
**Created**: 2026-12-02
**Status**: Implemented (detection modes compared in the card; learning unchanged)
**Input**: GitHub issue #351 — "Detect heating cycles from the temperature response: anchor on the
heating demand, follow the rise to the target, fit dead time and slope"

## Context

`HeatingCycleService` draws cycle boundaries from control signals (`hvac_action`, `hvac_mode`,
`target − indoor > temp_delta_threshold`), then measures the response with threshold rules read
one reading at a time: the dead time ends at the first reading `≥ start + 0.2 °C`
(`DEAD_TIME_TEMP_RISE_C`), the heating phase ends at the first plateau (no `+0.1 °C` within
60 min, #267), plus grace, split and duration guards.

One outlier reading decides the result. Living room, 2026-11-28: target 18 → 20 °C at 05:28,
the room climbs from 19.0 to 20.1 °C by 09:08. A single 19.2 °C reading at 05:31:41, back to
19.0 forty seconds later, ends the dead time after 2.8 min; the plateau rule then measures every
later reading against 19.2 and declares a plateau at once. Heating phase of zero length, slope 0,
`no_heating_slope`. 7 of 53 stored cycles of that device end that way. A sensor stepping by
0.2 °C in a room warming at 0.2 °C/h reads as a plateau too.

The issue proposes three stages — **anchor** on the start of the heating demand, **segment**
by following the temperature to the target, **identify** the dead time and the slope by fitting
the whole rise — and a three-step path: a new domain service behind an interface, run in
**shadow mode** next to the current one, then a switch once it is at least as good on every
observed case.

This specification covers the first two steps. The validation is not done through logs but in
the card (2026-12-03 clarification): the new identifier is a second **detection mode** next to
the current one, both run live from the recorder on the period the card shows and compared side
by side. Letting a device learn from another mode is a later change (PR 2).

## Clarifications

### Session 2026-12-02

- Q: Scope of this change? → A: The new identifier and the shadow mode. Learning, storage, the
  card and the WebSocket API keep using the current cycles. The identifier's results are only
  logged, next to the current cycles they overlap.
- Q: Which control events anchor a rise? → A: Three, read from the climate history only:
  1. **Setpoint step up**: the target rises while the thermostat is in a heating mode and the room
     is more than `temp_delta_threshold` below the new target. An IHP preheat start drives the
     climate's target (#281), so it is a setpoint step up in the history: no separate source.
  2. **Heating mode back on**: `hvac_mode` returns to a heating mode after a recorded off (window
     closed, safety cutoff over) with the room more than `temp_delta_threshold` below its target.
  3. **Heating resumed after an idle period**: `hvac_action` becomes heating after at least
     `RISE_ANCHOR_MIN_IDLE_MINUTES` (30) without heating, with the room more than
     `REGULATION_MAX_START_GAP_C` (0.5 °C) below its target. The idle minimum absorbs TPI
     flapping; the larger gap keeps regulation pulses (#345) out.
- Q: Minimum idle duration? → A: 30 minutes: three times the usual 10-minute TPI cycle. A
  heating record at the start of the history, with no earlier idle record, is not an anchor: its
  start is unknown.
- Q: Successive setpoint steps (18 → 19 → 20)? → A: A step up while a rise is followed raises
  the target of that rise; it does not start a new one. The room is already responding to the
  first demand, and the dead time is measured from it.
- Q: When does a rise end? → A: At the first of:
  - **target reached**: a reading at or above `target − temp_delta_threshold`, with no reading
    below that within the next `RISE_TARGET_HOLD_MINUTES` (5). A single high outlier does not
    end the rise;
  - **setpoint lowered** or **mode off**: the rise is *aborted*; it is still fitted, as far as it
    went;
  - **horizon**: `RISE_HORIZON_MINUTES` (360, the longest anticipation) after the anchor, for a
    room that never reaches its target;
  - **data end**: the end of the extraction window.
- Q: Which model is fitted? → A: On the readings from the anchor to the end, resampled every
  minute with the last value held, a continuous piecewise-linear model: a first piece (flat, or
  sloped down for a room that keeps cooling during the dead time), a rising ramp from the hinge,
  and an optional flat plateau. Hinges are searched on a 5-minute grid, then refined to the
  minute. The variant with the lowest BIC wins, so a plateau or a sloped first piece is used only
  when the data needs it. Dead time = hinge − anchor; heating slope = ramp slope.
- Q: When is a rise learnable? → A: Its verdict, in this order:
  1. **disturbed**: VTherm recorded a load shedding or safety preset during the rise;
  2. **not identifiable**: fewer than `RISE_MIN_READINGS` (3) readings after the anchor, no
     reading at or before the anchor, no fit with a positive ramp, RMSE above
     `RISE_MAX_RMSE_C` (0.15 °C), R² below `RISE_MIN_R_SQUARED` (0.5), or a fitted rise below
     `RISE_MIN_AMPLITUDE_C` (0.2 °C);
  3. **implausible slope**: the slope is more than `RISE_IMPLAUSIBLE_SLOPE_RATIO` (3) times the
     reference slope (sun or cooking during the demand, until #310);
  4. **learnable** otherwise.
- Q: Reference slope for the plausibility check? → A: The interface takes it as an optional
  input. In the rise fit mode it is the median slope of the learnable rises of the same extraction
  period, when there are at least `RISE_PLAUSIBILITY_MIN_REFERENCES` (3); otherwise the check is
  skipped. The switch will pass the device's learned slope instead.
- Q: Is a short load shedding still bridged? → A: Yes (session 2026-12-03: load shedding is
  frequent and lasts up to about 15 minutes). While VTherm records its `power` preset, its target
  drop and mode change do not end the rise, and the end of a shedding is never an anchor. A
  shedding that ends within `RISE_MAX_BRIDGED_SHEDDING_MINUTES` (15) is recorded on the segment
  and left out of the heating time: the grid points it covers are skipped before the fit, so dead
  time and slope are in heating minutes (`RiseSegment.wall_time` maps them back to the clock). A
  longer one ends the rise where it started (`load_shedding`, aborted and disturbed). Safety mode
  always disturbs the rise.
- Q: What does the shadow mode log? → A: Per extraction period, one INFO line comparing counts
  (rises and learnable rises vs. cycles and learnable cycles). At DEBUG, each rise (anchor, end,
  dead time, slope, plateau, RMSE, R², readings, verdict) with the current cycles it overlaps
  (dead time, slope, verdict), and each current cycle no rise overlaps.
- Q: Can the shadow mode break the extraction? → A: No. The current cycles are computed first
  and returned unchanged; any error of the identifier is logged as a warning and swallowed.
- Q: Option to turn it off? → A: No. It reads data already fetched, costs a few milliseconds per
  rise (prefix sums make each hinge pair O(1)) and changes no state.

### Session 2026-12-03 (supersedes the shadow-mode answers above)

- Q: How is the new identifier validated? → A: Not through logs. The Lovelace card switches its
  cycle list between the learned cycles and the cycles each detection mode finds live on the
  period it shows, read from the recorder, with a side-by-side summary. The shadow service and
  its logs are removed.
- Q: How are modes plugged in? → A: `CycleDetectionMode` (`thresholds`, `rise_fit`) maps each
  mode to an `IHeatingCycleService`. `rise_fit` converts each rise into a `HeatingCycle` that
  carries its `RiseFit` and `identification_verdict`; `learning_verdict` maps the latter.
  `LEARNING_DETECTION_MODE` stays `thresholds`: learning, storage and the stored cycles are
  unchanged.
- Q: Cost and limits of a live comparison? → A: One recorder read per request, under the
  extraction semaphore, every mode run on it; periods up to 14 days (`MAX_COMPARED_DAYS`), the
  card asks for at most 7. Nothing is stored.
- Q: Exclusions? → A: Applied to the learning mode only, so its cycles read as in the stored
  list; cycles found live cannot be excluded.
- Q: Load shedding? → A: Frequent and short (≤ ~15 min): bridged, left out of the heating time;
  longer ones end the rise as disturbed (see above).

## User Scenarios & Testing *(mandatory)*

### User Story 1 — A preheat with one noisy reading is identified (Priority: P1)

The maintainer sees, in the card, the dead time and slope of a preheat the current
detection rejects because of one outlier reading.

**Independent Test**: Run the identifier on a 2026-11-28-shaped history.

**Acceptance Scenarios**:

1. **Given** a target stepping from 18 to 20 °C at 05:28 on a room at 19.0 °C, a single 19.2 °C
   reading at 05:31:41 back to 19.0 forty seconds later, a flat room until 06:29 and a rise of
   0.33 °C/h after, **When** the rises are identified, **Then** there is one rise anchored at
   05:28 on a setpoint step, with a dead time of 61 ± 5 minutes, a slope of 0.33 ± 0.03 °C/h,
   and it is learnable.

### User Story 2 — A rise with no heating demand is not a cycle (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a thermostat in heating mode, idle, at its target, and a room warmed by the sun by
   1.5 °C, **When** the rises are identified, **Then** there is none.

### User Story 3 — Heating restarts after a window is closed (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a room at its target, a window opened (mode off) for 40 minutes during which the
   room drops 1.5 °C, then closed (mode back to heat), **When** the rises are identified,
   **Then** there is one rise, anchored on the restart, ending when the room reaches its target.

### User Story 4 — The card compares the detection modes on the day it shows (Priority: P1)

**Acceptance Scenarios**:

1. **Given** the 2026-11-28-shaped day, **When** the card compares the detection modes listing the
   rise fit, **Then** the rise fit lists one used cycle of 0.33 ± 0.03 °C/h, the thresholds one
   cycle not used (`no_heating_slope`), and the learning mode is still `thresholds`.
2. **Given** a mode whose data is missing, **When** the modes are compared, **Then** that mode
   detects nothing and the others are still listed.

### Edge Cases

- Underfloor room cooling 0.2 °C/h for 90 minutes before rising: sloped first piece, dead time
  ≈ 90 min, slope recovered.
- Room settling 0.3 °C below its target (#267): plateau piece, slope measured on the ramp only.
- 0.2 °C-step sensor in a room warming at 0.2 °C/h: slope recovered within 0.05 °C/h.
- Flat or noise-only rise: not identifiable.
- Slope four times the reference: implausible slope.
- Load shedding of 12 minutes during the rise, target dropped meanwhile: one rise, the shedding
  left out of the heating time, slope recovered.
- Load shedding of 40 minutes: the rise ends where it started, disturbed.
- Two setpoint steps 30 minutes apart: one rise, with the second target.
- TPI flapping (`hvac_action` off for 8 minutes) at its target: no anchor.
- Setpoint lowered during the rise: rise ended there, aborted, still fitted.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The domain MUST define `ICycleIdentifier` with
  `identify_rises(device_id, history_data_set, start_time, end_time, reference_slope=None)`
  returning `HeatingRise` value objects.
- **FR-002**: `RiseIdentificationService` MUST implement it: anchors and ends as clarified,
  then the fit and the verdict.
- **FR-003**: The fit MUST be a pure function over resampled values, free of any I/O and of any
  third-party library, and MUST report dead time, slope, pre-slope, plateau, RMSE, R² and the
  number of grid points.
- **FR-004**: `HeatingRise` MUST carry the anchor (time, kind), the end (time, reason), the
  start, target and end temperatures, the number of readings, the fit (or none), the disturbance
  flag and the verdict; it MUST tell whether it was aborted and whether it is learnable.
- **FR-005**: `RiseCycleExtractionService` MUST implement `IHeatingCycleService`: identify the
  rises, flag implausible slopes against the period's median, convert each into a `HeatingCycle`
  carrying its fit and verdict.
- **FR-006**: The integration MUST wire both modes, learn from `LEARNING_DETECTION_MODE`, and
  expose `CompareCycleDetectionUseCase` through the `cycles/detect` WebSocket command; `instances`
  MUST list the modes of each device.
- **FR-009**: The card MUST switch its cycle list between the learned cycles and each mode run
  live on the period shown, show a summary per mode (detected, learnable, median slope and dead
  time) and the fit quality of a cycle; cycles found live MUST NOT be excludable.
- **FR-007**: The heating-state helpers (heating mode, heating action, disturbance presets) MUST be
  shared by both services, not duplicated.
- **FR-008**: All new code MUST live in the domain layer (no `homeassistant.*` import) except the
  wiring; value objects frozen; full type hints and Google-style docstrings.

### Workflow Requirements *(mandatory)*

- **WR-001**: Producer: `speckit.specify`; critical reviewer: `speckit.clarify`.
- **WR-002**: Plan reviewed by `speckit.checklist`, tasks by `speckit.analyze`, implementation by
  `speckit.review`.
- **WR-003**: No reviewer challenge is left open (see Clarifications).

### Documentation Requirements *(mandatory)*

- **DR-001**: `CHANGELOG.md` MUST list the comparison of detection modes under Unreleased, and
  say that learning is unchanged.
- **DR-002**: `docs/architecture/` MUST describe the detection modes and their comparison.
- **DR-003**: `docs/users/CARD.md` MUST describe the switch, the comparison, the new reasons and
  the `cycles/detect` command. All documentation and code in English; `README.md` is not changed.

### Key Entities

- **HeatingRise**: a demand-anchored rise and its identification.
- **RiseFit**: the fitted model and its quality.
- **AnchorKind** (`setpoint_step_up`, `heating_mode_on`, `heating_resumed`), **RiseEnd**
  (`target_reached`, `setpoint_lowered`, `mode_off`, `load_shedding`, `horizon`, `data_end`), **RiseVerdict**
  (`learnable`, `disturbed`, `not_identifiable`, `implausible_slope`).

## Success Criteria *(mandatory)*

- **SC-001**: The 2026-11-28-shaped history yields a learnable rise with a dead time of
  61 ± 5 minutes and a slope of 0.33 ± 0.03 °C/h, where the current service rejects the cycle.
- **SC-002**: Every existing test passes unchanged; the cycles returned by the integration are
  unchanged.
- **SC-003**: Identifying one 6-hour rise takes well under 100 ms on a desktop machine.

## Assumptions

- The recorder keeps the climate's `hvac_mode`, `hvac_action`, `preset_mode` and target with each
  state change, as the current service already relies on.
- Sensors round to their step; the fit is unbiased on rounded data.

## Out of Scope

- Learning from another mode, per device, and comparing the modes by prediction confidence
  (PR 2).
- Removing the current rules (`DEAD_TIME_TEMP_RISE_C`, `PLATEAU_*`, grace, split, duration
  guards, regulation verdict): they go with the switch.
- A first-order (exponential) model near the target; the comparison in the card will tell
  whether the linear ramp is enough.
- Removing the heat of other sources (#310), central boiler state (#281), dead time after a pause
  (#338).

## Plan

- `domain/constants.py`: the `RISE_*` constants above.
- `domain/value_objects/heating_rise.py`: `AnchorKind`, `RiseEnd`, `RiseVerdict`, `RiseFit`,
  `RiseSegment`, `HeatingRise`.
- `domain/services/heating_state.py`: `is_mode_on`, `is_heating_active`, `preset_of`,
  `has_disturbance_preset`, `is_load_shedding`, shared with `HeatingCycleService`.
- `domain/services/rise_segmenter.py`: merges the heating-state, target and indoor histories in
  time order and returns the `RiseSegment`s (anchor and end).
- `domain/services/rise_fit.py`: `resample_hold` and `fit_rise` (prefix sums, coarse-then-fine
  hinge search, BIC selection).
- `domain/services/rise_learnability.py`: `fit_verdict`, `reference_slope`,
  `flag_implausible_slopes`.
- `domain/interfaces/cycle_identifier_interface.py`: `ICycleIdentifier`.
- `domain/services/rise_identification_service.py`: `RiseIdentificationService`.
- `domain/value_objects/cycle_detection_mode.py`: `CycleDetectionMode`, `LEARNING_DETECTION_MODE`.
- `domain/services/rise_cycle_extraction_service.py`: `rise_to_cycle`, `RiseCycleExtractionService`.
- `domain/services/history_reading.py`: `read_period_history`, shared with the extraction queue.
- `application/use_cases/compare_cycle_detection_use_case.py`: `CompareCycleDetectionUseCase`.
- `infrastructure/websocket_api.py`: `cycles/detect`, detection modes in `instances`, fit values.
- `heating_application.py`: wiring.
- `frontend/`: `detectCycles`, the source switch, the comparison, the fit values, EN/FR strings.

## Tasks

1. design: this specification.
2. test: BDD feature `cycle_identification_from_rise.feature` (stories 1–4) and unit tests for
   the fit, the segmenter, the verdicts, the identification service, the conversion to cycles,
   the comparison use case, the WebSocket command and the card modules.
3. feat: constants, value objects, shared heating-state helpers, segmenter, fit, verdicts,
   identification service, detection modes, comparison, WebSocket command, card.
4. docs: CHANGELOG, the architecture description and the card guide.
