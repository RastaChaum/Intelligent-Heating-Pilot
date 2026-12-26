---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: draft
---

# Feature Specification: A Day Is Explored Only Once Its Cycles Are Stored

**Feature Branch**: `fix/issue-352-explored-days-without-cycles`
**Created**: 2026-12-24
**Status**: Draft
**Input**: GitHub issue #352 — "Days marked explored without their cycles are never re-extracted:
heating cycles are lost"

## Context

`explored_dates` is the single source of truth for what still needs extracting. Two paths marked
a period explored without its cycles: any exception of the extraction, and a storage failure
swallowed by `_on_cycles_extracted()`. #187 had only covered failed history reads. The daily
refresh also marked today explored, hours before the day was over.

Relearning from the history covers the integration and the card.

## Clarifications

### Session 2026-12-24

- Q: Which error still marks a period explored? → A: Only `MissingHistoryError`, raised by the
  detector when the history lacks the data cycles are detected from. It is what a purged period
  gives, and reading it again cannot help.
- Q: Which failures are retried day by day at once? → A: Those of the cycle detection. A failed
  read is not: up to 7 more queries would hit a Recorder that is already struggling. Nor is a
  storage failure, which reading the history again cannot fix. Both are left to the daily refresh.
- Q: Does a failure to learn (slopes, dead time) leave the days unexplored? → A: No. The cycles
  are stored, and the next learning reads them all.
- Q: `on_demand_extraction()`? → A: Removed. Nothing called it, it did not forget the explored
  days, and a learning reset did not stop it.

### Session 2026-12-26

- Q: A command reading chosen days again, next to the learning reset? → A: No. Both forget, read
  the recorder and learn. They are one operation, like the change of learning mode, and differ
  only in what is forgotten first.
- Q: Does relearning replace the stored cycles? → A: Only those whose whole history was read
  again. The Recorder keeps no heating state beyond its retention, so any other removed cycle
  would be lost for good.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — An error does not lose cycles (Priority: P1)

**Acceptance Scenarios**:

1. **Given** cycles that cannot be saved, **When** the period is extracted, **Then** it is not
   marked explored.
2. **Given** a 7-day period whose third day cannot be processed, **When** it is extracted,
   **Then** every day but the third is marked explored.
3. **Given** a purged period, **When** it is extracted, **Then** it is marked explored.
4. **Given** the daily refresh, **When** it has read yesterday and today, **Then** only yesterday
   is marked explored.

### User Story 2 — Lost cycles are recovered (Priority: P2)

**Acceptance Scenarios**:

1. **Given** explored days without their cycles, **When** an administrator relearns from the
   history, **Then** the cycles still in the recorder are stored and learned from.
2. **Given** cycles whose history is purged, in full or in part, **When** the history is read
   again, **Then** they are kept.
3. **Given** a cycle stored from 23:00 to 02:00, **When** the second day is read again, **Then**
   no cycle starting at midnight is added.
4. **Given** the choice to forget the rest, **When** the card asks to confirm, **Then** it says how
   many cycles are lost for good.

### Edge Cases

- A day that fails at every attempt is retried each day until it leaves the retention window. The
  retry takes the most recent gap first, so older gaps wait meanwhile, as since #187.

## Requirements *(mandatory)*

- **FR-001**: A period MUST be marked explored only once its cycles are stored, or on
  `MissingHistoryError`.
- **FR-002**: A multi-day period whose cycle detection fails MUST be retried day by day.
- **FR-003**: Today and later days MUST NOT be marked explored, whatever the caller.
- **FR-004**: Days explored without cycles because of an error, and days left to retry, MUST be
  logged at WARNING with the device's friendly name.
- **FR-005**: `cycles/relearn` MUST be restricted to administrators and, unless asked to forget,
  MUST keep every cycle whose history is no longer complete in the recorder.
- **FR-006**: The CHANGELOG and the documentation MUST describe the change.

## Success Criteria *(mandatory)*

- **SC-001**: The scenarios above pass as automated tests.
- **SC-002**: The full test suite, ruff and mypy pass.
