# Architecture Overview

Intelligent Heating Pilot follows a Domain-Driven Design structure that keeps heating logic isolated from Home Assistant details.

## Layer Model

```text
custom_components/intelligent_heating_pilot/
├── domain/          Pure business logic
├── application/     Use cases and orchestration
└── infrastructure/  Home Assistant adapters and persistence
```

## Layer Responsibilities

### Domain

- Contains heating rules, calculations, and value objects.
- Must not import `homeassistant.*`.
- Communicates outward only through interfaces.

### Application

- Coordinates domain services and infrastructure adapters.
- Encodes use cases such as cycle lifecycle management and anticipation scheduling.
- Keeps orchestration separate from the underlying Home Assistant API surface.

### Infrastructure

- Adapts Home Assistant entities, services, and storage to domain interfaces.
- Must stay thin and avoid business decisions.

### Settings and the Central Configuration

- The domain `SettingsCatalog` declares every configurable setting (theme, shareable or device-only, default); `SettingsResolver` applies the rule *device value, else central value, else built-in default*. A key present in a device's data or options is an override; `None` is a valid override of an optional sensor.
- The central configuration is a config entry of the same domain (`entry_type: central`, fixed unique id). It creates no coordinator and no entity; it is created automatically with the first device and read through `ICentralConfigReader`.
- The options flows (`config_flow_themes.py`, `config_flow_overrides.py`) store each theme at once without reloading; "Apply" reloads the device, or, for the central entry, the devices that inherit a changed value.

## Main Runtime Flow

1. Infrastructure reads VTherm, scheduler, and environment state.
2. Application services orchestrate extraction, learning, and anticipation updates.
3. Domain services calculate heating slope, dead time, and start times.
4. Infrastructure publishes sensor state and triggers scheduler or climate actions.

## Actuation Principle

**The scheduler decides what happens, when, and whether it happens. IHP decides how early.**

At the anticipated start, IHP applies the next slot's own action (a preset or a temperature) to the climate entity. At the slot time the scheduler applies the same action, which changes nothing. IHP never preheats a slot its scheduler would not run.

Use cases ask one question of one port, `IPreheatActuator`: "start the preheat of this slot". Which integration answers is decided outside the domain:

| Scheduler | Owner found from | Actuation |
|-----------|------------------|-----------|
| HACS Scheduler | entity registry platform `scheduler` | delegated: IHP calls its `run_action` (it can evaluate conditions) |
| Climate Scheduler | platform `climate_scheduler` | direct: IHP applies the node's action to the climate |
| ha-chauffage *Next change* sensor | platform `chauffage` | direct: IHP applies the preset or temperature to the climate |
| Native `schedule.*` | entity domain | direct, only when the user opts in |
| Anything else | | computed only: nothing is sent, nothing fails |

Direct control records the climate's state once per slot, before the first command, and puts it back only if nobody else changed it meanwhile. The rules live in a pure domain service (`PreheatSessionPolicy`); `DirectPreheatActuator` composes ports and that policy, and every Home Assistant call stays in a thin adapter. Each command carries a context that has a parent, so that schedulers watching for manual changes do not take it for one.

## Deadline Sources

The next deadline IHP anticipates comes from one question on one port, `ISchedulerReader.get_next_timeslot`. `CombinedTimeslotReader` (application layer) answers it from two kinds of candidates: the schedulers' slots, and the **wake-up sources** an IHP lists in its options (entities holding a point in time). The earliest valid one wins; the scheduler's slot wins a tie. No consumer of the port knows that sources exist.

| Piece | Layer | Role |
|-------|-------|------|
| `WakeUpDeadlinePolicy` | domain service | Is a source's value a deadline: not unknown, not past, within the horizon |
| `WakeUpTargetPolicy` | domain service | The fixed target, or the schedule's (never lower than the slot in effect), with fallbacks |
| `IWakeUpSourceReader`, `IScheduleSlotLookup`, `IPresetTemperatureResolver` | domain ports | Read a source, read the schedule slots around a moment, tell a preset's temperature |
| `SchedulerKind.TIMESTAMP` | domain | A source's slots are routed to the direct actuator |
| `HAWakeUpSourceReader`, `HAScheduleSlotLookup` | infrastructure | Translate states and schedule attributes; no rule |

A source slot's identity is its entity and the local date of its deadline, not the time, so a snooze keeps the record and any claim made by someone else. A deadline that moves, or a closer one, is handed over (`IPreheatActuator.hand_over`) with no restore in between. An optional hold keeps the record after the deadline (`begin_hold`, `end_hold`) until a timer ends it, unless a scheduler slot comes first.

## Prediction Confidence

The confidence is measured, not derived from the slope (#301). Once per anticipation cycle the
orchestrator hands `TrackPreheatArrivalUseCase` what control and scheduling decided: the slot
IHP drives (`ControlPreheatingUseCase.get_driven_timeslot`, none for a compute-only
scheduler), the next slot and the room temperature. It needs no hook in the actuators:

- a newly driven slot starts an `ArrivalObservation`; each changed room temperature is a reading;
- a slot that is no longer next before its time, or IHP switched off, drops it (cancelled);
- a user change or a reported disturbance before arrival marks it left out;
- once the slot has passed and the room arrived, or 60 minutes after the slot, the pure
  `ArrivalMeasurementService` turns it into a `PreheatOutcome`.

`PredictionConfidenceService` derives the `PredictionConfidence` from the outcomes: each
arrival scores on an asymmetric bell (50 % at 30 minutes divided or multiplied by 1.25), the
side punished harder set by `ArrivalPriority` (comfort today: lateness; economy later:
earliness); the age-weighted mean score is scaled below five preheats. `IPreheatArrivalStore` keeps the
observation and the outcomes across restarts; the confidence travels in the existing
anticipation event, and the WebSocket `preheats` command returns the outcomes.

## Room Cooling

IHP learns how a room cools once its heater stopped (#332), from the history already read for the
heating cycles:

- `CoolingSegmentDetector` finds the periods without heating, in the dark, from what any climate
  records; `HAWindowHistoryReader` adds the window sensor of a Versatile Thermostat, when it exists;
- `ThermalModelService` fits two coefficients on them, a rate and a shape, and answers
  `predict_temperature` and `time_to_cool`, up to the longest duration learned;
- `LearnCoolingUseCase` keeps the segments and announces changes with the
  `intelligent_heating_pilot_cooling_updated` event, which the sensor listens to.

Nothing in the preheating uses the model yet. `scripts/replay_cooling.py` measures its accuracy on
an exported history, for Versatile Thermostats and as a standard climate would see it.

## Card and Read Model

The Lovelace card (#329) reads what a device learned through a WebSocket API and changes only
which cycles are learned from.

| Component | Layer | Role |
| --- | --- | --- |
| `learning_verdict`, `CycleLearningVerdict` | domain service | Why a cycle is or is not learned from; `is_learnable_cycle` delegates to it |
| `cycle_record_format` | domain service | A cycle without learning status was stored before 0.7.1, and what it misses |
| `cycle_exclusion_policy` | domain service | Marks the excluded cycles (`HeatingCycle.excluded`); an `outdated_format` exclusion lapses once the cycle is stored in the current format |
| `ICycleExclusionStorage` / `HACycleExclusionStorage` | domain port / infrastructure | Exclusions kept apart from the cycles, keyed by start time in UTC |
| `HeatingCycleLifecycleManager` | application | Applies exclusions to every cycle handed to learning; `relearn_from_stored_cycles()` |
| `LearningInsightsUseCase`, `ManageCycleExclusionsUseCase` | application | Read model of cycles, hourly slopes, preheat record; exclusion changes then relearning |
| `websocket_api`, `frontend_registration` | infrastructure | JSON translation of the use cases; card files served under the integration version |
| `frontend/` | card | Vanilla Web Components and ES modules, no build step, no third-party code |

Excluded cycles are marked, not dropped: an hour whose cycles are all excluded is *rejected*
and uses the global slope, like an hour whose cycles were all disturbed. When no stored cycle
is learnable, the learned dead time is forgotten and the configured one applies. Exclusions
of cycles outside the retention window are pruned at each cycle refresh.

## Cycle Detection Modes

`HeatingCycleService` draws cycles from control signals and measures them with threshold
rules read one reading at a time (first `+0.2 °C` ends the dead time, first plateau ends the
heating phase). A single outlier reading can decide the result. A second detection mode reads
the room, not the controller, except for the anchor (#351). Both implement
`IHeatingCycleService` and return `HeatingCycle` value objects, so they are interchangeable.

| Mode (`CycleDetectionMode`) | Implementation | How a cycle is found |
| --- | --- | --- |
| `thresholds` | `HeatingCycleService` | Control signals and threshold rules |
| `rise_fit` | `RiseCycleExtractionService` over `RiseIdentificationService` | A rise fitted as a whole, converted by `rise_to_cycle`; the cycle carries its `RiseFit` and `identification_verdict`. The mode IHP learns from until another is chosen (`DEFAULT_LEARNING_DETECTION_MODE`, #353) |

The stages of `rise_fit`:

| Component | Layer | Role |
| --- | --- | --- |
| `RiseSegmenter` | domain service | Anchors a rise on the start of a heating demand (setpoint step up, heating mode back on, heating resumed after 30 idle minutes far enough below the target) and follows it until the room holds its target, the demand is interrupted, the 6-hour horizon or the end of the data. A load shedding (VTherm `power` preset) of up to 15 minutes is bridged and recorded on the segment; a longer one ends the rise. A heating mode off of up to 15 minutes is bridged too but stays in the heating time, and heating back on after it is no anchor unless the target was raised meanwhile; a longer off ends the rise where it started. The end of a shedding anchors a setpoint step up only when the target is above the one it interrupted. A target lowered for less than 2 minutes is ignored. An interruption is measured when it ends as well as while it lasts |
| `rise_fit` | domain service | Resamples the rise every minute (last value held, bridged sheddings left out of the heating time) and fits a continuous piecewise-linear model: flat or falling first piece, ramp, optional plateau; hinges searched with prefix sums, variant chosen by BIC |
| `rise_learnability` | domain service | One verdict per rise: `disturbed`, `not_identifiable` (readings, RMSE, R², amplitude), `implausible_slope` (above 3 × the median learnable slope), else `learnable` |
| `warming_anomaly` | domain service | Records the fastest 15 minutes of each rise (`WarmingPeak`), then marks the cycles above median + 3.5 robust deviations (MAD) of the learnable, non-excluded cycles of the room (#310). Marked by `HeatingCycleLifecycleManager` over every stored cycle, after the user's exclusions; never stored. A cycle the user includes (`CycleExclusionReason.KEPT`) is learned from whatever its automatic verdict |
| `ICycleIdentifier` / `RiseIdentificationService` | domain port / domain service | The three stages above, producing `HeatingRise` value objects |
| `heating_state` | domain service | Reads mode, action and disturbance presets of a heating-state record, for both modes |

`learning_verdict` maps the verdict of a rise onto the learning verdicts the card shows
(`used`, `disturbed`, `not_identifiable`, `implausible_slope`, `abnormal_warming`).

`CompareCycleDetectionUseCase` runs every mode on one recorder read of a period (at most
14 days, read through `HeatingCycleLifecycleManager.read_history`, which shares the extraction
semaphore and `read_period_history` with the extraction queue). It returns the cycles of one
mode and a `DetectionSummary` per mode; the user's exclusions apply to the learning mode only.
Nothing is stored. The card calls it through the `cycles/detect` WebSocket command, and
`instances` lists the modes of each device.

The mode a device learns from is a learning choice, not a setting:
`SwitchableCycleDetector` (an `IHeatingCycleService`) delegates to the selected mode and is
what the lifecycle manager and the extraction queue hold. `ChooseLearningModeUseCase` restores
the choice at load from `ILearningModeStore` (`HALearningModeStorage`, its own store file, so a
learning reset keeps it) and, on `cycles/set_learning_mode`, saves it, selects it and relearns:
`reset_all_learning_data(keep_arrivals=True)` clears cycles, slopes and dead time but keeps
the measured arrivals and the exclusions. `ArrivalObservation` and `PreheatOutcome` carry the
`learning_mode` the preheat started under (stored outcomes without it read as the thresholds),
and `TrackPreheatArrivalUseCase.get_confidence_by_mode` scores each mode on its own preheats.
Stored cycles keep their `RiseFit` and `identification_verdict`.

## Key Concepts

- Global LHS: fallback heating slope computed across all valid cycles.
- Contextual LHS: hour-specific heating slope used when enough local history exists.
- Dead Time: startup lag excluded from the effective heating duration.
- Cycle Cache: persisted heating-cycle history used to avoid repeated recorder scans.
- Heating Rise: a rise of the room temperature anchored on a heating demand, whose dead time and slope are fitted on the whole rise (`rise_fit` detection mode, #351).

## Related Documentation

- [CACHE_SYSTEM.md](CACHE_SYSTEM.md)
- [../users/HOW_IT_WORKS.md](../users/HOW_IT_WORKS.md)
- [../contributors/CONTRIBUTING.md](../contributors/CONTRIBUTING.md)
- [../../.github/copilot-instructions.md](../../.github/copilot-instructions.md)
