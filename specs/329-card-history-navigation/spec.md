---
stage: specification
producer_agent: speckit.specify
critical_reviewer_agent: speckit.clarify
plan_reviewer_agent: speckit.checklist
tasks_reviewer_agent: speckit.analyze
implementation_reviewer_agent: speckit.review
review_status: done
---

# Feature Specification: Explore the history from the IHP card

**Feature Branch**: `feature/issue-329-card-explore-history`
**Created**: 2026-12-02
**Status**: Implemented
**Input**: Maintainer feedback on the card of #329: open a sensor's history from its tile,
24 hours by default on a phone, read the curves under the pointer, pick and step through
the period shown, view a chart full screen, list the cycles of the period shown, and list
the cycles learned under an hour from the slopes chart.

## Principle

Frontend only: no WebSocket command, no domain or infrastructure change. Everything comes
from the recorder history and the existing `cycles` and `slopes` commands.

## Clarifications

- Q: How does a tile show a sensor's history? → A: It opens the Home Assistant more-info
  dialog of the sensor (`hass-more-info` event), as any entity card does. The last preheat
  tile opens the prediction confidence, which measures it; the last cycle tile opens that
  cycle. No dialog of our own.
- Q: How does the card know it is on a phone? → A: By its own width (under 640 px, the width
  where the cycle table becomes a list). A narrow column on a desktop counts as a phone,
  which suits it. A new option `days_narrow` (default 1) sets that period; `days` (default
  3) stays the period otherwise, so existing cards keep their desktop period.
- Q: What do previous and next move by? → A: One period: one day in 24 h, three days in
  3 days. A navigated period covers whole calendar days in the user's time zone and ends
  on the day picked. Reaching today goes back to the live period (the last N days and the
  next hours), which a "Back to now" link also restores.
- Q: Which charts follow the period? → A: The timeline and the cycle list. The slopes chart
  aggregates every stored cycle by hour of day and has no period.
- Q: Click on a chart for full screen? → A: No: on a phone a tap reads the curves. A
  full-screen button sits next to the timeline and slopes titles. The view is a full-window
  dialog (not the Fullscreen API, which iOS limits), redrawn on resize and rotation.
- Q: What does the cycle list show by default? → A: The cycles overlapping the period shown.
  "Show all" lists every stored cycle. Without the timeline section, every stored cycle.
- Q: What does a click on an hour of the slopes chart list? → A: Every stored cycle learned
  under that hour (`contextual_hour`), whatever its date, used or not. The status filters
  (all, not used, older format, regulation) still apply. A second click on the same hour,
  or "Back to the period shown", clears it.

## Requirements

- **FR-001**: Each status tile backed by a sensor opens its more-info dialog.
- **FR-002**: The timeline period defaults to `days_narrow` on a card narrower than 640 px,
  else to `days`; the period buttons override it until the page is reloaded.
- **FR-003**: Hovering, or touching and sliding horizontally, over the timeline shows a
  cursor with the time, the room temperature, the setpoint and the cycle and anticipation
  under it; over the slopes chart, the hour, its slope and its cycles; over a cycle curve,
  the time, the temperature and the target.
- **FR-004**: The timeline has previous and next buttons, a date picker (bounded by the
  cycle retention and today) and a way back to the live period.
- **FR-005**: The timeline and the slopes chart open full screen.
- **FR-006**: The cycle list shows the cycles of the period shown by default.
- **FR-007**: A click on an hour of the slopes chart lists the cycles learned under it,
  every day, and highlights that hour.
- **FR-008**: New strings exist in English and French.

## Out of Scope

- Keeping the period picked across page reloads.
- A free start/end range picker: the period is 24 h, 3 days or 7 days ending on a day.
- Clicking a cycle band of the timeline to open it (a tap reads the curves on a phone).

## Success Criteria

- **SC-001**: The pure functions (calendar days across daylight saving, periods, navigation,
  readouts, scopes, pointer mapping) are covered by `tests/frontend/card-modules.test.mjs`.
- **SC-002**: `tests/frontend/screenshots.mjs` checks in a browser the more-info event, the
  readout, the scopes, the navigation, the hour filter, full screen and the phone period.
