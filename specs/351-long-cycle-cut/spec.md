---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: approved
---

# Feature Specification: A Cycle Longer Than the Maximum Duration Is Cut, Not Discarded

**Feature Branch**: `fix/issue-351-long-cycles-cut`
**Created**: 2026-12-04
**Status**: Approved
**Input**: Field analysis of 8 rooms over one week (27/11 → 04/12), cycle detection replayed
with the domain code of v0.9.0-rc4, while comparing the cycle detection modes of #351.

## Context

`HeatingCycleService._create_cycles()` returned no cycle when the cycle lasted longer than
`max_cycle_duration_minutes`. The option was described as filtering abnormally long cycles
(malfunctions). On a TPI thermostat, a long cycle is the normal case of a slow preheat: the
thermostat approaches its target at 20–50 % power, and the grace period bridges load sheddings
and brief `off` periods. With the option at 120 minutes, 31 of the week's cycles were discarded,
24 of which would have been learned, against 43 cycles learned in total. The cycles lost are the
slowest preheats, so learning is biased toward fast mornings and anticipation is too short.

## Clarifications

### Session 2026-12-04

- Q: Discard, cut or keep whole? → A: Cut at `start + max_cycle_duration_minutes`. Keeping the
  cycle whole would make the option meaningless; cutting keeps its purpose (bound the part of a
  cycle analysed) without losing the cycle.
- Q: What is measured on a cut cycle? → A: Everything within the cut window: end temperature read
  at the cut (last reading at or before it), dead time, plateau, slope, disturbance, energy and
  tariff breakdown. A disturbance recorded after the cut does not disturb the cut cycle.
- Q: Which slot is a cut cycle filed under? → A: The slot that came due while the room was still
  heating toward the target, looked up over the whole demand (start to the uncut end). The cut is
  a measurement window; the cycle was still heating for that slot.
- Q: Does the rest of the demand start a new cycle? → A: No. The cycle ends where it always
  ended; only what is recorded is cut, so no cycle starts in the middle of the rise.
- Q: A dead time longer than the maximum? → A: The cut cycle has no heating phase and is not
  learned, as any cycle in which the room never warmed. The documentation says to raise the
  option above the longest dead times.
- Q: Minimum duration, split duration? → A: Unchanged. The minimum is checked on the uncut
  duration; splitting applies to the cut cycle.
- Q: Rise-fit mode? → A: Out of scope: it has no maximum duration (its horizon is the maximum
  anticipation).

## User Scenarios & Testing *(mandatory)*

### User Story 1 — A slow preheat is learned (Priority: P1)

**Acceptance Scenarios**:

1. **Given** cycles of at most 120 minutes and a preheat from 18.4 °C, flat for 30 minutes, then
   rising 0.4 °C/h to its target, **When** cycles are extracted, **Then** one cycle of 120
   minutes ending at 19.0 °C is kept, with a 60-minute dead time, a 0.4 °C/h slope, and it is
   learned from.
2. **Given** the same preheat whose slot comes due 200 minutes after its start, **When** cycles
   are extracted, **Then** the cut cycle is filed under that slot.
3. **Given** a preheat that reaches its target within the maximum, **When** cycles are extracted,
   **Then** it ends when the room reaches its target, as before.

### Edge Cases

- A cycle exactly as long as the maximum is not cut.
- A cycle still open when the data ends is cut too.
- A disturbance recorded after the cut is ignored.

## Requirements *(mandatory)*

- **FR-001**: A cycle longer than `max_cycle_duration_minutes` MUST be kept, ending at
  `start + max_cycle_duration_minutes`, with the indoor temperature read at that time.
- **FR-002**: Its dead time, plateau, slope and disturbance MUST be measured within the cut
  window.
- **FR-003**: Its slot MUST be looked up over the uncut cycle.
- **FR-004**: The option description (EN, FR) and the user documentation MUST describe the cut.

## Success Criteria *(mandatory)*

- **SC-001**: Replayed on the week analysed, no learnable cycle is lost to the maximum duration.
- **SC-002**: The full test suite, ruff and mypy pass.
