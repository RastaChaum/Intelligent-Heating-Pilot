---
stage: implementation
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: approved
---

# Feature Specification: Choose the Cycle Detection Mode a Device Learns From

**Feature Branch**: `feature/issue-351-learning-mode-choice`
**Created**: 2026-12-03
**Status**: Implemented
**Input**: GitHub issue #351, second step. The first step (#354, in 0.9.0-rc3) made cycle detection
pluggable and lets the card compare the modes live on a period; learning stayed on the
thresholds.

## Context

The card shows what each detection mode finds on the period it displays, but IHP always learns
from the thresholds. The user wants to choose, per device, the mode IHP learns from, and to
compare the modes on what matters: whether the preheats then arrive on time.

## Clarifications

### Session 2026-12-03

- Q: Where is the mode chosen? → A: In the card, next to the comparison of the modes (an
  administrator action, confirmed in a dialog), through a new WebSocket command. It is a learning
  choice, like the cycle exclusions, not a setting: it is stored apart from the config entry,
  takes effect at once without reloading the device, and survives restarts and learning resets.
- Q: What happens to what was learned? → A: The stored cycles, the learned slopes and the learned
  dead time came from the former mode, so they are cleared and learned again from the recorder
  with the new mode, as a learning reset does. The measured preheat arrivals are kept: they are
  what compares the modes. The exclusions are kept; one whose start time matches no cycle of the
  new mode stays until it is pruned with the retention window.
- Q: How are the modes compared on arrivals? → A: Each driven preheat records the mode learning
  used when the preheat started. The card shows, per mode, the prediction confidence and the
  median arrival error of its preheats, computed with the same rules as the confidence sensor.
  Arrivals recorded before this change were driven by the thresholds. The confidence sensor
  itself keeps scoring every preheat within the retention, whatever its mode.
- Q: Does a cycle of the rise fit mode keep its verdict once stored? → A: Yes: the fit and the
  identification verdict are stored with the cycle, so learning and the card read the same
  verdict after a restart. Cycles stored before carry neither and keep their current rules.
- Q: Tuning of the fit thresholds? → A: Out of scope; decided once the modes have been compared
  on real installations.

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Learn from the rise fit (Priority: P1)

1. **Given** a device learning from the thresholds, **When** an administrator chooses the rise
   fit, **Then** the device learns from the cycles the rise fit detects, its stored cycles are
   rise-fit cycles, and the measured arrivals are still there.
2. **Given** the chosen mode, **When** Home Assistant restarts, **Then** the device still learns
   from it.
3. **Given** the mode already in use, **When** it is chosen again, **Then** nothing is cleared.

### User Story 2 — Compare the modes on arrivals (Priority: P1)

1. **Given** preheats driven while learning from the thresholds, then from the rise fit, **When**
   the card asks for the preheats, **Then** it gets a confidence and a median error per mode.

### Edge Cases

- An unknown mode or a non-administrator is refused.
- A stored mode the integration no longer knows falls back to the thresholds.
- A preheat started under one mode and measured after a switch counts for the mode it started
  under.

## Requirements *(mandatory)*

- **FR-001**: `ILearningModeStore` MUST load and save the mode of a device; the HA adapter keeps
  it in its own store file.
- **FR-002**: `SwitchableCycleDetector` MUST implement `IHeatingCycleService` by delegating to the
  detector of the selected mode.
- **FR-003**: `ChooseLearningModeUseCase` MUST save the mode, select it, clear the learned cycles,
  slopes and dead time (not the arrivals, not the exclusions) and relaunch the extraction; choosing
  the current mode MUST change nothing.
- **FR-004**: `ArrivalObservation` and `PreheatOutcome` MUST carry the learning mode; stored
  outcomes without it read as the thresholds.
- **FR-005**: The arrival tracker MUST give a `PredictionConfidence` per mode.
- **FR-006**: Stored cycles MUST keep their fit and identification verdict.
- **FR-007**: WebSocket: `cycles/set_learning_mode` (administrators); `preheats` adds
  `confidence_by_mode`; `instances` and `cycles/detect` report the current learning mode.
- **FR-008**: The card MUST offer, to an administrator, to learn from another mode of the
  comparison, after a confirmation, and show the confidence and median arrival error per mode.

## Success Criteria *(mandatory)*

- **SC-001**: Switching a device to the rise fit relearns from the rise-fit cycles of the recorder
  and keeps its arrivals.
- **SC-002**: Every existing test passes; a device that never chose keeps learning from the
  thresholds.

## Out of Scope

- Tuning the fit thresholds and the 15-minute shedding bridge.
- Choosing the mode in the configuration forms or for every device at once.

## Plan

- `domain/value_objects/cycle_detection_mode.py`: `DEFAULT_LEARNING_DETECTION_MODE`.
- `domain/interfaces/learning_mode_store_interface.py`: `ILearningModeStore`.
- `domain/services/switchable_cycle_detector.py`: `SwitchableCycleDetector`.
- `domain/value_objects/preheat_arrival.py`: `learning_mode` on observation and outcome.
- `application/use_cases/choose_learning_mode_use_case.py`: `ChooseLearningModeUseCase`.
- `application/use_cases/track_preheat_arrival_use_case.py`: mode tagging, confidence per mode.
- `application/use_cases/compare_cycle_detection_use_case.py`: learning mode read from the detector.
- `infrastructure/adapters/learning_mode_storage.py`, `heating_cycle_storage.py`,
  `preheat_arrival_storage.py`: persistence.
- `infrastructure/websocket_api.py`, `heating_application.py`: command and wiring.
- `frontend/`: learn-from button, confirmation, confidence per mode.

## Tasks

1. design: this specification, the port and the detector.
2. test: BDD scenario of the switch, unit tests of the detector, the use case, the tagging, the
   storage and the WebSocket command; card modules.
3. feat: implementation.
4. docs: CHANGELOG, card guide, architecture.
