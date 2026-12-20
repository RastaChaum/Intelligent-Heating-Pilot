---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: done
---

# Feature Specification: Prediction confidence from the arrival error of driven preheats

**Feature Branch**: `ccr-bb8c2caa-4pcxh6`
**Created**: 2026-12-01
**Status**: Implemented
**Input**: Issue #301 "Prediction confidence based on the arrival error of past driven preheats"

## Principle

The confidence says how often IHP got the room to its target on time, measured on the
preheats IHP drove itself. It no longer says anything about the slope value. A confidence
that has nothing to measure yet is unknown, not high.

## Clarifications

### Session 2026-12-01

- Q: Which preheats are measured? → A: Those IHP drove: the climate took the slot's action
  (direct drive, or a HACS Scheduler action whose effect was confirmed), including one resumed
  after a restart or handed over to a moved wake-up deadline. A compute-only scheduler is not
  measured: the scheduler applies the action at the slot, so the room is late by construction
  and IHP had no say in it.
- Q: How is the arrival time measured? → A: From the room temperature IHP already reads at each
  recalculation (each change of the room temperature triggers one), not from the recorder.
  The arrival is when the room came within one sensor step (0.1 °C) of the target,
  interpolated linearly between the last reading below that level and the first one at or
  above it. Interpolation keeps an hourly sensor from adding up to an hour of error.
- Q: What if the target is not reached at the slot? → A: IHP keeps watching for up to 60 min
  after the slot, so a late arrival is measured, not guessed from a slope that may be the very
  cause of the delay. A room still short of its target then is at least 60 min late; when the
  gap at the slot divided by the slope in effect says more, that figure is used. The error is
  capped at the longest possible anticipation (6 h), so one odd morning cannot swamp the mean.
- Q: Which preheats are left out? → A: A preheat cancelled before its slot (slot moved or
  removed, scheduler disabled, IHP switched off) records nothing. A postponed preheat goes on
  being measured: its slot is unchanged. A preheat during which a user changed the thermostat
  before the room arrived, or the thermostat reported load shedding, safety mode or an open
  window, is recorded but flagged and left out of the confidence.
- Q: How is the percentage computed? → A: Each measured preheat scores on a bell curve of its
  error, `0.5 ** (error / half_width) ** 2`: 100 % on the slot, 50 % at the half-width. The
  mean score is weighted by age with a half-life of 7 days, then scaled down while fewer than
  5 preheats are measured (1 preheat: at most 20 %). A step at ±15 min scored 14 min like a
  perfect arrival and 16 min like three hours (maintainer, 2026-12-01).
- Q: Which half-width, and is it symmetric? → A: 30 min, slightly asymmetric: the punished
  side is narrower by 1.25 (24 min), the other wider (37.5 min). Comfort first punishes
  lateness; an `ECONOMY` priority, ready in the domain for a future economy mode, punishes
  earliness instead (maintainer, 2026-12-01).
- Q: Which tolerance? → A: ±15 min, widened per preheat to the time one sensor step (0.1 °C)
  takes at the slope in effect: a room heating at 0.3 °C/h cannot be judged closer than 20 min.
  The bell's half-width grows in proportion; `within_tolerance_count` is kept for information.
- Q: Which window? → A: Every measured preheat kept, for the data retention period of the
  device (30 days by default). Older ones are pruned when a new one is recorded.
- Q: What does the sensor show with nothing measured? → A: `unknown`, with
  `preheats_count: 0`. The slope-based score is removed, not kept as a fallback: it was the
  problem, and a number that means nothing is worse than none.
- Q: Mean, median or both? → A: Both, plus the mean absolute error: the median is the
  typical error (robust to one odd morning), the mean shows a systematic bias (always late
  or always early), the mean absolute error the spread. They are computed on every measured
  preheat that counts, without weights.
- Q: `cycles_count` or another name? → A: `preheats_count`: heating cycles are another notion
  shown next to it on the card, and a preheat is not a cycle.
- Q: Per-slot confidence? → A: Out of scope; each recorded preheat keeps its slot time, so it
  can be added later without new data.
- Q: Does a learning reset clear the measured preheats? → A: Yes. They measured predictions
  made with what was learned before; the confidence starts over with the new learning.

## User Scenarios & Testing *(mandatory)*

Constitution-driven test requirements:

- Every user story MUST include at least one BDD scenario written in Gherkin.
- Every user story MUST define technical validation for the failure, boundary, or
  algorithmic risks that are actually relevant to that story.

### User Story 1 - A confidence that measures arrivals (Priority: P1)

A user looks at Prediction Confidence and reads how often the room reached its target on time
over the last weeks, with the typical error in minutes.

**Why this priority**: it is the issue itself; nothing else is useful without it.

**Independent Test**: record five driven preheats, four within 15 min of their slot and one
40 min late; check the confidence is about 80 % and the median error is shown.

**Acceptance Scenarios**:

1. **Given** no measured preheat, **When** the sensor updates, **Then** its state is unknown
   and `preheats_count` is 0, whatever the slope.
2. **Given** five recent measured preheats all within the tolerance, **When** the sensor
   updates, **Then** it shows 100 %.
3. **Given** one measured preheat within the tolerance, **When** the sensor updates, **Then**
   it shows 20 %.
4. **Given** measured preheats, **When** the sensor updates, **Then** its attributes give
   `preheats_count`, `within_tolerance_count`, `median_error_minutes`, `mean_error_minutes`,
   `mean_absolute_error_minutes`, `last_error_minutes` and `tolerance_minutes`.
5. **Given** an old miss and recent hits, **When** the sensor updates, **Then** the
   recent hits weigh more than the old miss.

```gherkin
Feature: Prediction confidence from arrivals
  Scenario: Four arrivals on time out of five
    Given five measured preheats of the last days
    And four of them reached the target within 15 minutes of their slot
    When the prediction confidence is calculated
    Then the confidence is about 80 percent
    And the median arrival error is shown in minutes
```

**Technical validation**: empty history; weights by age; fewer than the minimum count;
tolerance widened for slow rooms; flagged preheats ignored; median of an even count.

---

### User Story 2 - Each driven preheat records its arrival (Priority: P1)

For every preheat IHP drives, it records when the room arrived compared with the slot, and
keeps that across a restart.

**Why this priority**: the confidence is only as good as this measurement.

**Independent Test**: drive a preheat, feed room temperatures that cross the target 10 min
before the slot; check a preheat arriving 10 min early is recorded at the slot.

**Acceptance Scenarios**:

1. **Given** a driven preheat, **When** the room reaches its target before the slot, **Then**
   at the slot a negative error (early) is recorded.
2. **Given** a driven preheat, **When** the room reaches its target 25 min after the slot,
   **Then** a 25 min late arrival is recorded once it does.
3. **Given** a driven preheat, **When** the room is still short 60 min after the slot,
   **Then** a late arrival of at least 60 min is recorded, flagged as not reached.
4. **Given** readings an hour apart around the crossing, **When** the arrival is measured,
   **Then** it is interpolated between them.
5. **Given** a preheat in progress, **When** Home Assistant restarts, **Then** the readings
   taken before the restart are kept and the measurement goes on.
6. **Given** a compute-only scheduler, **When** its slot passes, **Then** nothing is recorded.

```gherkin
Feature: Arrival of a driven preheat
  Scenario: The room arrives before the slot
    Given IHP drives a preheat for a slot at 07:00 with a target of 20 degrees
    When the room temperature reaches 20 degrees at 06:50
    And the slot time passes
    Then a preheat arriving 10 minutes early is recorded
```

**Technical validation**: interpolation; first reading already at target; no reading; readings
only after the slot; error cap; storage round trip and unreadable storage.

---

### User Story 3 - Disturbed or cancelled preheats do not count (Priority: P2)

A user who changes the thermostat during a preheat, or opens a window, does not see the
confidence drop because of it.

**Why this priority**: without it, the confidence punishes IHP for what it cannot control.

**Independent Test**: drive a preheat, change the preset by hand before arrival; check the
preheat is recorded as left out and the confidence is unchanged.

**Acceptance Scenarios**:

1. **Given** a driven preheat, **When** a user changes the thermostat before the room arrived,
   **Then** the preheat is recorded with the reason `user_change` and does not count.
2. **Given** a driven preheat, **When** the thermostat reports load shedding, safety mode or
   an open window during it, **Then** it is recorded with the reason `disturbance` and does
   not count.
3. **Given** a driven preheat, **When** its slot is removed or moved, its scheduler disabled,
   or IHP switched off before the slot, **Then** nothing is recorded.
4. **Given** a driven preheat, **When** it is postponed, **Then** the measurement goes on
   for the same slot.

```gherkin
Feature: Preheats left out of the confidence
  Scenario: A user change during the preheat
    Given IHP drives a preheat
    When a user changes the thermostat preset before the room arrived
    And the slot time passes
    Then the preheat is recorded as left out because of a user change
    And the prediction confidence does not change
```

**Technical validation**: a user change after the arrival does not flag; the visible state
of a VTherm in `off` while `heat` is requested counts as a window; cancellation detected by
comparison with the next slot.

---

### User Story 4 - The card shows the last arrival (Priority: P3)

On the IHP card, the confidence tile shows the median error and the number of measured
preheats, and a last-preheat tile shows how early or late the last one arrived (the tile kept
hidden by #329 until this feature).

**Independent Test**: with measured preheats, the card shows both tiles in English and French.

```gherkin
Feature: Arrival on the card
  Scenario: The last preheat arrived late
    Given the last measured preheat arrived 12 minutes late
    When the card is shown
    Then the last preheat tile says 12 minutes late
```

**Technical validation**: WebSocket `preheats` returns the measured preheats; card unit tests
for formatting early, late, not reached and left out.

### Edge Cases

- A new preheat starts while the previous one is still watched after its slot: the previous
  one is measured with what is known at that moment.
- The room was already within one step of its target when the preheat started: it arrived at
  the start.
- No room temperature at all during the preheat: nothing is recorded.
- A slope of zero or unknown in effect: the projection is skipped; a room not reached is
  recorded at the observed lower bound.
- A wake-up deadline that moves keeps its identity: the measurement follows the new time.
- The storage cannot be read: it starts empty, with a warning.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: System MUST measure the arrival error of every driven preheat, and only those,
  in minutes (positive = late).
- **FR-002**: System MUST take the arrival as the first time the room came within one sensor
  step of its target, interpolated linearly between readings.
- **FR-003**: System MUST keep observing a preheat not arrived at its slot for up to 60 min,
  then record at least that delay, or the projection from the gap at the slot and the slope in
  effect when larger, capped at the longest anticipation.
- **FR-004**: System MUST record nothing for a preheat cancelled before its slot, and keep
  measuring a postponed one.
- **FR-005**: System MUST record, and leave out of the confidence, a preheat with a user
  change before arrival or a reported disturbance.
- **FR-006**: System MUST persist the observation in progress and the measured preheats across
  restart and reload, pruned to the device's data retention period.
- **FR-007**: System MUST compute the confidence as the age-weighted mean of each counted
  preheat's score on an asymmetric bell of its error, scaled by the count below the minimum,
  and report unknown without any. The punished side MUST follow a priority (comfort: lateness;
  economy: earliness), comfort by default.
- **FR-008**: System MUST expose the counts and the median, mean and mean absolute errors as
  attributes of the Prediction Confidence sensor, and return the confidence from the
  `calculate_anticipated_start_time` service as before.
- **FR-009**: System MUST remove the slope-based confidence and its constants.
- **FR-010**: System MUST keep the domain free of Home Assistant imports: measurement and
  confidence are pure domain services, persistence and the disturbance reading are ports.
- **FR-011**: System MUST NOT add new Home Assistant events: the confidence travels with the
  existing anticipation event.
- **FR-012**: System MUST log each recorded preheat at INFO with its error, and the reason a
  preheat is not recorded at DEBUG.
- **FR-013**: System MUST clear the measured preheats on a learning reset.
- **FR-014**: System MUST return the measured preheats through the WebSocket `preheats`
  command, and the card MUST show them.

### Workflow Requirements *(mandatory)*

- **WR-001**: The specification names `speckit.specify` as producer and `speckit.clarify` as
  the different critical reviewer.
- **WR-002**: `speckit.checklist` reviews the plan, `speckit.analyze` the tasks and
  `speckit.review` the implementation.
- **WR-003**: Any unresolved reviewer challenge MUST be tracked explicitly before
  implementation begins.

### Documentation Requirements *(mandatory)*

- **DR-001**: `docs/users/HOW_IT_WORKS.md` MUST replace "Confidence Levels" with how arrivals
  are measured and the confidence computed.
- **DR-002**: The troubleshooting guide MUST explain an unknown or low confidence and how to
  read the errors.
- **DR-003**: The card guide, the configuration guide (sensor list and service response) and
  the changelog MUST be updated; the card's English and French strings kept in sync.
- **DR-004**: All new or updated documentation and code artifacts MUST be in English.

### Key Entities

- **Temperature reading**: a room temperature and when IHP saw it.
- **Arrival observation**: the preheat being measured: its slot, target, slope in effect,
  start, readings and any reason to leave it out.
- **Preheat outcome**: a measured preheat: slot, target, arrival error, whether the target was
  reached, gap at the slot, tolerance, reason to leave it out.
- **Prediction confidence**: the percentage and the statistics derived from the outcomes.

## Success Criteria *(mandatory)*

- **SC-001**: The default slope with nothing measured never shows a percentage.
- **SC-002**: For the RC1 case of the issue (a room up to 57 min late), the confidence falls
  below 50 % once most of its measured preheats are late beyond the tolerance.
- **SC-003**: 100 % of driven preheats that reach their slot without a cancellation produce
  one outcome; 0 % of cancelled ones do.
- **SC-004**: Existing anticipation, actuation and learning tests pass unchanged, apart from
  those asserting the removed slope-based score.

## Out of Scope

- Correcting the anticipation from the measured bias (the error is its input later).
- The economy mode itself (maintainer, 2026-12-01): it will set the priority of the confidence
  AND shift the anticipation, so that preheats rarely arrive early rather than rarely late. It
  is a feature of its own: a setting, and an anticipation correction from the measured errors.
- Per-slot confidence.
- Measuring compute-only preheats.

## Assumptions

- Every change of the room temperature triggers a recalculation, so IHP sees each reading
  within seconds; a reading is timed when IHP sees it.
- VTherm shows load shedding and safety as presets, and an open window as a visible `off`
  while its requested state stays `heat`; other climates report no disturbance.
