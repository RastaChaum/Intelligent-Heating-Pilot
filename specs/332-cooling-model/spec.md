---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: pending
---

# Feature Specification: Learn How Fast Each Room Cools Down

**Feature Branch**: `feature/issue-332-cooling-model`
**Created**: 2026-12-26
**Status**: Draft
**Input**: GitHub issue #332 — "Learn how fast each room cools down: heat-loss model from cooling
periods"

## Context

IHP learns how a room warms up (heating slope, dead time) but not how it cools. Stopping the
heating before the end of a comfort slot (#333) needs the answer to one question: *if the heater
stops now, how warm is the room in 30 minutes to a few hours?*

The issue proposes Newton's law with a single coefficient `k` per room, fitted between the two ends
of each cooling segment. Three points of that proposal do not hold and are changed here.

### 1. One coefficient cannot serve both a short and a long horizon

When the heater stops, the air cools quickly towards the walls, then the walls cool slowly. The
apparent `k` therefore depends on how long the segment lasts. A `k` learned on whole nights
underestimates the drop of the first two hours, which are the ones #333 uses.

A simulation of rooms with an air node and a wall node (12 learned nights of 1.5 to 8.5 hours, 68
held-out ones, 0.1 °C sensor) gives this median prediction error, in °C:

| Simulated room | 1 h: single `k` / curve | 2 h: single `k` / curve | 6 h: single `k` / curve |
|---|---|---|---|
| Light, convector | 0.65 / 0.12 | 0.55 / 0.16 | 1.08 / 0.30 |
| Medium, radiator | 0.20 / 0.07 | 0.32 / 0.13 | 0.71 / 0.28 |
| Heavy, underfloor | 0.03 / 0.02 | 0.06 / 0.07 | 0.16 / 0.24 |
| Medium, warm neighbouring rooms | 0.24 / 0.09 | 0.33 / 0.15 | 0.99 / 0.36 |

"Curve" is the model specified below. The room parameters are assumptions, not measurements: the
table shows that the single `k` can miss the 0.3 °C criterion of the issue, not by how much it does
in a real room. SC-001 settles that on recorded history.

### 2. The after-heat must be learned, not skipped

The issue suggests skipping the start of a segment while the emitter is still warm. #333 predicts
from the moment the heater stops, so the after-heat is part of what it must predict.

### 3. A minimum drop biases the model

Keeping only segments that dropped by at least 0.3 °C keeps the fast-cooling nights and discards
the slow ones, mostly in the heavy rooms where #333 saves the most. A segment is selected on its
duration and conditions, never on its result.

### What the recorder does and does not hold

- The heating action, HVAC mode, preset, setpoint and room temperature are recorded, and already
  read by the cycle extraction, with the outdoor temperature when a source is configured.
- **The window state is not recorded**: Versatile Thermostat keeps its window manager state out of
  the Recorder. The issue's "VTherm window state when available" is not available in history.
- The history of past nights is available as far back as the Recorder keeps it. Days already
  explored for heating cycles are never read again, so without a migration an upgraded
  installation would only learn from the nights after the upgrade.

## Clarifications

### Session 2026-12-26 (proposed by the producer, to be confirmed by the maintainer)

- Q: What is the model? → A: A **cooling curve**: for fixed ages after the heater stopped (30 min,
  1 h, 1 h 30, 2 h, 3 h, 4 h, 6 h, 8 h), the share of the indoor-outdoor gap that remains,
  `(T(age) − T_out) / (T_start − T_out)`. The room's value at an age is the median over its
  segments that reached it. The curve starts at 1 and is made non-increasing; between two ages it
  is interpolated linearly. Newton's law is the special case where the curve is an exponential.
- Q: When does a segment start and end? → A: It starts when the thermostat stops heating and ends
  at the first of: heating resumes, HVAC mode off, sunrise, the room is warmed by something else,
  or the data ends. Any heating ends it, however short: a TPI pulse is heat.
- Q: Daylight? → A: Only the dark part of a segment is used: a stop before sunset starts no
  segment, and sunrise ends one. Cloud weighting is out of scope. When the sun position is unknown,
  daylight is not checked.
- Q: Open windows? → A: Not visible as such. By default VTherm turns the thermostat off, so **a
  period with the HVAC mode off is not learned**. A thermostat that lowers its setpoint instead
  gives an ordinary segment that cools too fast; the median absorbs it while it is a minority.
- Q: A room whose heating is switched off every night? → A: It learns nothing with this rule, since
  the history cannot tell it from an open window. The sensor says so (`no_segment`).
- Q: Another heat source? → A: Once the room has dropped below its start temperature, regaining
  0.3 °C above its lowest reading ends the segment at that lowest reading. Before that, a rise is the after-heat of
  the emitter and is kept.
- Q: No outdoor source? → A: The curve holds the median drop in °C instead of a share of the gap,
  with the same ages and rules. The sensor reports it (`outdoor_source: false`).
- Q: Prediction beyond the longest learned age? → A: None. The caller gets no answer rather than an
  extrapolation.
- Q: What does the sensor show? → A: The time constant equivalent to the curve at 2 hours,
  `−2 h / ln(share at 2 h)`: one stable, comparable number per room.
- Q: `holding_duty`? → A: Moved to #334, its only user. Holding a temperature depends on the
  steady loss through the walls, which a night of cooling does not isolate.
- Q: Days already explored? → A: The storage migration forgets the explored days once, as #367
  did, so the history the Recorder still holds is read again. Stored cycles are kept until their own
  history is read again (#352).
- Q: Automatic learning off? → A: Segments are still collected and the sensor still shows the
  model, as nothing acts on it in this feature. #333 decides whether to use it then.
- Q: New option? → A: No. Ages and thresholds are domain constants.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — A room learns how it cools from its past nights (Priority: P1)

A user updates IHP. Within a day, each room shows how fast it cools, learned from the nights still
in the Recorder.

**Why this priority**: Everything else in 0.11.0 depends on this model.

**Independent Test**: Extract a recorded week and compare the curve with the readings.

```gherkin
Scenario: A room learns its cooling curve from its nights
  Given a room with an outdoor temperature source
  And 3 nights in the history where heating stopped after sunset and did not resume for 4 hours
  When the history is extracted
  Then the room has a cooling curve up to 4 hours
  And its cooling time constant is shown

Scenario: A room without enough nights says that it is learning
  Given a room with 2 nights where heating stopped for 4 hours
  When the history is extracted
  Then the cooling time constant is unknown
  And its status is "learning"
```

**Acceptance Scenarios**:

1. **Given** an outdoor temperature of 5 °C and three nights where the room goes from 20.0 °C to
   18.5 °C in 2 hours, **When** they are learned, **Then** the share at 2 hours is 0.90 and the
   time constant is 19.0 h.
2. **Given** an installation upgraded from 0.10.0 with every day already explored, **When** IHP
   starts, **Then** the days still in the Recorder are read again and feed the curve, and no stored
   heating cycle is lost.
3. **Given** a day with a cooling segment but no heating cycle, **When** it is extracted, **Then**
   the segment is stored.

### User Story 2 — IHP predicts a coast (Priority: P1)

Given the current temperatures, the domain answers how warm the room will be after a duration, and
how long it takes to fall to a floor.

**Why this priority**: This is the contract #333 is built on.

**Independent Test**: Call the domain service with a known curve; no Home Assistant needed.

```gherkin
Scenario: Predict how long a room stays above a floor
  Given a room whose remaining share of the gap is 0.95 after 1 hour and 0.90 after 2 hours
  And the room is at 20.0 °C and it is 5.0 °C outside
  When I ask how long it takes to cool to 19.0 °C
  Then the answer is 80 minutes
```

**Acceptance Scenarios**:

1. **Given** that curve and those temperatures, **When** the temperature after 90 minutes is asked,
   **Then** it is 18.9 °C (share 0.925).
2. **Given** a curve learned up to 4 hours, **When** the temperature after 5 hours is asked,
   **Then** there is no answer.
3. **Given** a floor the curve does not reach within its longest age, **When** the time to cool is
   asked, **Then** the answer says that the room stays above it for at least that age.

### User Story 3 — Misleading periods are left out (Priority: P2)

**Why this priority**: A wrong curve would make #333 stop the heating too early.

**Independent Test**: Extract one synthetic history per excluded case.

```gherkin
Scenario: A thermostat switched off is not learned
  Given heating stopped at 22:00 because the thermostat was switched off
  When the history is extracted
  Then no cooling segment is stored for that night
```

**Acceptance Scenarios**:

1. **Given** heating stopped at 22:00 and resumed at 23:15, **When** the segment is extracted,
   **Then** it feeds the ages up to 1 hour only.
2. **Given** a segment under way at sunrise, **When** it is extracted, **Then** it stops there.
3. **Given** a room at 20 °C and 18 °C outside, **When** heating stops, **Then** nothing is learned
   (gap under 3 °C).
4. **Given** a room that dropped to 18.0 °C then climbs to 18.3 °C without heating, **When** the
   segment is extracted, **Then** it ends at the 18.0 °C reading.
5. **Given** an underfloor room that gains 0.3 °C after its heating stopped, before cooling,
   **When** the segment is extracted, **Then** the rise is kept, and the learned share never
   exceeds 1.

### User Story 4 — A learning reset relearns the cooling (Priority: P3)

**Why this priority**: Consistency with the other learned values.

**Independent Test**: Reset a device with a learned curve, then extract its history.

```gherkin
Scenario: Reset the learned cooling
  Given a room with a learned cooling curve
  When the user resets its learning
  Then the cooling time constant is unknown
  And it is learned again from the Recorder history
```

**Acceptance Scenarios**:

1. **Given** a learned curve, **When** only the learning mode changes, **Then** the curve is kept:
   it does not depend on how heating cycles are detected.

### Edge Cases

- A segment spanning midnight, or cut by the edge of the period read: of two segments with the same
  start, the one that lasts longer is kept, so reading a day alone never shortens a stored night.
- A segment already under way at the first reading has an unknown start and is not learned.
- Outdoor temperature missing for part of a segment: the ages without it are not learned as a
  share; the segment stays usable for the curve in °C.
- A sensor that reports rarely: the temperature at an age is the last one reported, and an age is
  not learned when the climate entity was unavailable at that time.
- A sensor with 0.5 °C steps: accepted; the median over nights averages the rounding.
- A climate that does not publish `hvac_action`: nothing is learned, as for heating cycles (#252).
- Load shedding (`power` preset) without heating is genuine cooling and is learned. The `safety`
  preset is not: the temperature sensor stopped reporting.
- A daylight saving change during the night: ages are elapsed time, not clock time.
- An outdoor temperature above the floor asked for: the floor is never reached.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The domain MUST detect cooling segments from the history set the cycle extraction
  already reads, without a further Recorder query.
- **FR-002**: A segment MUST record its start time, its start temperature, how long it lasted, and
  for each age it reached the measured indoor temperature and the time-weighted average outdoor
  temperature since the start, when known.
- **FR-003**: A segment MUST last at least the first age (30 minutes). It MUST NOT be selected on
  the temperature drop.
- **FR-004**: An age MUST feed the share curve only if the indoor-outdoor gap is at least 3 °C at
  the start and at that age.
- **FR-005**: The value at an age MUST be the median over at least 3 segments; the curve MUST stop
  at the first age that has fewer.
- **FR-006**: The curve MUST be recomputed from the stored segments within the retention window. It
  is not stored itself.
- **FR-007**: A domain service MUST provide the temperature after a duration and the time to cool
  to a floor, and MUST tell apart "not learned", "beyond the learned range" and a value.
- **FR-008**: Segments MUST be stored per device in Home Assistant storage, pruned with the
  retention, and stored even for a period that holds no heating cycle.
- **FR-009**: A failure to detect or store segments MUST be logged and MUST NOT lose the heating
  cycles of the period. The period is left unexplored, to be retried (#352).
- **FR-010**: `reset_learning` MUST clear the segments; a learning mode change MUST keep them.
- **FR-011**: The storage migration MUST forget the explored days once and keep the stored cycles.
- **FR-012**: A diagnostic sensor per device MUST show the cooling time constant in hours, unknown
  until the 2-hour age is learned, with these attributes: `status` (`no_segment`, `learning`,
  `learned`), `segments_count`, `longest_age_hours`, `outdoor_source`, and the learned curve.
- **FR-013**: The sensor MUST refresh through a Home Assistant event when the model changes, as the
  dead time sensor does.
- **FR-014**: Without an outdoor source, the time constant MUST stay unknown, since it has no
  meaning for a drop in °C; the curve attribute still shows the drops.
- **FR-015**: Detection, aggregation and prediction MUST be stateless, fully typed domain services
  with no `homeassistant.*` import. Storage and sun position go through domain interfaces.
- **FR-016**: The start and end of each segment, and why it ended, MUST be logged at `DEBUG`; a
  first learned curve at `INFO`.
- **FR-017**: The anticipation, the learned slopes and the dead time MUST NOT use the cooling model
  in this feature.

### Workflow Requirements *(mandatory)*

- **WR-001**: Producer: `speckit.specify`. Critical reviewer: `speckit.clarify`.
- **WR-002**: Reviewers: `speckit.checklist` (plan), `speckit.analyze` (tasks), `speckit.review`
  (implementation).
- **WR-003**: The answers under Clarifications are proposals until the maintainer confirms them;
  the plan does not start before.

### Documentation Requirements *(mandatory)*

- **DR-001**: `docs/users/HOW_IT_WORKS.md` explains the cooling curve and what is left out, and the
  page listing the sensors describes the new one.
- **DR-002**: `docs/architecture/OVERVIEW.md` and `CACHE_SYSTEM.md` describe the segment storage.
- **DR-003**: One CHANGELOG entry for #332. `README.fr.md` follows any change to `README.md`.

### Key Entities

- **Cooling segment**: a period without heating, in the dark, with the temperatures measured at
  fixed ages.
- **Cooling curve**: the room's median behaviour at those ages, as a share of the indoor-outdoor
  gap, or in °C without an outdoor source.

## Success Criteria *(mandatory)*

- **SC-001**: On the maintainer's recorded history, each night being predicted from the others, the
  median error after 1 hour and after 2 hours is at most 0.3 °C in each room with an outdoor source
  and at least 5 usable nights.
- **SC-002**: On the same nights, the curve is compared with the single `k` of the issue. If `k` is
  as accurate in every room, the simpler model replaces the curve before implementation.
- **SC-003**: The replay reports, per room, how many nights are usable and why the others are not.
- **SC-004**: After an upgrade, a room with 3 usable nights in the last 7 days shows its time
  constant within 24 hours.
- **SC-005**: Learned slopes and dead times change only through the cycles read again.
- **SC-006**: The full test suite, ruff and mypy pass.

## Assumptions

- The Recorder keeps about 10 days by default, so the replay of SC-001 needs an export of the
  maintainer's history, or a longer Recorder retention set beforehand.
- The heater stops for at least 2 hours on most evenings in heating season.

## Out of Scope

- Stopping the heating early (#333), holding duty and cost (#334), outdoor-aware slopes (#208).
- Wind, humidity, solar gain, and excluding a night by hand from the card.
