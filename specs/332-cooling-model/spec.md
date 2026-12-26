---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: in_review
---

# Feature Specification: Learn How Fast Each Room Cools Down

**Feature Branch**: `feature/issue-332-cooling-model`
**Created**: 2026-12-26
**Status**: Implemented, waiting for the replay on recorded history
**Input**: GitHub issue #332 — "Learn how fast each room cools down: heat-loss model from cooling
periods"

## Context

IHP learns how a room warms up (heating slope, dead time) but not how it cools. Stopping the
heating before the end of a comfort slot (#333) needs the answer to one question: *if the heater
stops now, how warm will the room be after a given time?*, whatever that time is.

The issue proposes Newton's law with a single coefficient `k` per room, fitted between the two ends
of each cooling segment. Three points of that proposal are changed here.

### 1. The speed alone is not enough: the shape matters too

When the heater stops, the air often cools quickly towards the walls, then the walls cool slowly.
In an underfloor room the drop is almost a straight line. A single `k` imposes one shape on every
room. The model used here has two coefficients per room, both learned:

`share of the indoor-outdoor gap left after t = exp(−(t / τ)^p)`

- `τ` (hours) is the **speed**: the larger it is, the slower the room cools.
- `p` is the **shape**: with `p` near 1 the drop is almost a straight line while it stays small
  compared with the gap; below 1 the room cools fast, then slower and slower; above 1 the emitter
  keeps it warm at first, then it drops. `p = 1` is Newton's law, the proposal of the issue.

Simulated rooms with an air node and a wall node give this median error on nights that were not
learned (12 learned nights, 0.1 °C sensor), in °C, as single `k` / two-coefficient formula:

| Simulated room | learned `p` | 30 min | 1 h | 2 h | 4 h | 8 h |
|---|---|---|---|---|---|---|
| Light, convector | 0.45 | 0.40 / 0.19 | 0.66 / 0.16 | 0.61 / 0.22 | 0.34 / 0.23 | 1.32 / 0.21 |
| Medium, radiator | 0.60 | 0.04 / 0.21 | 0.23 / 0.10 | 0.39 / 0.21 | 0.26 / 0.22 | 1.14 / 0.28 |
| Heavy, underfloor | 1.05 | 0.06 / 0.05 | 0.05 / 0.04 | 0.07 / 0.08 | 0.17 / 0.18 | 0.22 / 0.21 |
| Medium, warm neighbouring rooms | 0.55 | 0.06 / 0.23 | 0.27 / 0.10 | 0.41 / 0.22 | 0.24 / 0.22 | 1.21 / 0.30 |

The formula is less accurate than `k` at 30 minutes in the two medium rooms. A table of learned
values at fixed times was also tried: it is about as accurate overall, but needs more nights at
each time and gives no closed formula to invert. The room parameters are assumptions, not
measurements; SC-001 settles the accuracy on recorded history.

### 2. The after-heat must be learned, not skipped

The issue suggests skipping the start of a segment while the emitter is still warm. #333 predicts
from the moment the heater stops, so the after-heat is part of what it must predict.

### 3. A minimum drop biases the model

Keeping only segments that dropped by at least 0.3 °C keeps the fast-cooling nights and discards
the slow ones, mostly in the heavy rooms where #333 saves the most. A segment is selected on its
duration and conditions, never on its result.

### Which thermostats it works with

Any climate entity must be able to learn its cooling. Versatile Thermostat (VTherm) adds
information but is never required.

| What the thermostat provides | How IHP knows that it is not heating | Open window |
|---|---|---|
| VTherm | `hvac_action` | its window binary sensor, when its window detection is on |
| Standard climate with `hvac_action` | `hvac_action` | not known |
| Standard climate without `hvac_action` | HVAC mode off, or setpoint at least 1 °C below the room | not known |

A climate without `hvac_action` cannot learn its heating (#252), but it can learn its cooling.

What VTherm 13.1.0 does when a window is open is configurable: turn off (the default), fan only,
or apply the temperature of the frost or eco preset **without changing the preset**. The HVAC mode
therefore does not tell a window. VTherm does not record its `window_manager` attribute, but it
publishes the detection, by sensor or by temperature drop, as its own `window_state` binary sensor,
which Home Assistant records like any entity. That sensor covers the four actions.

### Days already explored

The history of past nights is available as far back as the Recorder keeps it, but days already
explored for heating cycles are never read again. Without a migration, an upgraded installation
would only learn from the nights after the upgrade.

## Clarifications

### Session 2026-12-27

Decided with the maintainer:

- Q: Table of values or single `k`? → A: Neither: a formula whose learned coefficients give a
  straight line or a curve, depending on the room.
- Q: Does an open window turn the thermostat off? → A: Not necessarily, see above. The HVAC mode is
  not used to detect one.
- Q: What does the sensor show? → A: °C lost, not a time constant.
- Q: Which horizon matters? → A: None in particular. The model is learned and judged from 30
  minutes to 8 hours.
- Q: Which thermostats? → A: Standard climates as well as VTherm, as far as possible.
- Q: A setting to pick a window sensor on a standard climate? → A: No.
- Q: Replay the recorded history before coding? → A: No: the code comes first, the maintainer
  replays it on their own installation (`scripts/replay_cooling.py`).

Chosen by the producer, implemented as such, to be confirmed at the review:

- Q: When does a segment start and end? → A: It starts when the thermostat stops heating and ends
  at the first of: heating resumes, a window opens, sunrise, the room is warmed by something else,
  or the data ends. Any heating ends it, however short: a TPI pulse is heat.
- Q: A thermostat switched off at night? → A: It is learned like a lowered setpoint: the heater is
  stopped in both cases.
- Q: Open window on a thermostat that does not report it? → A: The fit minimises absolute errors
  over all nights, so a minority of aired nights has little effect. Using only the dark hours also
  removes the usual daytime airing.
- Q: Daylight? → A: Only the dark part of a segment is used: a stop before sunset starts no
  segment, and sunrise ends one. When the sun position is unknown, daylight is not checked.
- Q: Another heat source? → A: Once the room has dropped below its start temperature, regaining
  0.3 °C above its lowest reading ends the segment at that lowest reading. Before that, a rise is
  the after-heat of the emitter and is kept.
- Q: No outdoor source? → A: The same two-coefficient idea gives the drop directly, in °C:
  `drop = a · t^p`, a straight line when `p = 1`. It ignores the weather, and the sensor says so.
- Q: How far can it predict? → A: Up to the longest duration reached by at least 3 segments, 8
  hours at most. Beyond that the caller gets no answer rather than an extrapolation.
- Q: Which conditions does the sensor use? → A: The drop **in the first hour**, for the room's usual
  indoor-outdoor gap (the median over its learned nights). It moves when the room is better known,
  not with the weather of the day. One hour is only a display choice; the attributes give the drop
  at other durations.
- Q: `holding_duty`? → A: Moved to #334, its only user. Holding a temperature depends on the
  steady loss through the walls, which a night of cooling does not isolate.
- Q: Days already explored? → A: The storage migration forgets the explored days once, in the way
  #367 did, so the history still in the Recorder is read again. Stored cycles are kept until their
  own history is read again (#352).
- Q: Automatic learning off? → A: Segments are still collected and the sensor still shows the
  model, as nothing acts on it in this feature. #333 decides whether to use it then.
- Q: New option? → A: No. Thresholds and bounds are domain constants.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — A room learns how it cools from its past nights (Priority: P1)

A user updates IHP. Within a day, each room shows how many degrees it loses, learned from the
nights still in the Recorder.

**Why this priority**: Everything else in 0.11.0 depends on this model.

**Independent Test**: Extract a recorded week and compare the formula with the readings.

```gherkin
Scenario: A room learns its cooling from its nights
  Given a room with an outdoor temperature source
  And 3 nights in the history where heating stopped after sunset and did not resume for 4 hours
  When the history is extracted
  Then the room can predict its temperature up to 4 hours after a stop
  And the temperature it loses in the first hour is shown

Scenario: A room without enough nights says that it is learning
  Given a room with 2 nights where heating stopped for 4 hours
  When the history is extracted
  Then the temperature lost is unknown
  And its status is "learning"
```

**Acceptance Scenarios**:

1. **Given** nights generated with `τ = 20 h` and `p = 1`, **When** they are learned, **Then** the
   room loses 0.7 °C in the first hour for a gap of 15 °C.
2. **Given** nights generated with `τ = 100 h` and `p = 0.5`, **When** they are learned, **Then**
   for the same gap the room loses 1.4 °C in 1 hour and 2.7 °C in 4 hours.
3. **Given** an installation upgraded from 0.10.0 with every day already explored, **When** IHP
   starts, **Then** the days still in the Recorder are read again and feed the model, and no stored
   heating cycle is lost.
4. **Given** a day with a cooling segment but no heating cycle, **When** it is extracted, **Then**
   the segment is stored.

### User Story 2 — It works with a standard climate (Priority: P1)

**Why this priority**: IHP must not depend on VTherm.

**Independent Test**: Extract the same nights recorded by a VTherm, by a standard climate, and by a
climate without `hvac_action`.

```gherkin
Scenario: A climate that does not say when it heats still learns its cooling
  Given a standard climate without hvac_action
  And 3 nights where its setpoint went from 20 to 16 °C at 22:00 in a room at 20 °C
  When the history is extracted
  Then the temperature the room loses is shown
  And no heating cycle is learned
```

**Acceptance Scenarios**:

1. **Given** the same night on a VTherm and on a standard climate with `hvac_action`, **When** they
   are extracted, **Then** both give the same segment.
2. **Given** a climate without `hvac_action` whose setpoint is 0.5 °C below the room, **When** the
   history is extracted, **Then** no segment starts: it may still be heating.

### User Story 3 — IHP predicts a coast (Priority: P1)

Given the current temperatures, the domain answers how warm the room will be after a duration, and
how long it takes to fall to a floor.

**Why this priority**: This is the contract #333 is built on.

**Independent Test**: Call the domain service with known coefficients; no Home Assistant needed.

```gherkin
Scenario: Predict how long a room stays above a floor
  Given a room with a speed of 20 hours and a shape of 1
  And the room is at 20.0 °C and it is 5.0 °C outside
  When I ask how long it takes to cool to 19.0 °C
  Then the answer is 83 minutes
```

**Acceptance Scenarios**:

1. **Given** `τ = 100 h`, `p = 0.5` and the same temperatures, **When** the time to cool to 18.0 °C
   is asked, **Then** it is 123 minutes.
2. **Given** a room learned up to 4 hours, **When** the temperature after 5 hours is asked,
   **Then** there is no answer.
3. **Given** a floor not reached within the learned range, **When** the time to cool is asked,
   **Then** the answer says that the room stays above it for at least that long.

### User Story 4 — Misleading periods are left out (Priority: P2)

**Why this priority**: A wrong model would make #333 stop the heating too early or too late.

**Independent Test**: Extract one synthetic history per case.

```gherkin
Scenario: An open window ends the segment whatever VTherm does about it
  Given a VTherm set to apply its frost temperature when a window opens
  And heating stopped at 22:00
  And its window sensor turned on at 23:30
  When the history is extracted
  Then the cooling segment ends at 23:30
```

**Acceptance Scenarios**:

1. **Given** a window already open when heating stops, **When** the history is extracted, **Then**
   no segment starts.
2. **Given** a thermostat switched off at 22:00 with its windows closed, **When** the history is
   extracted, **Then** the segment is learned.
3. **Given** a segment under way at sunrise, **When** it is extracted, **Then** it stops there.
4. **Given** a room at 20 °C and 18 °C outside, **When** heating stops, **Then** nothing is learned
   (gap under 3 °C).
5. **Given** a room that dropped to 18.0 °C then climbs to 18.3 °C without heating, **When** the
   segment is extracted, **Then** it ends at the 18.0 °C reading.
6. **Given** 10 nights of which 2 cooled three times faster, **When** they are learned, **Then** the
   drop in the first hour moves by at most 0.2 °C compared with the 8 others alone.

### User Story 5 — A learning reset relearns the cooling (Priority: P3)

**Why this priority**: Consistency with the other learned values.

**Independent Test**: Reset a device that has learned, then extract its history.

```gherkin
Scenario: Reset the learned cooling
  Given a room that has learned how it cools
  When the user resets its learning
  Then the temperature lost is unknown
  And it is learned again from the Recorder history
```

**Acceptance Scenarios**:

1. **Given** a room that has learned, **When** only the learning mode changes, **Then** its cooling
   is kept: it does not depend on how heating cycles are detected.

### Edge Cases

- A segment spanning midnight, or cut by the edge of the period read: of two segments with the same
  start, the one that lasts longer is kept, so reading a day alone never shortens a stored night.
- A segment already under way at the first reading has an unknown start and is not learned.
- Outdoor temperature missing for part of a segment: the part without it is not used by the model
  that needs it.
- A sensor that reports rarely, or a climate briefly unavailable: the temperature at a time is the
  last one reported.
- VTherm without window detection has no window binary sensor: it is handled like a standard climate.
- Missing or unavailable window history counts as "not known", never as open.
- Load shedding (`power` preset) without heating is genuine cooling and is learned. The `safety`
  preset is not: the temperature sensor stopped reporting.
- A climate in cooling, drying or fan-only mode is not a free-cooling room: no segment.
- A daylight saving change during the night: durations are elapsed time, not clock time.
- An outdoor temperature above the floor asked for: the floor is never reached.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The domain MUST detect cooling segments from the history set the cycle extraction
  already reads. The only additional history read is VTherm's window binary sensor, when it exists.
- **FR-002**: Whether the heater is stopped MUST be read from `hvac_action`; without it, from the
  HVAC mode off or a setpoint at least 1 °C below the room temperature.
- **FR-003**: Segment detection MUST NOT require anything specific to VTherm. Finding VTherm's
  window sensor stays in the infrastructure, which hands the domain a neutral "window open" series.
- **FR-004**: A segment MUST record its start time, its start temperature, how long it lasted, and
  the indoor temperature and the time-weighted average outdoor temperature since the start, when
  known, sampled at 30 min, 1 h, 1 h 30, 2 h, 3 h, 4 h, 6 h and 8 h.
- **FR-005**: A segment MUST last at least 30 minutes. It MUST NOT be selected on its drop.
- **FR-006**: With an outdoor source, a sample MUST be used only if the indoor-outdoor gap is at
  least 3 °C at the start and at that sample.
- **FR-007**: `τ` and `p` MUST be fitted together on the samples of all stored segments within the
  retention window, minimising the sum of absolute errors on `(t / τ)^p`, with `p` between 0.3 and
  2. At least 3 segments are needed. The coefficients are recomputed, not stored.
- **FR-008**: A domain service MUST provide the temperature after a duration and the time to cool to
  a floor, and MUST tell apart "not learned", "beyond the learned range" and a value.
- **FR-009**: Segments MUST be stored per device in Home Assistant storage, pruned with the
  retention, and stored even for a period that holds no heating cycle.
- **FR-010**: A failure to detect or store segments MUST be logged and MUST NOT lose the heating
  cycles of the period. The period is left unexplored, to be retried (#352).
- **FR-011**: `reset_learning` MUST clear the segments; a learning mode change MUST keep them.
- **FR-012**: The storage migration MUST forget the explored days once and keep the stored cycles.
- **FR-013**: A diagnostic sensor per device MUST show the °C lost in the first hour after a stop,
  for the room's usual indoor-outdoor gap, with these attributes: `status` (`no_segment`,
  `learning`, `learned`), `segments_count`, `usual_gap`, `outdoor_source`, `window_source`, the °C
  lost at each sampled duration within the learned range, and the two coefficients.
- **FR-014**: The sensor MUST refresh through a Home Assistant event when the model changes, as the
  dead time sensor does.
- **FR-015**: Detection, fit and prediction MUST be stateless, fully typed domain services with no
  `homeassistant.*` import. Storage and sun position go through domain interfaces.
- **FR-016**: The start and end of each segment, and why it ended, MUST be logged at `DEBUG`; a
  first learned model at `INFO`.
- **FR-017**: The anticipation, the learned slopes and the dead time MUST NOT use the cooling model
  in this feature.

### Workflow Requirements *(mandatory)*

- **WR-001**: Producer: `speckit.specify`. Critical reviewer: `speckit.clarify`.
- **WR-002**: Reviewers: `speckit.checklist` (plan), `speckit.analyze` (tasks), `speckit.review`
  (implementation).
- **WR-003**: The answers chosen by the producer stay open until the maintainer confirms them; the
  pull request stays a draft until the replay of SC-001 to SC-004 is read.

### Documentation Requirements *(mandatory)*

- **DR-001**: `docs/users/HOW_IT_WORKS.md` explains the cooling model and what is left out, and the
  page listing the sensors describes the new one in °C.
- **DR-002**: `docs/users/CONFIGURATION.md`, "Using a climate that is not a Versatile Thermostat",
  says that a climate without `hvac_action` learns its cooling but not its heating.
- **DR-003**: `docs/architecture/OVERVIEW.md` and `CACHE_SYSTEM.md` describe the segment storage.
- **DR-004**: One CHANGELOG entry for #332. `README.fr.md` follows any change to `README.md`.

### Key Entities

- **Cooling segment**: a period in the dark without heating nor known open window, with the
  temperatures sampled at fixed durations.
- **Cooling model**: the speed and the shape of the room's drop, and the longest duration learned.

## Success Criteria *(mandatory)*

- **SC-001**: On the maintainer's recorded history, each night being predicted from the others, the
  median error is at most 0.3 °C at every sampled duration from 30 minutes up to the learned range,
  in each room with an outdoor source and at least 5 usable nights.
- **SC-002**: The same replay compares the formula with the single `k` at every duration. If `k` is
  as accurate in every room, `p` is fixed to 1.
- **SC-003**: The replay reports, per room, how many nights are usable and why the others are not.
- **SC-004**: The replay is repeated with the VTherm-only information removed, then without
  `hvac_action`, to measure what a standard climate loses.
- **SC-005**: After an upgrade, a room with 3 usable nights in the last 7 days shows its °C lost
  within 24 hours.
- **SC-006**: Learned slopes and dead times change only through the cycles read again.
- **SC-007**: The full test suite, ruff and mypy pass.

## Assumptions

- The Recorder keeps about 10 days by default, so the replay of SC-001 needs an export of the
  maintainer's history, or a longer Recorder retention set beforehand.
- The heater stops for at least 30 minutes on most evenings in heating season.

## Out of Scope

- Stopping the heating early (#333), holding duty and cost (#334), outdoor-aware slopes (#208).
- Learning the heating of a climate without `hvac_action` (#252).
- Wind, humidity, solar gain, a window sensor setting, and excluding a night by hand from the card.
