---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: approved
---

# Feature Specification: Regulation Cycles Are Hidden From the IHP Card

**Feature Branch**: `ccr-bb8c2caa-4pcxh6`
**Created**: 2026-12-02
**Status**: Approved
**Input**: GitHub issue #345 — "Hide regulation cycles from the IHP card"

## Context

A heating cycle starts when the thermostat is in a heating mode, its `hvac_action` is `heating`,
and the room is more than `temp_delta_threshold` (0.2 °C by default) below the target
(`HeatingCycleService._should_start_cycle`). It ends when the room comes within that threshold
of the target, when the heating mode goes off, or when the target drops for longer than the
grace period.

A Versatile Thermostat driven by TPI keeps a static error of a few tenths below its target and
heats in short pulses to hold it. Each pulse while the room is just past the threshold starts a
cycle. The room is already where it should be: there is nothing to preheat, the dead time never
ends, and the cycle is left out of learning with the verdict `no_heating_phase`
("The room never warmed up").

### What the card shows (2026-11-27)

| Start | End | Start temp | End temp | Target | Outdoor | Verdict |
|---|---|---|---|---|---|---|
| 15:51 | 16:50 | 19.8 °C (shown rounded) | 19.7 °C | 20.0 °C | 11.2 °C | The room never warmed up |

The start temperature is shown rounded: `20.0 - 19.8` is below 0.2 in floating point, so the
recorded value was below 19.8 (e.g. 19.76). Learning is not affected, but these cycles clutter
the cycle table, the timeline bands and the "last cycle" tile, and look like a malfunction.

## Clarifications

### Session 2026-12-02

- Q: Change the cycle detection (a start threshold above the end threshold, i.e. hysteresis)?
  → A: No. These cycles are already left out of learning: with equal start and end thresholds,
  a cycle starting just past the threshold ends long before the room gains the 0.2 °C that ends
  the dead time. Hysteresis would only remove them from the list, at the cost of changing the
  extraction. Classifying and hiding them is enough.
- Q: What is a regulation cycle? → A: A cycle whose room was less than
  `REGULATION_MAX_START_GAP_C` (0.5 °C) below its target at its start, and in which no heating
  phase was observed (`heating_phase_observed` is `False`). A cycle with a heating phase is never
  a regulation cycle, so no learnable cycle is ever hidden, a short underfloor preheat included.
- Q: Flag or verdict? → A: A learning verdict, `regulation`, more precise than
  `no_heating_phase` for these cycles. It keeps one place that says why a cycle is not learned,
  and the card explains it ("The room was already at its target").
- Q: Verdict order? → A: Excluded by the user, then the legacy rule, then disturbed, then
  regulation, then no heating phase, then no heating slope. A disturbed or excluded regulation
  cycle keeps its more important reason and stays visible.
- Q: A gap of exactly 0.5 °C? → A: Not a regulation cycle: the gap must be strictly below the
  constant, with the float tolerance (`20.0 - 19.5` counts as 0.5).
- Q: Cycles already in the cache? → A: The verdict is derived from stored values, so they are
  classified at once, without re-extraction. A cycle cached before `heating_phase_observed` was
  recorded (`None`) is never a regulation cycle: it keeps the legacy rule.
- Q: What does "hidden by default" cover? → A: The cycle table (the **All** and **Not used**
  filters), the timeline bands and the last-cycle tile of the status. A **Regulation (N)**
  filter, shown only when N > 0, lists them; they can be opened and excluded like any cycle.
- Q: New option? → A: No. The gap is a domain constant; an option can follow if a need appears.
- Q: Learning? → A: Unchanged. The set of learnable cycles is the same, since a regulation cycle
  already had the `no_heating_phase` verdict.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — A regulation pulse is recognised (Priority: P1)

A household whose TPI thermostat holds the room a few tenths below the target sees its
maintenance pulses named as such, not as heating that "never warmed the room".

**Why this priority**: It is the classification every other story relies on.

**Independent Test**: Build a cycle starting 0.24 °C below its target without a heating phase and
read its learning verdict.

**Acceptance Scenarios**:

1. **Given** a cycle starting at 19.76 °C for a 20.0 °C target, ending at 19.7 °C, in which the
   room never gained 0.2 °C, **When** its learning verdict is read, **Then** it is `regulation`
   and it is not learned from.
2. **Given** a cycle starting at 19.0 °C for a 20.0 °C target in which the room never gained
   0.2 °C, **When** its learning verdict is read, **Then** it is `no_heating_phase`.
3. **Given** a cycle starting at 19.8 °C for a 20.0 °C target whose room gained 0.2 °C, **When**
   its learning verdict is read, **Then** it is not `regulation`.

### User Story 2 — The card hides regulation cycles by default (Priority: P1)

The cycle table, the timeline and the status show the cycles that matter; the regulation
cycles are one filter away.

**Why this priority**: It is the visible outcome the user asked for.

**Independent Test**: Give the card's data functions a list mixing used, not used and regulation
cycles and read what each filter, the timeline and the last-cycle tile keep.

**Acceptance Scenarios**:

1. **Given** cycles of which some are regulation cycles, **When** the **All** or **Not used**
   filter is applied, **Then** no regulation cycle is listed.
2. **Given** three regulation cycles, **When** the card draws the filters, **Then** it offers
   **Regulation (3)**, which lists exactly those three.
3. **Given** no regulation cycle, **When** the card draws the filters, **Then** it offers no
   regulation filter.
4. **Given** a regulation cycle newer than every other cycle, **When** the status is drawn,
   **Then** the last-cycle tile shows the newest other cycle.
5. **Given** a regulation cycle, **When** the timeline is drawn, **Then** it has no band.
6. **Given** a regulation cycle opened from the **Regulation** filter, **When** its details are
   shown, **Then** they explain that the room was already at its target and it can be excluded.

### User Story 3 — The API reports regulation cycles (Priority: P2)

A custom dashboard reading the WebSocket API can tell regulation cycles apart and count them.

**Acceptance Scenarios**:

1. **Given** a regulation cycle, **When** the `cycles` command is called, **Then** its
   `learning.reason` is `regulation` and `learning.used` is `false`.
2. **Given** two regulation cycles, **When** the `cycles` command is called, **Then** its summary
   has `regulation: 2`.

### Edge Cases

- A gap of exactly 0.5 °C: not a regulation cycle.
- A regulation cycle excluded by the user: verdict `excluded`, listed by **All**.
- A disturbed cycle with a small gap and no heating phase: verdict `disturbed`.
- A cycle cached before `heating_phase_observed` was recorded: legacy rule, never `regulation`.
- A sub-cycle of a split cycle carries the `heating_phase_observed` of its cycle and its own start
  temperature: it is classified on those, like any cycle.
- A card version older than the integration receives `regulation` as a reason: out of scope, the
  card is shipped with the integration.

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: The domain MUST define `REGULATION_MAX_START_GAP_C = 0.5` and a rule telling whether
  a cycle is a regulation cycle: `heating_phase_observed is False` and
  `target_temp - start_temp < REGULATION_MAX_START_GAP_C - TEMP_FLOAT_TOLERANCE_C`.
- **FR-002**: `learning_verdict` MUST return `CycleLearningVerdict.REGULATION` for a regulation
  cycle, after the excluded, legacy and disturbed checks and before the no-heating-phase check.
- **FR-003**: The set of cycles learned from (global slope, hourly slopes, dead time) MUST stay
  unchanged.
- **FR-004**: The `cycles` WebSocket command MUST report `regulation` as the learning reason of
  such cycles and count them in its summary under `regulation`.
- **FR-005**: The card MUST leave regulation cycles out of the **All** and **Not used** filters,
  the timeline bands and the last-cycle tile.
- **FR-006**: The card MUST offer a **Regulation (N)** filter when N > 0, listing only them, with
  the same details and exclusion actions as any cycle.
- **FR-007**: The card MUST explain the `regulation` reason in English and French.
- **FR-008**: The rule MUST live in the domain layer, free of Home Assistant imports, as a pure
  function over the `HeatingCycle` value object; no new interface or event is needed.
- **FR-009**: Every new public function MUST be fully typed with a Google-style docstring.
- **FR-010**: No new logging is needed: the verdict is computed for display, without a state
  change. No service gains state.

### Workflow Requirements *(mandatory)*

- **WR-001**: Producer: `speckit.specify`; critical reviewer: `speckit.clarify`.
- **WR-002**: Plan reviewed by `speckit.checklist`, tasks by `speckit.analyze`, implementation by
  `speckit.review`.
- **WR-003**: No reviewer challenge is left open (see Clarifications).

### Documentation Requirements *(mandatory)*

- **DR-001**: `docs/users/CARD.md` MUST describe the regulation reason, the filter and what is
  hidden by default; `CHANGELOG.md` MUST list the change under Unreleased.
- **DR-002**: No contributor documentation changes: no architecture or workflow change.
- **DR-003**: All documentation and code in English; `README.md` is not changed.
- **DR-004**: No duplicated guidance and no ad-hoc report.

### Key Entities

- **CycleLearningVerdict**: gains `REGULATION` ("regulation").
- **HeatingCycle**: unchanged; the rule reads `start_temp`, `target_temp` and
  `heating_phase_observed`.

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: The 2026-11-27 15:51 cycle is shown as a regulation cycle and is absent from the
  default cycle list.
- **SC-002**: No cycle learned from before the change is hidden or stops being learned from.
- **SC-003**: The existing learning, API and card tests pass unchanged, except those asserting the
  summary or the reasons list.

## Assumptions

- 0.5 °C is above the static error of most TPI settings and below the gap of a real preheat
  (usually from an eco setpoint 1.5 °C or more lower).
- The hourly slope chart keeps counting regulation cycles: it is out of scope, as is the effect of
  a regulation cycle with a slightly positive slope on the rejected hours (see Out of Scope).

## Out of Scope

- Hysteresis on the cycle start.
- The plateau that starts at the end of the dead time (separate issue).
- Rejected hours: an hour whose only cycles are regulation cycles with a slightly positive slope
  is rejected today and drops its stored hourly slope. Unchanged here; to be assessed separately.
