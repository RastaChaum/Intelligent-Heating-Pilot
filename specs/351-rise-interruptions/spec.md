---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: approved
---

# Feature Specification: Rise-Fit Rises Survive Brief Offs and Setpoint Blips

**Feature Branch**: `feature/issue-351-rise-interruptions`
**Created**: 2026-12-04
**Status**: Approved
**Input**: GitHub issue #351 ("other ends are kept as flags, not as cycle cuts") and a field
analysis of 8 rooms over one week (27/11 → 04/12), `cycles/detect` replayed with the domain code
of v0.9.0-rc4.

## Context

The `rise_fit` mode found 235 cycles in the week where the reference holds 82 rises of at least
0.3 °C: 131 cycles shorter than 15 minutes, 93 shorter than 5, and 26 rises split into up to 15
pieces. Two control events cut the rises:

- **The heating mode switched off for a few minutes.** A central load shedding switches several
  thermostats off for about 5 minutes, every 5 to 10 minutes, while VTherm's `requested_state`
  stays `heat`. Only the VTherm `power` preset was bridged: 135 rises ended on `mode_off`, and 123
  were anchored again within 15 minutes on `heating_mode_on`.
- **A setpoint lowered for seconds.** A scheduler applying eco then comfort within 35 seconds
  ended the rise (`setpoint_lowered`) and anchored a new one (`setpoint_step_up`): 9 cases.

A fragment starting in the middle of a rise has no dead time and an inflated slope, and is
sometimes learnable (Maxence 02/12 04:28, 17 minutes at 2.78 °C/h): the same rise was learned
twice, once badly.

## Clarifications

### Session 2026-12-04

- Q: Which offs are bridged? → A: Any heating mode off ending within
  `RISE_MAX_BRIDGED_OFF_MINUTES` (15, the bridged shedding delay). VTherm's `requested_state` is
  not recorded by the history reader and other climates have none; the threshold mode already
  bridges any off shorter than its grace period. A longer off (window open, heating switched off)
  ends the rise where it started, as before.
- Q: Is a bridged off left out of the heating time, like a shedding? → A: No. Such offs recur
  during preheats (8 to 12 per preheat here): leaving them out would double the slope, while the
  preheats IHP will drive meet the same offs. The heater's inertia also keeps the room warming
  meanwhile. A `power` shedding (about one minute) keeps its current treatment.
- Q: Is heating back on after a bridged off an anchor? → A: No: a central load shedding is not a
  new demand, as the end of a shedding is not. Exception: a target raised during the off anchors
  a setpoint step up when heating is back, since the heating could only answer it then.
- Q: The replay missed 4 more rises: why? → A: Their preheat starts with a comfort slot applied
  during a VTherm `power` shedding (target 15 °C, then 20 °C when it is lifted). The end of a
  shedding was never an anchor, so these rises were only caught by tail fragments, which the
  bridging removed. A target above the one the shedding interrupted now anchors a setpoint step
  up when it ends, as after a short off.
- Q: Which setpoint drops are ignored? → A: A target lowered and raised back within
  `RISE_SETPOINT_DROP_DEBOUNCE_MINUTES` (2). One lowered for longer ends the rise when it was
  lowered, not when the delay expired.
- Q: An interruption with no record while it lasts? → A: Measured when it ends too: a 40-minute
  off or shedding without any reading in between still ends the rise (the shedding case was
  bridged before, a latent bug).
- Q: Learnability thresholds (span, amplitude, implausible slope)? → A: Unchanged here: the
  fragments they let through came from the cuts this change removes. To revisit on the replay.
- Q: Learning mode? → A: Unchanged: devices learn from the thresholds until their user chooses
  the rise fit in the card.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — A preheat under a central load shedding is one rise (Priority: P1)

**Acceptance Scenarios**:

1. **Given** a preheat anchored at 05:28 whose heating is switched off for 5 minutes every 10
   minutes from 06:40 to 07:40, **When** rises are identified, **Then** there is one rise,
   anchored at 05:28, ending when the room reaches its target, learnable, at 0.33 °C/h.
2. **Given** a room near its target, **When** the heating is switched off for 5 minutes and back
   on, **Then** no rise is anchored.
3. **Given** a target raised during a 5-minute off, **When** heating is back, **Then** a rise is
   anchored then, on a setpoint step up.
4. **Given** an off of 40 minutes, **When** rises are identified, **Then** the rise ends where
   the off started and heating back on anchors a new rise.

5. **Given** a room at 18 °C shed at 05:27, **When** the shedding ends at 05:28 with the target
   at 20 °C, **Then** a rise is anchored at 05:28 on a setpoint step up.

### User Story 2 — A setpoint blip does not split a preheat (Priority: P1)

1. **Given** a preheat whose target is lowered to 18.0 °C at 07:30 and raised back 35 seconds
   later, **When** rises are identified, **Then** there is one rise ending at the target.
2. **Given** a target lowered for good, **When** rises are identified, **Then** the rise ends
   when it was lowered.

## Requirements *(mandatory)*

- **FR-001**: A heating mode off ending within 15 minutes MUST NOT end a rise nor be left out of
  its heating time.
- **FR-002**: Heating back on after such an off MUST NOT anchor a rise, unless the target was
  raised during the off (setpoint step up, anchored when heating is back).
- **FR-003**: A longer off MUST end the rise at its start, also when no record came during it,
  and heating back on after it MUST anchor a rise.
- **FR-004**: A setpoint lowered and raised back within 2 minutes MUST NOT end a rise; one
  lowered longer MUST end it at the time it was lowered, also at the end of the data.
- **FR-005**: A load shedding longer than 15 minutes MUST end the rise even when no record came
  during it.
- **FR-006**: The end of a load shedding MUST anchor a setpoint step up when the target is then
  above the one the shedding interrupted, and nothing otherwise.

## Success Criteria *(mandatory)*

- **SC-001**: Replayed on the week analysed, rises split in several cycles and cycles shorter
  than 5 minutes drop by an order of magnitude, without more missed rises.
- **SC-002**: The full test suite, ruff and mypy pass.

## Results

Replay of the week analysed, 8 rooms, 82 reference rises of at least 0.3 °C:

| | Before | After |
| --- | --- | --- |
| Cycles detected | 235 | 107 |
| Cycles shorter than 5 minutes | 99 | 5 |
| Rises split in several cycles | 26 | 3 |
| … with several learnable pieces | 9 | 0 |
| Rises missed | 2 | 0 |
| Rises with no learnable cycle | 11 | 8 |

No learnable cycle duplicates a rise any more, so the learnability thresholds stay unchanged.
