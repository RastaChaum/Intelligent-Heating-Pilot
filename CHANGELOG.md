# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- **IHP learns from the rise fit by default** (#353) – A device for which no detection mode was ever chosen now learns from the *rise fit*, so one noisy reading or a coarse sensor no longer drops a preheat or shortens its dead time. Stored cycles are kept and age out of the retention period: nothing is forgotten on upgrade. To relearn from the recorder at once, call `reset_learning` (only the history the recorder still has is read). A device whose administrator chose a mode keeps it. **Safety Shutoff Grace Period**, **Minimum** and **Maximum Cycle Duration** and **Cycle Split Duration** apply to the *thresholds* mode only, which can still be chosen in the card.

### Added

- **Read past days again from the recorder** (#352) – New WebSocket command `cycles/reextract` (administrators only), for devices that already lost cycles to the bug below. It reads up to 14 finished days again, stores the cycles that were missing and learns from them at once. The cycles already stored are kept, even if the recorder has purged these days since. In the card, **Read these days again** does it for the period shown. See the [card guide](docs/users/CARD.md#reading-days-again).

### Fixed

- **Heating cycles are no longer lost when an extraction fails** (#352) – IHP remembers which days it has read and never reads them again. A day was marked as read even when its cycles could not be detected or saved, so an error that lasted a moment lost them for good, along with those of every other day read in the same batch. A day is now marked only once its cycles are saved, or once its history proves to be missing from the recorder. When a batch fails, its days are tried one by one, and those that still fail are read again by the daily refresh. Today is no longer marked before it is over, which could lose the evening's cycles after a restart. The log now names the device and the days concerned.
- **No more "Logging error" when the confidence is unknown** (#352) – The anticipated start time sensor failed to log its update when the event carried no confidence.

## [0.9.0] - 2026-12-20

### Added

- **A Lovelace card for each IHP device** (#329) – Add **Intelligent Heating Pilot** from the card picker, nothing else to install. It shows the status (next slot, anticipated start, slopes, confidence, dead time, last cycle), a timeline of the room temperature with the setpoint, slots, anticipations and detected cycles, the slope learned for each hour (rejected hours hatched, global slope as reference) and every stored cycle with its values and whether IHP learns from it, and why not. Open a cycle to see its curve and values, and **exclude it from learning**: the slopes and dead time are learned again at once, and the exclusion survives restarts, extractions and learning resets; it is forgotten with its cycle once older than the retention period. When no cycle is left to learn from, the dead time goes back to the **Initial Dead Time** setting, as the slopes go back to their default. Cycles stored before 0.7.1, which miss the disturbance, heating phase, dead time end temperature, late-preheat slot and plateau, are marked and **excluded in one action**. A **Reset learning** button calls the existing service after a confirmation. English and French, light and dark themes, phone width. See the [card guide](docs/users/CARD.md).
- **A prediction confidence that measures arrivals** (#301) – **Prediction Confidence** now says how close to their slot the preheats IHP drove got the room to its target. Each preheat scores on a bell curve of its arrival error, slightly stricter on lateness than on earliness (50 % at 24 minutes late or 37.5 minutes early, wider for a slow room), recent preheats weighing more. IHP follows the room sensor during each preheat it drives, notes when it first read within 0.1 °C of the target, and keeps watching up to an hour after a late slot, across restarts. A preheat cancelled before its slot records nothing; one during which a user changed the thermostat, or load shedding, safety mode or an open window happened, is left out. The sensor is **unknown** until a preheat is measured, scaled down below five, and gives `median_error_minutes`, `mean_error_minutes` (a systematic bias shows here), `mean_absolute_error_minutes`, `preheats_count` and more. The card shows the typical error and how early or late the last preheat arrived. See [Confidence Levels](docs/users/HOW_IT_WORKS.md#-confidence-levels).
- **Regulation cycles are hidden from the card** (#345) – A TPI thermostat holding the room a few tenths below its target heats in short pulses, and each one could show up in the card as a cycle where "the room never warmed up". A cycle that starts less than 0.5 °C below its target and never warms the room is now a **regulation** cycle: the card leaves it out of the cycle table, the timeline and the last cycle of the status, and lists it under a **Regulation (N)** filter. IHP learns exactly as before: these cycles were already left out. The `cycles` WebSocket command reports their reason as `regulation` and counts them in `summary.regulation`. See the [card guide](docs/users/CARD.md#heating-cycles).
- **Explore the history from the card** (#329) – Click a status tile to open its sensor's history, as on any entity card. Move the pointer over the timeline (or slide a finger on it) to read the time, room temperature, setpoint, cycle and anticipation under it; the slopes chart and a cycle's curve read the same way. Step to the previous or next period in one click, pick the last day shown in a calendar, or go back to now; the timeline and the slopes chart open full screen. The timeline shows 24 hours on a phone by default (new `days_narrow` option), 3 days otherwise. The cycle list shows the cycles of the period shown, **Show all** lists every one, and clicking an hour of the slopes chart lists every cycle learned under it, whatever its date. See the [card guide](docs/users/CARD.md).
- **A WebSocket API** (#329) – `intelligent_heating_pilot/instances`, `cycles`, `slopes` and `preheats` read what a device learned, for the card or your own dashboards; `cycles/set_excluded` and `cycles/exclude_outdated` change which cycles are learned from (administrators only).
- **Choose the cycle detection mode a device learns from** (#351) – In the comparison of the *Heating cycles* section, an administrator can choose **Learn from it** on another mode. After a confirmation, IHP forgets the stored cycles, learned slopes and dead time of the device and learns them again from the recorder history with that mode; the measured preheat arrivals and the cycle exclusions are kept. The choice survives restarts and learning resets. Each driven preheat now records the mode IHP learned from, and the comparison shows, per mode, how many preheats were driven, their prediction confidence and their typical arrival error, so the modes can be compared on what matters. Rise-fit cycles keep their fit and verdict when stored. New WebSocket command `cycles/set_learning_mode` (administrators only); `preheats` adds `confidence_by_mode`. Devices that never chose keep learning from the thresholds.
- **Compare cycle detection modes in the card, live from the recorder** (#351) – A new *rise fit* detection anchors each rise on the start of a heating demand (setpoint step up, heating back on after a window was closed, heating resumed after a long idle period), follows the room until it holds its target, and fits the dead time and the heating slope on the whole rise instead of reading them from one reading. A load shedding of up to 15 minutes is bridged and left out of the heating time; a longer one ends the rise as disturbed. One noisy reading or a sensor stepping by 0.2 °C no longer decides the result: on a preheat where one 19.2 °C reading made the current detection learn nothing, it finds a 61-minute dead time and a 0.33 °C/h slope. A rise is learnable only if the fit describes it well (RMSE ≤ 0.15 °C, R² ≥ 0.5, at least 0.2 °C gained), and a slope more than three times the median of the period is flagged as implausible. The *Heating cycles* section of the card switches between the learned cycles and the cycles each detection mode finds on the period shown, read live from the recorder, with a side-by-side summary (cycles detected, learnable, median slope and dead time) and the fit quality in the details of a cycle. New WebSocket command `cycles/detect`. **Learning is unchanged**: IHP still learns from the threshold mode.

### Changed

- **The slope-based confidence is gone** (#301) – It depended only on the slope and the humidity sensor: the default slope showed 90 % before anything was learned and a slow room stayed at 60 % for good. The `environmental_data_available` attribute of Prediction Confidence is removed with it. After the update the sensor is unknown until IHP has driven and measured a preheat; a learning reset starts it over. A scheduler IHP only computes for is not measured.

### Fixed

- **A slot reads the slope learned at its own local hour with ha-chauffage** (#365) – ha-chauffage's "Next change" sensor is a timestamp sensor, which Home Assistant states in UTC, and IHP read the slot on that clock while it files learned cycles under the home's local hours. Outside UTC, every slot looked up the hour before its own in winter (two hours before in summer): in Europe/Paris a 15:30 slot read 14:00, so **Contextual Learned Heating Slope** stayed unknown or showed another hour's value, and the anticipation used that slope or the global one. Every scheduler's slot time is now put on the home's clock before its hour is read. The slopes already learned were filed under the right hours: the slots read them as soon as the update is installed, with nothing to learn again. Thanks to @Sixmo28 for the report and its diagnosis.
- **IHP learns from thermostats other than Versatile Thermostat** (#367, #366) – A standard `climate` entity (Generic Thermostat, `xiaomi_miot`, Matter or Zigbee radiator valves) records its heating mode as its state, while IHP read it only from an `hvac_mode` attribute that Versatile Thermostat alone publishes. Its mode always read as off, so no heating cycle was ever found and the learned slopes and dead time stayed at their defaults. The mode is now taken from the state when the attribute is missing. The history IHP had already read for a device without any cycle is read again after the update, as after a learning reset (the last 7 days at once, then 7 more days each day): there is no need to run `reset_learning`. Thanks to @wyl2003 for finding the cause and contributing the fix.
- **An on-time preheat is no longer measured late** (#359) – The arrival of a driven preheat was measured on the smoothed temperature the anticipation reads (VTherm's `ema_temp`), which lags the room, and placed between two readings by interpolation. A living room whose sensor read 20.0 °C at 09:09 for a 09:15 slot was recorded 16 minutes late, still short of its target at the slot. The arrival is now read on the thermostat's measured temperature (`current_temperature`), at the first reading within 0.1 °C of the target: the same preheat is 5.5 minutes early. The anticipation keeps the smoothed temperature. Preheats measured before the update are kept as they were.
- **The rise fit no longer splits a preheat into many short cycles** (#351) – A central load shedding switches the heating off for a few minutes, again and again during a preheat, and each off ended the rise; heating back on started a new one, mid-rise, with no dead time and an inflated slope that could be learned. A heating mode off of up to 15 minutes is now bridged: the rise goes on and heating back on is not a new demand, unless the target was raised meanwhile. A target lowered for less than 2 minutes (a scheduler applying two slots in a row) no longer ends the rise either. A comfort slot applied during a load shedding now starts the rise when the shedding ends; before, only the end of that rise was found. An off or a shedding longer than 15 minutes ends the rise even when nothing was recorded while it lasted. Replayed on a week of 8 rooms: 107 cycles instead of 235, 5 shorter than 5 minutes instead of 99, 3 rises split instead of 26, no rise missed instead of 2.
- **A slow preheat longer than Maximum Cycle Duration is learned again** (#351) – A cycle longer than the setting was discarded as a whole: neither stored, learned nor shown in the card. A TPI thermostat often approaches its target at partial power, so a plain morning preheat lasts 2 to 4 hours, and the cycles lost were the slowest ones, those that teach IHP to start earlier. On one 8-room install over a week, the setting at 120 minutes discarded 24 cycles IHP would have learned from, against 43 it kept. A longer cycle is now cut at the setting: its dead time, heating phase and slope are measured within it, and it stays filed under the slot it was heating for. **Maximum Cycle Duration** now sets how much of a cycle is analysed; raise it only if a dead time alone can last longer.
- **The card of a new release candidate was not loaded** (#351) – Release candidates share the version of the release they prepare, and the card was served under a path holding only that version, with long cache headers: after installing a new candidate, the browser kept the previous card. The card path now also holds a fingerprint of the card files, so any change to the card loads in the browser after Home Assistant restarts.
- **A room heating faster than predicted gets its preheat postponed again** (#318) – A running preheat is postponed when its recalculated start is at least the *Preheating Revert Time Delta* after the current time. The start used to be compared with the previous recalculation. Each temperature change moves it by a few minutes only, so a running preheat was almost never postponed, however far ahead the room was. The start still includes the dead time, which heating pays again when it restarts. A room is therefore postponed only when it is ahead by more than its dead time, the margin and the threshold together, and a room with underfloor heating almost never is.

## [0.8.1] - 2026-11-30

### Added

- **ha-chauffage can be used as a scheduler** (#155) – Pick the *Next change* sensor of your thermostat like any scheduler. IHP recognises it by the integration that registered it, so a plain timestamp sensor remains a wake-up source. At the anticipated start it applies the change to the thermostat itself, a preset as a preset and a temperature as a temperature, with a context that has a parent so ha-chauffage creates no override. Only changes in `heat` mode are anticipated, an `unknown` sensor means no slot, and a moved or removed change cancels the preheat. See the Configuration guide.

### Fixed

- **A preheat in progress keeps going after a Home Assistant restart** (#155) – When Home Assistant starts, a scheduler can set the thermostat back to its current slot after IHP has picked up its preheat: ha-chauffage does once the thermostat is ready. IHP reported the preheat as resumed but left the thermostat on the earlier slot, so the room was late. For 10 minutes after it picks up a preheat, IHP now applies it again when the thermostat goes back to the state it had before the preheat. A change made by a user from Home Assistant, or to any other preset or temperature, is still left alone.
- **Learning sensors keep updating after a device reload** (#320) – After a device was reloaded (by "Apply" in its options, or for every device when a central setting changed), the learned slope and dead time sensors stopped changing until Home Assistant restarted. The learning itself went on, but reached the unloaded device instead of the reloaded one. Learning settings changed in the options also only applied at the next restart. Each reload now starts its learning afresh, and the sensors follow the daily refresh again.
- **Clearer help when heating starts too early** – The troubleshooting guide shows how to check the start against the learned slope and dead time, and what to do when they are off.
- **Help when learned values stop changing** – The troubleshooting guide lists why IHP keeps none of a room's cycles, and how to check each cause. The causes are preheats longer than Maximum Cycle Duration, a room that barely warms because the thermostat's TPI coefficients (often learned by VTherm's auto-TPI) send too little power, and load shedding during the preheats.

## [0.8.0] - 2026-11-22

This release lets IHP drive the heating itself on every scheduler, preheat for a phone alarm or any date-time entity, and work with any `climate` entity. The device options become a menu of themes, and a central configuration holds the settings your devices share. Existing devices keep every value they hold: nothing to migrate.

### ⚠️ Before upgrading

- **Home Assistant 2026.2 or later is required.** The **Inherited / Custom** toggles of the device settings use a Home Assistant form field that older releases cannot show. HACS no longer offers this version to older installations. (#302)

### Added

- **A central configuration inherited by every device** (#302) – A **Central configuration** entry, created automatically with your first device, holds the values shared by your devices: the outdoor temperature, outdoor humidity and cloud coverage sensors, learning and cycle detection settings, safety grace period, recalculation tolerance and the native schedule keys. A device follows the central value unless it has its own. In each theme of a device, every shared setting has an **Inherited / Custom** toggle: **Inherited** shows the value the device gets, which cannot be edited there; **Custom** shows the usual field, to give the device its own value (an environment sensor can be left empty to use no sensor); switching back to **Inherited** drops it. A new device asks only for its name, thermostat and schedulers. **Apply the saved changes** on the central configuration reloads, once, only the devices that inherit a changed value. Existing devices keep every value they hold; the thermostat, schedulers, wake-up sources, indoor humidity sensor and **Drive Native Schedules** are never inherited. See the Configuration guide.
- **Wake-up sources: preheat for your phone's next alarm or any date-time entity** (#66, #63) – Add an entity holding a point in time (a timestamp sensor such as the next alarm, a `datetime` entity, an `input_datetime` with date and time) to a device, and IHP preheats so that the room reaches the target at that time, with the heating speed it learned. It applies the target to the thermostat itself, so no scheduler is needed. The earliest valid deadline among your schedulers and sources wins; times in the past, unknown, or beyond a horizon (24 hours by default) are ignored. The target is a fixed preset or temperature, or taken from the schedule: the slot that follows the wake-up time, never lower than the slot already in effect, with your fixed target as fallback. An optional hold puts the thermostat back in its earlier state after the wake-up time, unless you changed it or a schedule slot took over. A snooze (under the revert time delta) or a closer alarm no longer flaps the thermostat, a removed alarm puts it back, and a change you made by hand is never overridden. Manage sources from the device's **Configure** screen. IHP cannot stop a scheduler: to keep a room cold for a late alarm, disable the schedule that day or use only a wake-up source. See the Configuration guide.
- **IHP now starts the heating itself for Climate Scheduler and, on request, native `schedule.*` helpers** (#249, #232) – At the anticipated start, IHP applies the next slot's own action to the thermostat: a preset as a preset, a temperature as a temperature. The scheduler decides what happens and when, IHP only decides how early; at the slot time the scheduler applies the same action, which changes nothing. IHP records the thermostat's state before it acts and puts it back if the preheat is cancelled, unless someone else changed it meanwhile; the record survives a restart. For native schedules, turn on **Drive Native Schedules**: the preset or temperature of each block comes from its data (keys configurable, fallback preset `comfort`). Each room keeps its own anticipation, so one schedule can preheat several thermostats at different times.
- **Any `climate` entity can be preheated, with Versatile Thermostat as the recommended but optional target** (#252) – The thermostat selectors offer every `climate` entity. Versatile Thermostat capabilities (published preset temperatures, load shedding awareness) are detected and used when present. For a climate that lists its presets without their temperatures, the device's **Configure** form has a new **Map presets to temperatures** step, so slots that set a preset, and native schedule blocks, are anticipated with the temperature you gave; an unmapped preset is logged once and no longer silently falls back. A climate that never publishes `hvac_action` is preheated but cannot be learned from: one warning replaces an error per extraction period. Existing devices are unchanged and need no migration. See the Configuration guide.

### Changed

- **Shorter texts at the top of the setup and settings screens** (#302) – The forms speak for themselves: the long explanations above them are gone, and the help under each field is unchanged.
- **The device options are now a menu of themes, and saving no longer reloads the device** (#302) – The single long options form is replaced by a menu: thermostat and schedulers, native schedules, wake-up sources, environment sensors, learning, cycle detection and anticipation behaviour. Each group is saved as soon as you submit it, and closing the dialog loses nothing. The device keeps running with the settings it was loaded with until you choose **Apply the saved changes**, which is listed on the menu only while something is saved and not applied; it reloads the device once. A restart applies saved settings too. Stored values are unchanged.
- **A moved or removed slot now cancels the preheat in progress, for every scheduler** (#249) – A preheat was kept as long as its scheduler stayed enabled, even if the slot it was heating for had been moved or deleted. It is now kept only while that slot is still its scheduler's next one, so the thermostat is put back. The earlier fix for a comfort/eco flap between two schedulers (#64) is preserved.
- **Native schedules are anticipated while another block is running** (#249) – IHP now reads the helper's blocks (Home Assistant 2025.3 or later; before that it reads the next event as before, with one warning). The next block start is known whatever the schedule's state, so a block that starts right when the running one ends is anticipated, and the anticipation sensors show the next slot during a running block, where they used to show nothing. With several schedulers this can change which one is the earliest.
- **A switch IHP cannot attribute to an integration is no longer sent `scheduler.run_action`** (#249) – IHP tells HACS Scheduler and Climate Scheduler apart through the entity registry. A switch with no registry entry is only computed, and a warning names it once.
- **Versatile Thermostat is optional again.** Version 0.7.2 declared it as a required dependency. Now, when it is installed Home Assistant loads it before IHP, and without it IHP still loads and preheats any other `climate` entity. (#252, #280)

### Fixed

- **Climate Scheduler switches no longer raise `ServiceNotFound`** (#249) – They imitate HACS Scheduler's attributes, so IHP sent them `scheduler.run_action` on every start attempt. IHP now identifies a scheduler by the integration that registered it.
- **No more warnings about a missing room temperature while a thermostat finishes starting** (#300) – After a restart, a thermostat whose underlying sensors are still being restored has no room temperature for a few seconds. That is normal: it is now logged at debug level until the thermostat has published a first valid temperature, and IHP warns only if the temperature disappears afterwards.

### Maintenance

- **Release candidates are checked in a real Home Assistant before they are published** (#296) – IHP, Versatile Thermostat, HACS Scheduler, Climate Scheduler and Home Assistant's `generic_thermostat` run in a container: every integration must load, each room must reach the slot's preset before the slot starts, and everything must load again after a restart.
- Development dependency update (ruff).

## [0.7.2] - 2026-11-14

### Changed

- **Versatile Thermostat is now a declared dependency.** IHP already only worked with it; without it installed, Home Assistant now refuses to load IHP and says why in the log. (#280)

### Fixed

- **Misleading `-dev` pre-release** – After each release, the next merge into `integration` published a `vX.Y.Z-dev` pre-release named after the version just released, although it contained newer code, and HACS offered it to users who enable beta versions. The release candidates already cover testing, so the `-dev` pre-release is no longer published.
- **Needless recalculations on outdoor temperature changes** (#227) – Each outdoor temperature change of 1 °C or more reran the anticipation of every device using that source, although the prediction does not use the outdoor temperature. These changes, including the `temperature` attribute of a weather entity that also feeds humidity or cloud coverage, no longer trigger a recalculation. The outdoor temperature is still recorded with each heating cycle.
- **A preheat starting before midnight did nothing for an after-midnight slot of a schedule that does not run every day** (#250) – HACS Scheduler's `run_action` looks for the slot on the day it is called. On Sunday 23:00, the Monday 05:00 slot of a Mon–Fri schedule was not found: nothing heated, and IHP wrongly treated the scheduler as blocked by its conditions and fell back to another scheduler. IHP now retries the same scheduler at 00:01 on the slot's day, and falls back only if that retry has no effect either. The preheat starts later than anticipated, but it starts. Schedules that run every day are not affected.
- **A restart no longer fills the log with warnings about missing thermostats.** IHP now loads after Versatile Thermostat and waits for Home Assistant to finish starting before calculating. (#280)
- **`reset_learning` could be undone by a refresh running at the same time.** When a refresh had just dropped cycles older than the retention window, it could write the old heating slope and dead time back right after the reset. The reset now waits for that refresh to finish, and a refresh started during the reset waits for it. (#225)

## [0.7.1] - 2026-11-06

This release makes learning match how each room really heats, slow underfloor heating included, and makes preheating hold up when a scheduler is blocked, the recorder is slow or the room sensor is noisy.

### ⚠️ After upgrading

- **Call the `reset_learning` service once per device.** Heating cycles learned by earlier versions keep their former measurement until they are relearned. Learning restarts right away from the Home Assistant recorder history.
- **Keep the *Next Schedule Time* sensor recorded.** IHP now reads its history to know which slot a late preheat was aimed at.
- **Underfloor heating:** if your preheats last more than 5 hours, raise **Maximum Cycle Duration** so those cycles are learned.

### Learning that matches how your room really heats

- **More accurate dead time and heating slope.** The dead time is measured from where heating really starts, and the slope only counts the heating that follows it, so it is no longer overestimated. Preheating may start a few minutes earlier than before. (#245)
- **Slow heating systems are learned too.** Underfloor heating and other slow systems were learned only on their fastest mornings, or not at all. Any cycle is now learned however slow, unless Versatile Thermostat reported load shedding or safety mode, or the room never warmed up. (#255)
- **A thermostat that settles just below its target no longer drags the slope down.** The slope is measured up to the first plateau, so preheats stop drifting earlier and earlier. (#267)
- **A short window opening or load shedding no longer breaks a preheat into pieces.** An interruption shorter than the **Safety Shutoff Grace Period** (10 minutes by default) is bridged, and the preheat is learned as one cycle. (#260)
- **Each slot learns from the preheats aimed at it.** A preheat reaching its target just before its slot, or late after it, now counts for that slot, so a slot that keeps starting late learns that it is late. (#214, #254)
- **Your Initial Dead Time setting is respected.** It is no longer stored as if it had been learned, so changing it later takes effect. (#224)
- **Learning history is no longer lost** when the recorder is slow or Home Assistant restarts during an extraction: missed days are read again at the next daily refresh. (#187)

### Preheating starts at the right time

- **A jittery room sensor no longer moves the start back and forth.** IHP predicts from the temperature smoothed by Versatile Thermostat (`ema_temp`) when it is available. (#258)
- **A clear sky no longer delays winter morning preheats.** The weather adjustment now applies to the heating phase only, and solar gain only counts between sunrise and sunset. (#257)

### Schedulers

- **Several HACS Schedulers work together.** When the earliest one is blocked by its own conditions (e.g. a vacation condition), IHP falls back to the next one in the same cycle, and lists them on the anticipation sensor when all of them are blocked. (#64)
- **A scheduler that started the preheat is no longer reported as blocked.** IHP waits for the thermostat to apply the slot before drawing conclusions. (#256)

### Setup and options

- **Every setting has a label and help text**, in English and French. The services are translated, and submitting without a thermostat shows a real message. (#193)
- **Setting up, changing and removing a device is more robust.** A removed or renamed scheduler no longer blocks saving the options: it is listed as *(not found)*. A thermostat can be driven by one IHP device only, and two devices may share a name. A device reloaded or removed while Home Assistant starts no longer runs its first update afterwards, and a failed removal no longer freezes its sensors. The services stay available when no device is set up and return a clear error for a device that is not loaded. (#192)
- **Home Assistant 2024.11 or later is now declared as the minimum version.** IHP already needed it; HACS no longer offers it to older installations, where it failed to load or to open its options.

### New

- **French README.** `README.fr.md` is shown to French-speaking visitors of the [Versatile Thermostat plugin registry](https://www.versatile-thermostat.org/en/plugins/). (#242)

### Documentation

- The user guides now describe which schedulers and scheduler actions IHP supports, how prediction confidence is really computed, and the actual settings, sensors and service parameters.

### Maintenance

- Type-checking cleanup and removal of dead code. No behavior change. (#203, #218)
- Release tooling: the release gates, RC workflows and helper scripts are fixed, every GitHub Action is pinned to a commit SHA, and the CHANGELOG PR opened after a release passes its checks again (the 0.7.0 entry below was never promoted on `integration` because of it). (#195, #196, #197, #198, #202)
- Version bumped to 0.7.1.
- The pull request template is now in English only.

## [0.7.0] - 2026-10-26

> **After upgrading, call the `reset_learning` service once per device.** Data learned by earlier versions is skewed and would keep distorting preheating. Learning restarts right away from the Home Assistant recorder history.

### Fixed
- **More accurate preheating** (#179, #183, #184, #185, #223) – Heating cycles are dated and measured correctly, each scheduled slot uses the slope learned for its own hour, and cycles that barely heated (safety mode, load shedding) are ignored. Preheating no longer starts hours too early or too late.
- **Learning changes apply without a restart** (#181) – `reset_learning` relearns from history immediately, and sensors show new values as soon as they are learned.
- **No more comfort/eco flapping before a slot** (#182) – A started preheat is kept until its slot, unless the slot is removed or moved.
- **Schedulers** (#188, #189) – Native `schedule.*` entities now get an anticipated start based on the VTherm comfort preset (IHP does not start the heating for them: use HACS Scheduler or an automation on the sensor), and one misconfigured HACS scheduler no longer blocks preheating for the others.
- **Sensors stay up to date** (#191, #226) – Attributes and prediction confidence refresh correctly, the contextual slope sensor shows *unknown* for hours not learned yet, and the device is no longer renamed.
- **Settings and services** (#186) – Changing the retention period no longer resets the device configuration, and services called during startup return a clear error.

### Added
- **Outdoor temperature** (#180, #190) – A sensor or a `weather.*` entity can be configured and is recorded with each heating cycle, for a future weather-aware adjustment. The fixed outdoor correction, which counted the cold twice, is removed.

### Maintenance
- CI and release tooling hardening (#194, #199).

## [0.6.4] - 2026-10-24

### Added
- **Integration icon in Home Assistant 2026.3+** – Brand images are now shipped in the integration's `brand/` folder, where Home Assistant 2026.3 and later loads the icon of custom integrations (contributed by frenck).

### Changed
- **Development dependency updates** – Consolidated the pending Dependabot updates: pytest-bdd 8.1, pre-commit 4.7, ruff 0.17, bandit 1.9.4, pip 26.2, setuptools 84.2 and `actions/setup-python` v7. mypy stays on 1.x because mypy 2 forces a Home Assistant downgrade.
- **Security dependency updates** – `idna` 3.20 and `urllib3` 2.8.0 (development environment only).

### Fixed
- **Next timeslot not anticipated after a preheat** (#156) – The "preheating active" flag was only cleared when compared against the *next* timeslot, so a completed preheat could block anticipation of the following slot. A preheat is now marked complete as soon as its own target time has passed, without sending any command to the scheduler.
- **Anticipation timer surviving unload/reload** (#156) – Changing options or unloading the integration left the pending anticipation timer registered in Home Assistant, which could trigger the scheduler for a removed instance. The timer is now cancelled during cleanup (the thermostat setpoint is left untouched).
- **Indoor temperature used as outdoor temperature** (#158) – Without an outdoor temperature sensor (which cannot be configured yet), IHP substituted the indoor temperature and applied the outdoor correction `1 + (20 - indoor) × 0.05`, lengthening every anticipation by about 10–20%. The outdoor correction is now skipped when no outdoor temperature is available. Side effect: the confidence level no longer gets the +0.05 bonus for an outdoor sensor that does not exist.
- **Broken test environment** – Restored the `pycares<5` pin. pycares 5 is incompatible with the `aiodns` version required by Home Assistant and prevented the test suite from starting.
- **PR checks ignoring test failures** – The Code Quality workflow no longer swallows pytest failures (the job now fails and the PR comment reports the failing tests), and the Feature/Fix PR test comment reports the real test outcome instead of always claiming success. Dependabot PRs now skip the branch-naming and CHANGELOG checks, as well as the PR comments their read-only token cannot post, while still running the tests.
- **PR checks failing on fork PRs** – Pull requests opened from forks get a read-only token, so the PR comment steps failed with `Resource not accessible by integration` and turned the Code Quality and Feature/Fix PR checks red even when tests passed. Comment steps are now skipped for fork PRs; the checks report the real lint/test outcome.
- **Release workflows corrupting the CHANGELOG** – The `[Unreleased]` header pattern was not anchored to the start of the line, so the release promotion stamped the version inside a 0.6.3 entry that quoted the header, and release-note extraction could pick up text from older sections. All workflows and helper scripts now only match the header on its own line. The damaged 0.6.3 entry is repaired.
- **Lint cleanup** – Applied ruff 0.17 fixes across the codebase (`datetime.UTC`, `TimeoutError`, `collections.abc` imports, explicit `zip(strict=True)`). No behavior change.

## [0.6.3] - 2026-04-04

### Changed
- **Migration from agent workflow to speckit workflow** – Agents now follow the speckit workflow for feature development, replacing the legacy role-based agent workflow
- **CI/CD Workflow fixes** – Fixed code quality workflow to properly handle exit codes from linting and test tools
  - Use `set +e`/`set -e` to safely capture exit codes from mypy, pylint and pytest
  - Fixed pylint exit code capture and coverage percentage extraction in `code-quality.yml`
- **CI/CD Enforcement Gaps** – Converted previously warn-only workflow checks into hard-failing guards to prevent accidental incomplete releases.
  - Feature/fix PRs now fail immediately when the `[Unreleased]` section of CHANGELOG.md has not been updated (two-pass diff against `origin/integration`)
  - Integration → main PRs are blocked when the source branch is not `integration` or when no validated RC pre-release (`vX.Y.Z-rcN`) exists for the current version
  - The release promotion workflow now fails fast when no matching RC pre-release is found before attempting to create a final release

### Fixed
- **Reset Learning Service** – Fixed the `intelligent_heating_pilot.reset_learning` service which was crashing with a `TypeError` when triggered from Developer Tools or automations. The service now also accepts an `entity_id` parameter so users with multiple IHP devices can choose which device's learning data to reset, consistent with the `calculate_anticipated_start_time` service.
- **Integration PR CHANGELOG check** – Fixed the `awk` range pattern in `integration-pr.yml` that caused the `[Unreleased]` section extraction to terminate immediately because the `[Unreleased]` header matched both the start and end selectors. Now uses a flag-based approach with `^## \[[0-9]` as the end guard.
- **Integration PR RC detection** – Fixed the RC pre-release check to find any RC newer than the current main release, rather than filtering by the version in `manifest.json`. This correctly handles the case where the RC is tagged with the *next* version (e.g. `v0.6.3-rc2`) while `manifest.json` on `integration` still reports the *current* version (`0.6.2`). Updated `scripts/test-rc-check.sh` with five scenarios covering the new version-agnostic logic.

## [0.6.2] - 2026-03-25

### Added
- **Native Home Assistant Schedule Support** ([#122](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/122)) – IHP can now use native `schedule.*` entities (from the Home Assistant Scheduler integration) directly as schedulers, in addition to the existing `switch.*` scheduler entities.
  - `schedule.*` entities are automatically discovered and listed in the scheduler selector
  - Native schedule entities are always treated as enabled (no on/off state check needed)
  - Target temperature is read from the active VTherm climate entity when using a native schedule
  - Next event time is derived from `next_trigger` / `next_event` attributes of the schedule entity
- **Configurable Preheating Revert Time Delta** – Added a new integration option to control when active preheating can be canceled and rescheduled during anticipation recalculation.
  - New option: `anticipation_recalc_tolerance_minutes` (default: 15, range: 1–60)
  - Exposed in both initial setup and options flow
  - Prevents spurious preheating cancellations caused by minor recalculation jitter

### Changed
- **CI/CD Workflow overhaul** – Eliminated duplicate quality checks, standardized Poetry install, and corrected branch naming convention
  - Quality checks no longer run twice when a PR is open on a feature branch
  - Branch naming validation now enforces the documented `feature/issue-XXX` slash format
  - All workflows now use `snok/install-poetry@v1` with dependency caching for faster runs
  - RC pre-release detection uses the GitHub Releases API instead of git tags (ground truth)
  - Fixed `-beta` vs `-rcN` inconsistency: integration PR check and release promotion now correctly target RC releases
  - RC release notes are generated on-the-fly — no `GITHUB_RELEASE_*.md` files committed to the repository
  - New workflow: GitHub pre-release (dev or RC) is automatically created and updated on every merge to `integration`, keeping it in sync with the CHANGELOG `[Unreleased]` section
- **Agent workflow documentation** – All agent files and workflow docs now explicitly require feature branches to be created from `integration`, not `main`

### Fixed
- **Dead Time Startup Hydration** ([#124](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/124)) – Fixed an issue where IHP would fall back to the configured default dead time (0 s) right after a Home Assistant restart, before any heating cycles had been extracted from the Recorder.
  - When `auto_learning` is enabled and no cycles are available yet, the use case now falls back to the last persisted learned dead time from storage
  - Dead time learned from actual cycles always takes precedence; configured default is only used when both cycle data and stored value are unavailable
- **Prevent Anticipation Revert Loop** ([#121](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/121)) – Fixed a loop where IHP would repeatedly cancel and reschedule preheating when the predicted LHS (Learning Heating Slope) was unchanged between recalculations.
  - Preheating is now only reverted when the anticipated start time has actually shifted by more than the configured tolerance
- **Config Flow Scheduler Discovery** – Fixed a runtime crash in the scheduler entity selector caused by passing a list of domains to `async_all()`, which only accepts a single domain string or no argument.
  - Both the initial setup flow and options flow now call `async_all()` without arguments and filter by domain in Python

## [0.6.1] - 2026-03-16

### Fixed
- **Dead Time Thresholds for Floor Heating** – Corrected two default parameters in `_calculate_dead_time_cycle()` that caused all dead time measurements to be silently discarded on floor heating systems:
  - `temp_change_threshold`: `0.1°C` → `0.2°C` to avoid false positives from sensor noise
  - `max_dead_time_minutes`: `60 min` → `180 min` to correctly capture cold-start delays inherent to floor heating (realistic range: 60–120 min)
  - Systems affected were falling back to the configured default dead time on every cycle instead of learning from historical data

## [0.6.0] - 2026-03-13

### Added
- **Dead Time Learning** ([#62](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/62)) – Enhanced prediction accuracy with automatic dead time calculation
  - Formula now includes dead time constant: `time_needed = dead_time + (temperature_delta / learned_slope) * 60`
  - Dead time is automatically learned from historical heating cycles
  - New sensor `sensor.intelligent_heating_pilot_<device>_dead_time` shows the learned dead time in seconds
- **Zero-Retention Mode for Learning History** – New configuration option to disable LHS (Learning Heating Slope) data retention
  - Set `lhs_retention_days=0` to disable historical data storage (useful for testing or minimal deployments)
  - When disabled, system uses default LHS value (2.0°C/h) without attempting to persist or retrieve learning data
  - No storage overhead when retention is disabled
- **Integration Logo** ([#68](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/68)) – Added official logo icons (`icon.png` / `icon@2x.png`) for the Home Assistant integrations page

### Changed
- **Contextual LHS Lazy Loading at Startup** ([#103](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/103)) – Refactored `LhsLifecycleManager` to use lazy loading for contextual LHS, reducing startup I/O and memory overhead
  - At startup, only the current hour's contextual LHS is loaded (instead of all 24 hours)
  - Other hours are loaded on-demand via `get_contextual_lhs()` or `ensure_contextual_lhs_populated()` when first requested
  - Replaced `calculate_all_contextual_lhs()` with `calculate_contextual_lhs_for_hour()` for per-hour on-demand computation
  - Bulk updates (`on_retention_change()`, `on_24h_timer()`) still recalculate and cache all 24 hours as before
- **Coordinator Architecture Refactoring** – Improved code organization and DDD compliance
  - Extracted `IntelligentHeatingPilotCoordinator` from `__init__.py` into dedicated `coordinator.py` module for better maintainability
  - Consolidated `_as_bool()` utility function into `utils/config_helpers.py` to eliminate code duplication
  - Added explicit type annotations for better IDE support and type safety
  - Improved separation of concerns between domain, infrastructure, and application layers
- **Timer-Based Anticipation Triggering** ([#84](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/84), [#70](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/70)) – Improved the reliability of the preheating system by replacing event-driven triggering with timer-based triggering, ensuring IHP always wakes up at the anticipated time even when no sensor events occur in the window between calculation and target time.

### Fixed
- **Home Assistant Recorder Saturation** – Fixed HA restarts triggered by the supervisor when multiple IHP devices were configured with high retention periods (e.g. 30 days)
  - Extraction tasks now cover configurable periods (default: 7 days) instead of a single day, reducing the number of Recorder queries by up to 7×
  - Added a 10-second pause between extraction tasks to let the Recorder breathe and prevent query queue overflow
  - Eliminated redundant SQL queries caused by fetching each historical data key separately: all keys are now retrieved in a single `get_significant_states` call per entity per period
- **Fixed Configuration Values Being Ignored When Falsy** ([#91](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/91), [#85](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/85)) – Configuration values like `0` (false/disabled) are now properly read and applied
  - `lhs_retention_days=0`, `cycle_split_duration_minutes=0`, `auto_learning=False` now correctly persist and are respected by the system
  - Parameters `cycle_split_duration_minutes`, `min_cycle_duration_minutes`, `max_cycle_duration_minutes` are now properly read from config options instead of always using defaults
  - `ihp_enabled=False` is now correctly persisted across Home Assistant restarts — the IHP Enable/Disable Switch state is reliably restored after a restart
  - Centralized boolean parsing ensures consistent handling of stringified config values across the integration
- **No-scheduler KeyError spam** ([#81](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/81))
  - Fixed `KeyError: 'anticipated_start_time'` when IHP runs without a scheduler configured
  - Event bridge now distinguishes between clear-values signals and full data payloads
  - Users without scheduler configuration no longer see repeated errors; sensors stay `unknown` as expected
- **IHP Enable/Disable Switch State Ignored in Event-Driven Updates** ([#90](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/90)) – Fixed a race condition in `HAEventBridge` where event-driven recalculations (triggered by entity state changes) did not pass the `ihp_enabled` parameter, causing it to default to `True`
  - When IHP was disabled via the switch, preheating was still triggered by sensor events
  - `HAEventBridge` now always passes the current enabled state from the coordinator when recalculating
- **Startup Performance Improvements** – Optimizations to prevent HA watchdog timeout and reduce startup memory consumption
  - Async incremental recorder loading prevents blocking HA startup
  - FIFO RecorderAccessQueue serializes recorder access across multiple IHP instances to prevent OOM at startup
  - Smart event filtering eliminates log flood and unnecessary HA state writes
  - Contextual LHS lazy loading (see "Changed" section) further reduces I/O overhead

## [0.5.0] - 2026-01-25

### Added
- **IHP Enable/Disable Switch** ([#77](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/77)) – New domain entity to toggle IHP preheating on/off per device while preserving learned data
  - Switch entity `switch.intelligent_heating_pilot_<device>_enable_preheating` for each configured IHP device
  - Full domain layer support with DDD-compliant abstraction
  - Comprehensive unit tests for switch functionality
  - Documented in user guides
- **Optional Scheduler Support** ([#75](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/75)) – Schedulers now optional; new service for dynamic calculations without scheduler binding
  - New service `calculate_anticipated_start_time` for on-demand calculations with custom parameters
  - Service accepts input parameters: `target_temperature`, `current_temperature`, `outdoor_temperature` (optional)
  - Service returns `anticipated_start_time` and `heating_slope_used` for transparency
  - Enables integration with other heating automation systems beyond Scheduler
- **RC workflow suite** – New GitHub Actions for release candidates (prepare, increment, promote) plus CLI helper `scripts/rc-helper.sh` and documentation to manage RC cycles safely in production.

### Changed
- **Release automation cleanup** – Legacy pre-release/release workflows removed in favor of the RC-based pipeline to avoid duplicate runs and align production releases with validated RCs.
- **Documentation maintenance** – Updated README badges and version, aligned docs index, and referenced open issues [#20](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/20) and [#66](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/66) for tracking.


## [0.4.4] - 2026-01-14

### Fixed
- **Config Flow Consistency** - Fixed inconsistent behavior between add and modify device forms
  - Add device form now uses entity selectors with search functionality (same as modify form)
  - Entity search/autocomplete works in both add and modify forms
  - Optional entities (humidity sensors, cloud cover) are properly saved during device creation
  - Optional entities can now be cleared and stay cleared (no longer reappear after removal)
  - Consistent user experience between adding and modifying IHP devices
- **Integration Failed to Start** ([#67](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/67))
  - Fixed `TypeError: '>' not supported between instances of 'NoneType' and 'int'` when `cycle_split_duration_minutes` is not configured
  - Integration now properly handles cases where cycle split duration is not set
  - Ensures compatibility with Home Assistant 2026.1.0 beta
- **Optional Fields Persistence in Options Flow** ([#54](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/54), [#65](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/65))
  - Fixed inability to clear optional entity fields (indoor humidity, outdoor humidity, cloud cover) in configuration UI
  - Optional fields now use `suggested_value` pattern to allow proper clearing
  - Implemented explicit `None` value for deleted optional fields to override data from initial creation
  - Added validation for required fields (VTherm and Schedulers) with clear error messages
  - Improved options merging to handle cleared values correctly

### Changed
- **Logging Improvements** ([#59](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/59))
  - Method entry/exit logging moved to DEBUG level for cleaner INFO logs
  - INFO level now reserved for state changes and important events
  - Device logs now include friendly names instead of entity IDs for better readability
  - Improved log structure for easier troubleshooting

## [0.4.3] - 2025-12-23

### Added
- **Configurable Heating Cycle Detection Parameters** - New UI configuration options to fine-tune cycle detection and Learning Heating Slope (LHS) calculation for different heating systems
  - **Temperature Detection Threshold** (default: 0.2°C): Sensitivity for cycle start/end detection. Lower values increase detection sensitivity for heating systems with subtle temperature changes
  - **Cycle Split Duration** (default: None/disabled): Optional splitting of long heating cycles into sub-cycles for ML training data augmentation
  - **Minimum Cycle Duration** (default: 5 min): Filters out short micro-cycles caused by heating system switching noise
  - **Maximum Cycle Duration** (default: 300 min / 5h): Filters out abnormally long cycles that may indicate sensor malfunctions or system errors
  - All parameters configurable via integration UI (both initial setup and options flow)
  - Full English and French translations
  - Backward compatible with sensible defaults

### Changed
- **HeatingCycleService** now accepts configuration parameters instead of using hardcoded values, enabling per-installation customization
- **REST API** for cycle extraction now uses configured parameters from the coordinator instead of hardcoded defaults
- **Documentation Updates**:
  - Updated CONFIGURATION.md with new advanced configuration section for cycle detection parameters
  - Updated USER_GUIDE.md with guidance on tuning parameters for different heating systems
  - Improved consistency across all user-facing documentation

### Fixed
- Heating cycle detection now adaptable to different heating system characteristics (intermittent heating, micro-cutoffs, etc.)
- **Cycle Split Duration** parameter now uses 0 as default value to indicate "disabled" (instead of leaving field empty which caused validation errors)

## [0.4.2] - 2025-12-19

### Added
- **Incremental Cycle Cache for LHS Calculation** - New cache system to store heating cycles incrementally, drastically reducing Home Assistant recorder queries and enabling longer retention periods than HA's native history
  - New `CycleCacheData` value object to store cycles with metadata
  - New `ICycleCache` interface for cache operations
  - New `HACycleCache` adapter using HA Store for JSON persistence
  - Automatic deduplication and retention-based pruning
  - Graceful degradation to direct recorder queries if cache unavailable
  - Comprehensive unit and integration tests (28 tests total)

### Changed
- **README Overhaul** - Complete redesign for better clarity and user experience
  - Reduced from ~300 to ~120 lines (60% reduction)
  - Eliminated redundancies with dedicated documentation
  - Improved visual flow and natural chapter progression
  - Updated version references to 0.4.1 (removed outdated 0.3.0 mentions)
  - Clearer Quick Start with concrete example
  - Simplified navigation with documentation table

## [0.4.1] - 2025-12-18

### Changed
- Introduced/clarified a 24-hour TTL cache for both **global LHS** and **contextual LHS (per hour)**. During anticipation, stale or missing contextual entries trigger a recomputation from recent heating cycles (lookback window), updating both caches. If no cycles are available, IHP reuses a fresh cached global LHS or falls back to the persisted value.

### Added

### Changed

### Fixed

## [0.4.0] - 2025-12-18

### Added
- Heating cycle extraction service with REST endpoint and historical data adapters to build cycle lists suitable for learning ([#44](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/44), [#23](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/23)).
- New user documentation set (Installation, Configuration, Troubleshooting, User Guide) and updated "How It Works" flow.

### Changed
- Learned Heating Slope now comes solely from detected heating cycles, using start/end temperatures and a delta threshold to ignore maintenance phases (addresses [#44](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/44) and [#23](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/23)).
- Documentation refreshed with clearer LHS computation and cycle detection rules; README badge bumped to 0.4.0.

### Fixed
- Hardened adapters, decision strategies, and model storage with expanded unit/integration tests to improve stability.

## [0.3.1] - 2025-11-23

### Fixed
- **Pre-heating State Reset** ([f938cdd](https://github.com/RastaChaum/Intelligent-Heating-Pilot/commit/f938cdd))
  - Disabled pre-heating if schedulers are disabled
  - Fixed pre-heating status not resetting when scheduler updates anticipated start time
  - Ensures `_is_preheating_active` flag is properly cleared on schedule changes
  - Prevents incorrect pre-heating state persistence across scheduling updates

### Changed
- **Documentation Restructuring** ([#41](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/41))
  - Applied DRY (Don't Repeat Yourself) principle to all documentation
  - Removed ~1,400 lines of redundant and obsolete documentation
  - Achieved 100% English consistency across all documents
  - Merged Git branching strategy into `CONTRIBUTING.md` (single source of truth)
  - Consolidated documentation index (removed `DOCUMENTATION_MAP.md` duplicate)
  - Optimized agent documentation to focus on quick start vs detailed guides
  - Improved cross-referencing between documents

### Removed
- `.github/GIT_REALIGNMENT_GUIDE.md` - Obsolete contextual guide
- `.github/BRANCHING_STRATEGY.md` - Merged into `CONTRIBUTING.md`
- `.github/pull_request_template_feature.md` - Unused French template
- `.github/pull_request_template_release.md` - Unused French template
- `DOCUMENTATION_MAP.md` - Duplicate of `DOCS_INDEX.md`

## [0.3.0] - 2025-11-19

### Added
- **Time-Windowed LHS Calculation**: Contextual learned heating slope calculation by time-of-day filtering ([#15](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/15))
  - New `LHSCalculationService` in domain layer for robust average calculation
  - UI configuration for `lhs_window_hours` (default: 6h) and `lhs_retention_days` per device
  - More accurate predictions based on time-context of historical data
- **VTherm v8.0.0 Compatibility Layer** ([#19](https://github.com/RastaChaum/Intelligent-Heating-Pilot/issues/19), [#22](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/22))
  - New `vtherm_compat.py` adapter for backward-compatible attribute access
  - Support for `specific_states.*` nested structure in VTherm v8.0.0+
  - Support for new `preset_temperatures` dictionary format
  - Preset mode resolution (eco, boost, comfort) via `get_vtherm_attribute()`
  - Automatic handling of uninitialized presets (ignore 0 values at startup)
- **Storage Version Migration**: Async migration from v1 to v2 storage format
- **Domain Services**: New `domain/services/` layer for pure business logic
- Comprehensive documentation for contributors (CONTRIBUTING.md, ARCHITECTURE.md)
- GitHub issue templates for bug reports and feature requests
- Pull request template with architecture compliance checklist
- Release template and process documentation
- Documentation index (DOCS_INDEX.md) for easy navigation
- Documentation map (DOCUMENTATION_MAP.md) with visual structure
- GitHub Copilot agent instructions for documentation maintenance

### Changed
- **Scheduler Commander Initialization Simplified** ([#25](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/25))
  - Action methods now accept `entity_id` as parameter for better flexibility
  - Cleaner initialization without entity_id stored in constructor
- **LHS Calculation Moved to Domain**: Logic migrated from application/infrastructure to domain service (DDD compliance)
- **Logging Improvements**: Changed "No valid scheduler timeslot found" to DEBUG level to reduce noise
- **Deferred First Update**: Sensor `async_update()` now waits until HA is fully started to avoid false positives
- Documentation reorganized for clarity: user docs vs contributor docs
- All documentation translated to English for broader accessibility
- README simplified with focus on end-user experience
- Technical details moved from README to ARCHITECTURE.md

### Fixed
- **Issue #16**: Pre-heating revert on anticipated start time changes ([#25](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/25))
  - Added revert logic when anticipated start time changes significantly
  - Removed direct VTherm control to rely on scheduler actions only
  - Application service now handles revert scenarios properly
- **Issue #17**: Next target temperature and Scheduler entity attributes unvalued ([#21](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/21))
  - Fixed `next_target_temperature` attribute naming for consistency
  - Fixed scheduler entity attribute resolution
  - Fixed preset mode resolution when scheduler uses presets instead of temperature setpoints
  - Fixed attribute access for VTherm v8.0.0 nested structure
- **Issue #19**: VTherm v8.0.0+ compatibility ([#22](https://github.com/RastaChaum/Intelligent-Heating-Pilot/pull/22))
  - Fixed attribute access for new `specific_states.*` structure
  - Fixed preset temperature resolution from `preset_temperatures` dictionary
- Storage version handling: Proper revert to v1 with async migration to v2
- State type hint: Allow `None` in `get_vtherm_attribute()` function
- Import paths: Updated test files to use `custom_components` directly

## [0.2.1] - 2025-11-16

### Changed
- Removed optional remote debugging code (debugpy) from integration entrypoint

## [0.2.0] - 2025-11-16

### Added
- Application layer: `HeatingApplicationService` orchestrating domain and infrastructure
- Infrastructure adapters: `HAClimateCommander`, `HAEnvironmentReader`
- Event bridge: `HAEventBridge` publishes `intelligent_heating_pilot_anticipation_calculated` events
- Scheduler integration: `HASchedulerReader` resolves `climate.set_preset_mode` via VTherm attributes
- Sensors: HMS (HH:MM:SS) display companions for Anticipated Start and Next Schedule
- Domain constants: `domain/constants.py` for business constants (DDD-compliant)

### Changed
- Coordinator fully refactored to thin DDD-compliant orchestrator
- Initial anticipation calculation now runs on setup to populate sensors immediately
- Debugpy made optional (non-blocking if not installed)
- Prediction service imports domain constants instead of infrastructure `const`
- LHS sensor now updates live from event payload with cache refresh

### Fixed
- Event bridge recalculates and publishes results when entities change
- Scheduler actions force HVAC mode to `heat` to prevent unintended `off` state
- Fixed sensor update timing issues

### Removed
- Legacy `calculator.py` module

## [0.1.0] - 2025-11-10

### Added
- Initial alpha release of Intelligent Heating Pilot
- Smart predictive pre-heating (Adaptive Start) feature
- Statistical learning from VTherm's thermal slope observations
- Multi-factor awareness (humidity, cloud coverage)
- Thermal slope aggregation using trimmed mean (robust statistics)
- Integration with Versatile Thermostat and HACS Scheduler
- Real-time sensors for monitoring:
  - Learned Heating Slope (LHS)
  - Anticipation Time
  - Next Schedule
- Configuration interface via Home Assistant UI
- Service: `intelligent_heating_pilot.reset_learning` to clear learned data
- Comprehensive README with usage examples and calculations

### Architecture
- Domain-Driven Design (DDD) architecture implemented
- Clean separation between domain, infrastructure, and application layers
- Interface-based design with Abstract Base Classes (ABCs)
- Test-Driven Development (TDD) with comprehensive unit tests

---

## Release Links

[Unreleased]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.6.3...HEAD
[0.6.3]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/releases/tag/v0.6.3
[0.6.0]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.5.0...v0.6.0
[0.5.0]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.4.4...v0.5.0
[0.4.3]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.4.2...v0.4.3
[0.4.2]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.4.1...v0.4.2
[0.4.1]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.4.0...v0.4.1
[0.4.0]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.2.1...v0.3.0
[0.2.1]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/RastaChaum/Intelligent-Heating-Pilot/releases/tag/v0.1.0
