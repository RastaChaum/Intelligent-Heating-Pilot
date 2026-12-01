---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: done
---

# Feature Specification: Lovelace card for an IHP instance

**Feature Branch**: `claude/incomplete-cycle-info-5syt34`
**Created**: 2026-12-01
**Status**: Implemented
**Input**: Issue #329 "Lovelace card for an IHP instance: status, learned slopes and heating
cycles", plus a request from the maintainer: the card must make the cycles stored in an older
format (with incomplete information) easy to spot, and let the user exclude all of them in one
action.

## Principle

The card observes and explains; configuration stays in the options flow. Everything the card
shows comes from a read-only WebSocket API that is useful on its own. The only things the card
changes are which cycles are learned from, and a learning reset that already exists as a
service.

## Clarifications

### Session 2026-12-01

- Q: How does IHP tell a cycle stored in an older format? → A: By its values. The disturbance,
  the heating phase, the temperature at the end of the dead time, the late-preheat slot and the
  plateau were all first recorded in 0.7.1 (#245, #254, #255, #267). A stored cycle without a
  disturbance or heating-phase value was therefore stored before 0.7.1 and misses all of them.
  The stored file cannot tell more: every save rewrites all cycles with every key.
- Q: Are cycles in an older format still learned from? → A: Yes, as today (with the former
  speed floor, #255), unless the user excludes them.
- Q: Does an exclusion survive a learning reset? → A: Yes. A reset re-extracts the cycles from
  the recorder, and the shower that disturbed a cycle did not go away. An exclusion made
  because the cycle was in an older format lapses by itself once the cycle is stored again in
  the current format (after a reset, within the recorder's retention).
- Q: What does excluding the only cycle of an hour do to that hour? → A: The hour heated but has
  no learnable cycle any more: it is rejected and falls back to the global slope, exactly like
  an hour whose only cycle was disturbed.
- Q: Who may change exclusions? → A: Administrators only; reading is open to every user.
- Q: Which hour does the card file a cycle under? → A: The same contextual hour as the learning
  (`ContextualLHSCalculatorService.extract_hour_from_cycle`), returned by the API for each
  cycle: the slot it was late for, else the hour nearest to its end. A cycle is counted once.
- Q: Where do past anticipated starts come from? → A: From the recorder history of the
  anticipated start sensor: it covers every anticipation, not only the preheats IHP drove.
- Q: What happens to the dead time when no cycle is left to learn from? → A: The learned
  dead time is forgotten and the configured one applies, as the slopes fall back to their
  default (maintainer, on #329). Learnable cycles without a measured dead time keep the
  learned value, as before.
- Q: Are exclusions ever removed? → A: Yes: the exclusions of cycles older than the
  retention window are pruned at each cycle refresh, with the same window as the cycles
  (maintainer, on #329).
- Q: What about the last-preheat tile and its arrival error? → A: Hidden until #301; the API
  returns the stored preheat record so the card can show which slot IHP is driving.

## User Scenarios & Testing *(mandatory)*

### User Story 1 - See what IHP learned and why it acts (Priority: P1)

A user adds the card to a room's dashboard, picks the IHP instance, and sees its status, a
timeline of the room temperature with setpoint, slots, anticipated starts and detected cycles,
the learned slope of each hour and every stored cycle with its values.

**Independent Test**: call the read commands for a loaded instance; render the card against a
mocked `hass`.

**Acceptance Scenarios**:

1. **Given** an instance with stored cycles, **When** the cycles are read, **Then** every stored
   cycle is returned with its values, its derived values (slope, ΔT, duration), its contextual
   hour and whether it is used for learning, and if not, why.
2. **Given** an hour whose cycles were all disturbed, **When** the slopes are read, **Then** the
   hour is reported as rejected and the global slope is given as reference.
3. **Given** several instances, **When** the instances are listed, **Then** each one comes with
   its name, climate entity, schedulers, enabled state and the entity ids of its sensors.

### User Story 2 - Exclude a bad cycle from learning (Priority: P1)

A user opens a cycle disturbed by a shower and excludes it. The learned slopes are recomputed
right away; the exclusion survives a restart and a re-extraction. Re-including it restores it.

**Acceptance Scenarios** (BDD: `tests/features/cycle_exclusion.feature`):

1. **Given** two learnable cycles, **When** the user excludes the faster one, **Then** the
   global slope is the slope of the other one, and the excluded cycle is reported as
   "excluded".
2. **Given** an excluded cycle, **When** the cycles are extracted again, **Then** it is still
   excluded.
3. **Given** an excluded cycle, **When** the user re-includes it, **Then** it is learned again.

### User Story 3 - Spot and drop cycles stored in an older format (Priority: P1)

A user who upgraded from a version before 0.7.1 sees which cycles miss information, which
information they miss, and excludes all of them with one action.

**Acceptance Scenarios** (BDD: `tests/features/cycle_exclusion.feature`):

1. **Given** a cycle stored before 0.7.1 and a cycle in the current format, **When** the cycles
   are read, **Then** only the first one is flagged as stored in an older format, with the
   missing information listed.
2. **Given** cycles in an older format, **When** the user excludes the outdated cycles, **Then**
   all of them are excluded at once and the slopes are learned from the others only.
3. **Given** a cycle excluded for its older format, **When** it is stored again in the current
   format, **Then** it is learned from again.

### User Story 4 - The card ships with the integration (Priority: P2)

A user who installed IHP through HACS finds the card in the card picker without installing
anything else. The card works at phone width, in English and French, in light and dark themes.

### Edge Cases

- An instance that is not loaded (disabled, failed setup): the read commands answer
  `not_found`; the card says so.
- A cycle older than the recorder retention: the details show the stored values and say that
  the curve is no longer in the recorder.
- No stored cycle yet: the card says that IHP is still learning.
- An exclusion for a cycle that has since been pruned: harmless, it matches nothing.
- Start times are compared in UTC whatever the timezone of the stored value.

## Requirements *(mandatory)*

- **FR-001**: A read-only WebSocket API lists the instances, the cycles of an instance, its
  hourly and global slopes, and its stored preheat record.
- **FR-002**: Each cycle carries its learning verdict: `used`, `excluded`, `disturbed`,
  `no_heating_phase`, `no_heating_slope` or `legacy_too_slow`. The verdict uses the same rule
  as the learning (`learning_cycle_filter`).
- **FR-003**: Each cycle says whether it was stored in an older format and which information
  it misses.
- **FR-004**: Exclusions are stored apart from the cycles, keyed by instance and cycle start
  time, and applied whenever cycles are learned from (global slope, contextual slopes, dead
  time, anticipation).
- **FR-005**: Changing exclusions relearns the slopes and dead time from the stored cycles and
  refreshes the sensors.
- **FR-006**: One command excludes every cycle stored in an older format.
- **FR-007**: The card is served by the integration and loaded in the frontend; its URL changes
  with the integration version.
- **FR-008**: The card offers a visual editor (instance, timeline period, sections) with no IHP
  setting, and a reset learning button with a confirmation.
- **FR-009**: Card strings exist in English and French.

## Success Criteria

- **SC-001**: The read API and the exclusion rules are covered by unit, BDD and integration
  tests.
- **SC-002**: The card renders at 390 px and 1100 px wide, in English and French, light and
  dark, without horizontal scroll (checked with Playwright screenshots).
- **SC-003**: The card adds no third-party dependency and stays under its size budget.
