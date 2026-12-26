# How IHP Works - Heating Cycle Detection & Prediction

## 🎯 The Big Picture

Intelligent Heating Pilot does one thing very well: **It learns how fast your heating system works, then uses that knowledge to start heating at exactly the right time.**

```
┌─ Does my room need to heat?
│
├─ If YES: Calculate how long it will take
│  └─ Using: Learned slope + Distance to target + Environment
│
└─ Trigger heating at the perfect moment
   (Not too early, not too late)
```

---

## 📊 Core Concept: Learned Heating Slope (LHS)

### What is it?

The **Learned Heating Slope (LHS)** is how fast your room heats up, measured in **°C per hour** (degrees per hour).

**Examples:**
- LHS = 2.0 means your room heats up 2°C every hour
- LHS = 0.5 means your room heats up 0.5°C every hour (slower, poor insulation)
- LHS = 5.0 means your room heats up 5°C every hour (well-insulated)

### How is it Learned?

IHP computes the Learned Heating Slope from detected heating cycles:

1. **Detect a heating cycle** using the start/stop rules described below.
2. **Capture temps**: record indoor temperature at cycle start, at the end of the dead time and at cycle end.
3. **Calculate cycle slope** over the heating phase, after the dead time (see below):
   - Temperature gain = temp at the end of the heating phase − temp at the end of the dead time
   - Duration = end of the heating phase − end of the dead time
   - Cycle slope = (temperature gain ÷ effective duration hours)
   - The heating phase ends with the cycle, unless the room stops warming first: a room that gains less than 0.1 °C for at least an hour is on a **plateau**, and the heating phase ends where that plateau starts. A thermostat that settles a few tenths below its target (common with TPI regulation) keeps the cycle going until its slot ends; that waiting time is not heating, so it no longer lowers the slope. A room that keeps warming until its target, even slowly like underfloor heating, keeps its full window. If the room stops warming as soon as its dead time ends, the cycle has no heating phase and is not learned
4. **Apply filters**: reject cycles disturbed by load shedding or safety mode, cycles that never warmed the room, and very short effective heating windows (see below)
5. **Average the slopes** across filtered cycles to produce the current LHS.

### Two Types of LHS

IHP uses two complementary approaches:

**Global LHS** — Simple average of all the cycles kept by the filters, however slow, regardless of time of day; if no cycle qualifies, the 2.0 °C/h default is used. This default is not a cautious value: a room that heats slower than 2 °C/h starts too late until its first cycle is learned
- Used as a fallback when no contextual data is available
- Represents your system's "typical" heating performance

**Contextual LHS** — Per-hour-of-day averages (e.g., cycles that reach their target around 7am average separately from those around 9pm, so a 7am slot uses what IHP learned preheating for it)
- Each cycle counts for the hour nearest to when it reached its target, and each slot reads the hour nearest to it. A preheat usually reaches the target a few minutes before its slot (at 6:58 for a 7:00 slot): it counts for 7:00, like a cycle reaching it at 7:20
- A time exactly on the half hour counts for the earlier hour, because cycles reach the target before their slot rather than after it: a 6:30 slot uses the cycles that reached their target after 5:30 and up to 6:30, and a 6:45 slot uses those of 7:00
- A preheat that is still heating when its slot comes due counts for that slot, however late it reaches the target: a preheat for an 8:45 slot that reaches 20 °C at 9:56 counts for 8:45, so the slot learns that its preheats are late and starts them earlier. IHP finds these slots in the history of its **Next Schedule Time** sensor; if that sensor is excluded from the recorder, such a cycle counts for the hour nearest to when it reached its target
- More accurate because heating behavior varies by time (thermal mass, occupancy patterns, outdoor conditions)
- IHP uses contextual LHS when available for the slot's hour, falls back to global LHS if insufficient data

**Result:** More precise predictions as you use IHP throughout different times of day

### Important: Dead Time in Slope Calculations

When calculating a cycle's slope, IHP excludes the **dead time** (system startup lag): both its duration and the temperature gained during it. Here's why:

```
Total cycle: 60 minutes, from 18.0°C to 19.0°C
Dead time: 20 minutes (until the room reached 18.2°C)
Heating phase: 40 minutes, from 18.2°C to 19.0°C

Cycle slope = (19.0 − 18.2) / (40 / 60) = 1.2°C/h
NOT: (19.0 − 18.0) / (60 / 60) = 1.0°C/h  (dead time counted as heating time)
NOT: (19.0 − 18.0) / (40 / 60) = 1.5°C/h  (dead time gain counted in the heating phase)
```

This makes the slope more accurate by only counting how the room heated once it was actually heating.

For the system structure and DDD boundaries behind these calculations, see [Architecture Overview](../architecture/OVERVIEW.md).

### Filters Applied Before LHS Calculation

Before a cycle contributes to LHS:

These filters decide which cycles are learned, for the global LHS, the per-hour LHS and the learned dead time alike:

1. **Disturbance filter**: Cycles during which Versatile Thermostat reported load shedding (`power` preset) or safety mode (`safety` preset) are discarded, however fast or slow they heated
   - A load shedding shorter than the grace period is the exception: it does not end the cycle (see [What Stops a Heating Cycle?](#what-stops-a-heating-cycle)) and does not discard it
   - Why? Such a cycle says nothing about how fast the room can heat, and would make preheating start far too early. The preset is the only trace of these events that the Home Assistant recorder keeps
   - A slow cycle is **not** discarded for being slow: underfloor heating at partial power can take four hours before the room warms up, then heat at 0.15 °C/h. A speed threshold could not tell such a room from a disturbed cycle, and kept only its fastest mornings
   - A disturbance that leaves no trace in the thermostat history (heater shed by an external device, window open without a window sensor) cannot be detected, and the cycle is learned
2. **Heating phase filter**: A cycle whose temperature never rose 0.2 °C above its start is discarded: its dead time is unknown and it has no heating phase. A cycle whose slope after the dead time is zero or negative is discarded too
3. **Minimum effective duration filter**: Cycles whose effective heating window (after subtracting dead time) is too short are rejected
   - Why? When dead time ≈ total duration, the slope formula amplifies noise by orders of magnitude (e.g., 100,000°C/h)
   - Default threshold: 5 minutes of effective heating required
   - Example: A 6-minute cycle with 5-minute dead time has only 1 minute effective duration → rejected

If every cycle of an hour is discarded, that hour has no learned value and falls back to the global LHS. A learned slope is used however slow it is: only a slope that is zero or negative is replaced by the 2.0 °C/h default.

**Cycles learned by earlier versions** were stored without their disturbance status. They keep the former rule (kept only if they heated at 0.2 °C/h or more) until `reset_learning` reads them again from the recorder history, or until they leave the retention window. The [IHP card](CARD.md) marks them and excludes all of them in one action.

**Cycles you excluded** from the [IHP card](CARD.md) are left out of the global slope, the slope of their hour and the dead time. An hour whose cycles are all excluded uses the global slope.

### Cycle Cache: Performance Optimization

IHP uses an **incremental cycle cache** with progressive extraction to optimize performance and data retention.

**How It Works:**

1. **Progressive Extraction**: Rather than loading the entire recorder history at once, IHP extracts the full retention window in batches (default: 7-day periods, configurable via `task_range_days`)
2. **Sequential Batching**: Each batch is processed with brief pauses between, preventing database overload
3. **RecorderAccessQueue**: A global FIFO serializer prevents multiple IHP instances from querying the recorder simultaneously — essential for multi-zone setups to avoid OOM and watchdog timeouts
4. **Startup Staggering**: Each IHP instance adds a deterministic jitter delay so devices don't all start querying at the same time
5. **Lazy LHS Loading**: At startup, only the current hour's contextual LHS is loaded into memory; other 23 hours are loaded on-demand when first requested
6. **Automatic Refresh**: After initial extraction, new cycles are extracted every 24 hours (incremental updates only)
7. **Automatic Pruning**: Old cycles beyond retention period (default: 30 days) are removed

**Benefits:**
- ⚡ **Dramatic query reduction**: ~95% fewer database hits after initial extraction
- 📈 **Longer retention**: Keeps 30 days of cycles even if HA recorder retention is only 7-10 days
- 🚀 **Better learning**: More historical data = more accurate slope calculations
- 💾 **Persistent**: Cache survives Home Assistant restarts
- 🔄 **Multi-zone safe**: RecorderAccessQueue serialization prevents conflicts

**Expected Processing Time:**
- Initial extraction: approximately **1-2 minutes per week of history** on typical hardware
- Subsequent updates: only new data, much faster
- Processing happens **in the background** — HA and IHP sensors remain responsive

**Configuration:**
- Cache retention period: `lhs_retention_days` (default: 30 days, range 7–90 days)
- Extraction batch size: `task_range_days` (default: 7 days, range 1-30)

### Why This Matters

Knowing your LHS, IHP can answer: **"If I need to heat 3°C and my slope is 2°C/hour, how long should I wait?"**

Answer: 1.5 hours (3 ÷ 2 = 1.5)

---

## 🔍 Heating Cycle Detection

A **heating cycle** is a period when your room is actively heating.

IHP learns from the **rise fit** by default: each cycle starts with a heating demand (the target
raised, the heating switched back on), follows the room until it holds its target, and fits the
dead time and the heating slope on the whole rise, so one noisy reading does not decide them.
See [Comparing the detection modes](CARD.md#comparing-the-detection-modes).

The rules below describe the **thresholds** mode, which you can still choose in the card.

### What Triggers a Heating Cycle Start?

In the current implementation, a heating cycle **starts** when all of these are true:

1. **Heating mode is enabled** (`hvac_mode` in `heat`, `heat_cool`, or `auto`, or the entity state is truthy)
2. **Heating action is active** (`hvac_action` reports `heating` or `preheating`, or the entity state is truthy)
3. **Target is above current temperature** by more than the configured delta (default **0.2°C**)

This logic is evaluated on every historical measurement; there is no additional debounce.

### What Stops a Heating Cycle?

A heating cycle **ends** when one of these conditions is met:

1. **Heating mode is disabled** (`hvac_mode` no longer in `heat`, `heat_cool`, or `auto`, or the entity state becomes falsy)
2. **Room reached target**: indoor temperature is at or above `(target - delta)`, with delta defaulting to **0.2°C**

However, **brief heating interruptions** (< 10 minutes by default) do NOT immediately end the cycle:

**Safety Shutoff Grace Period**: When heating stops unexpectedly (e.g., safety shutoff, frost protection mode), IHP waits up to **10 minutes** (configurable, default 10 min) before closing the cycle. If heating resumes within this window, the interruption is absorbed and the cycle continues.

The same grace period covers **load shedding**: while Versatile Thermostat sheds its load, it records the `power` preset and drops the target to its power temperature for a minute or two, so the room looks as if it had reached its target. If the preset comes back within the grace period, the cycle continues and is learned. Each load shedding is timed on its own, so a preheat shed several times in a row stays one cycle as long as each shedding is shorter than the grace period.

It also covers **a window or a door opened for a few minutes**: Versatile Thermostat drops the target to its window action temperature, and the cycle continues if the target comes back within the grace period. Any target drop low enough to end the cycle is handled the same way. If the target stays low (the schedule moved to eco), the cycle ends when the target dropped, once the grace period has expired. A target lowered by less than that does not interrupt the cycle.

**Why?** Brief safety interruptions cause extreme slopes (100,000+ °C/h) if treated as separate micro-cycles. A preheat cut by load sheddings or a window opened for two minutes would also learn its dead time from the last fragment only: on underfloor heating, 73 minutes instead of 142. The grace period prevents these spurious learning events. The minutes spent interrupted stay in the cycle: the dead time runs from when heating really started.

**Example Scenarios:**

| Scenario | What Happens |
|----------|--------------|
| Natural completion | Room hits target → End detected immediately |
| Scheduler or manual stop | Mode switches off → End detected immediately |
| Safety shutoff (brief, <10 min) | Mode stops → Grace period starts; if mode resumes within 10 min → interruption absorbed, cycle continues |
| Safety shutoff (extended, >10 min) | Mode stops → Grace period expires after 10 min → Cycle closes at the moment grace started |
| Load shedding (brief, <10 min) | `power` preset, target dropped → Grace period starts; if the preset comes back within 10 min → cycle continues and is learned |
| Load shedding (extended, >10 min) | Grace period expires → Cycle closes when the shedding started and is not learned |
| Window or door opened (brief, <10 min) | Target dropped to the window temperature → Grace period starts; if the target comes back within 10 min → cycle continues and is learned |
| Window left open (extended, >10 min) | Grace period expires → Cycle closes when the target dropped |
| Schedule moves to eco before the target is reached | Grace period expires → Cycle closes when the target dropped |
| Early comfort | Target lowered while heating | Mode may stay on; end triggers when room is within 0.2°C of the new target |

### Why These Rules?

The current logic favors **quick detection** for natural completions and manual stops, but protects against false micro-cycles caused by brief safety interruptions. This keeps slope calculations aligned with actual heating performance rather than sensor noise or transient protection events.

---

## 🧮 Prediction Algorithm

Once IHP has learned the heating slope and dead time, it predicts when heating should start.

### Room Temperature Used

IHP predicts from the room temperature smoothed by Versatile Thermostat (its `ema_temp` attribute), the one VTherm regulates on, and recalculates when that temperature changes. A sensor toggling between two adjacent values (for example 18.9 and 19.1 °C) would otherwise move the anticipated start back and forth by several minutes, and a higher reading just before the start would delay the preheat. A thermostat without `ema_temp` is read from its `current_temperature`. The current temperature shown on the IHP sensors is this same temperature.

Heating cycles are still learned from the measured temperature recorded in the history.

### Active Preheating Recalculation Rule

When preheating is already active, IHP does not cancel it on every recalculation.

IHP cancels and reschedules active preheating only if:

1. The recalculation targets the same schedule target time
2. The new anticipated start is at least the configured threshold (default: 15 minutes) after the current time

This is how IHP handles a room that heats faster than predicted: the setpoint goes back to the current schedule, and a timer starts preheating again at the new anticipated start, so the target is still reached on time. The question is whether heating can stop now and wait, so the new start is compared with the current time. Each temperature change recalculates the start and moves it by a few minutes only, but these steps add up.

The new start still includes the full dead time, because heating that stops and starts again pays the dead time again. Leaving it out would also make the preheat flap. Without the dead time, the start moves later and the preheat is cancelled. The next recalculation is then an ordinary one for a preheat that has not started, so it counts the full dead time again. Its start moves back earlier, is already past, and the preheat starts again at once.

As a result, a room is postponed only when it is ahead by more than its dead time, the margin and the threshold together (about 50 minutes with a 30-minute dead time). A room with a long dead time, such as underfloor heating, is almost never postponed. This is intended: its stored heat keeps warming the room after the heating stops, so a short pause saves little and risks a late arrival.

If the new anticipated start is less than the threshold after the current time, or already past, IHP keeps current preheating active.
If the room reaches its target early, IHP keeps preheating active until the slot: the thermostat regulates on the target setpoint.
If the slot being preheated is removed or moved, IHP reverts the preheating.

### Where the Target Time Comes From

IHP anticipates the **earliest valid deadline**: the next slot of your schedulers, or the time held by a [wake-up source](CONFIGURATION.md#wake-up-sources-alarm-date-time-entity) such as your phone's next alarm. The calculation below is the same for both; only the deadline and its target differ.

### The Calculation

```
Anticipation Time (minutes) = Dead Time + (Temperature Difference / Learned Slope) × 60

Where:
- Dead Time = System lag before temperature starts rising (minutes)
- Temperature Difference = Target Temp - Current Temp (°C)
- Learned Slope = °C per hour (learned from heating cycles)
```

**Example:**
```
Need to heat: 3°C (from 18°C to 21°C)
Learned Slope: 2.0°C/hour
Dead Time: 1.5 minutes (system takes 1.5 minutes to respond)
Anticipation Time = 1.5 + (3 / 2.0) × 60 = 1.5 + 90 = 91.5 minutes
```

So IHP will trigger heating **91.5 minutes before the scheduled time** (accounting for the 1.5-minute delay).

The dead time ends once the room has gained 0.2°C, and the formula then counts the whole temperature difference at the learned slope: those first 0.2°C are counted twice. This is deliberate. It starts preheating a few minutes early (6 minutes at 2°C/hour), which covers the room cooling further between the calculation and the start of preheating.

### What is Dead Time?

**Dead Time** is the delay between when your heating system turns on and when indoor temperature actually starts rising. On each heating cycle, IHP measures it as the time until the indoor temperature is 0.2°C above its starting value, a margin that rules out sensor noise. If the room keeps cooling at first and then climbs back, that time is part of the dead time. It accounts for:

- **Heat distribution delay**: Time for warm air to reach the temperature sensor
- **Thermal inertia**: Building elements warming up before affecting room temperature
- **System latency**: Time for boiler/heat pump to ramp up
- **Sensor response**: Temperature sensor accuracy and measurement lag

IHP automatically learns dead time from your heating cycles and refines it over time, similar to how it learns the heating slope. It uses the same cycles: a cycle ignored for the heating slope (disturbed, or one that never warmed the room) is ignored for the dead time too. No dead time is too long to be learned: a slow underfloor preheat is learned with its full dead time. A cycle longer than the **Maximum Cycle Duration** setting (5 hours by default) is cut at that duration, and its dead time and slope are measured within it: raise that setting if your dead time alone can last longer.

### Environmental Adjustments

The basic calculation is then **adjusted** based on real-world conditions. The adjustments apply to the heating phase only, never to the dead time: the dead time is how long your heating system takes to warm the room at all, and neither the sun nor humidity makes it respond faster.

```
Anticipation Time = Dead Time + Heating Phase × Humidity Factor × Solar Factor + 5 minutes

Where:
- Heating Phase = (Temperature Difference / Learned Slope) × 60
- 5 minutes = safety margin, so the target is reached on time
```

#### 1. **Outdoor Temperature**

Colder outdoor air means more heat loss, so the room heats more slowly. IHP does **not** apply a separate outdoor adjustment to the prediction: the learned heating slope comes from your recent heating cycles, so it already reflects the weather they ran in. An extra fixed factor would count the cold twice and start heating far too early.

When an outdoor temperature source (a sensor or a `weather.*` entity) is configured, IHP records the average outdoor temperature of every heating cycle. This history will let a future version adjust the slope only by the difference between today's weather and the weather of the cycles it was learned from.

#### 2. **Humidity Effect**

Higher humidity = **Less efficient heating** = **Need to heat longer**

```
Adjustment Factor = 1.0 + (humidity - 50%) × 0.002

Examples:
- Humidity 50%: factor = 1.0 (neutral reference)
- Humidity 80%: factor = 1.06 (heat 6% longer)
- Humidity 20%: factor = 0.94 (heat 6% faster)
```

#### 3. **Solar Gain (Cloud Coverage)**

Clear sky **in daylight** = **Solar heat gain** = **Might heat faster**

```
Adjustment Factor = 1.0 - (100 - cloud_coverage%) × 0.001

Examples, for a heating phase entirely in daylight:
- Cloud coverage 100%: factor = 1.0 (no solar gain)
- Cloud coverage 0% (clear sky): factor = 0.9 (heat 10% faster)
- Cloud coverage 50%: factor = 0.95 (heat 5% faster)
```

A clear sky only warms the room while the sun is up. IHP takes sunrise and sunset from your Home Assistant location (no setting needed) and applies the solar gain to the share of the heating phase spent in daylight:

- A winter morning preheat ending before sunrise: no solar gain, whatever the sky.
- A 60-minute heating phase ending 30 minutes after sunrise: half the solar gain (factor 0.95 under a clear sky).

The cloud coverage is the current one: IHP does not read a forecast.

### Safety Bounds

IHP applies **minimum and maximum limits** to predictions to stay reasonable:

| Limit | Value | Reason |
|-------|-------|--------|
| **Minimum Anticipation** | 10 minutes | Always leave the heating some time, even with a very high slope |
| **Maximum Anticipation** | 6 hours (360 minutes) | Never start more than 6 hours ahead, even for very slow heating |

A room that needs more than 6 hours to reach its target starts 6 hours before its slot and reaches the target late.

---

## 📈 Confidence Levels

The **Prediction Confidence** sensor says how close to the slot the preheats IHP drove got the room to its target. It is measured, not guessed from the slope: IHP checks, after each preheat, when the room actually arrived compared with the slot. The `calculate_anticipated_start_time` service returns the same value.

### Which Preheats Are Measured?

Only the preheats IHP **drove**: the thermostat took the slot's action at the anticipated start (applied by IHP, or a HACS Scheduler action whose effect IHP confirmed). A scheduler IHP only computes for applies its action at the slot, so the room is late by construction; it is not measured, and its confidence stays unknown.

### How Is the Arrival Measured?

- IHP follows the room temperature the thermostat measures (`current_temperature`) from the start of the preheat. The room **arrives** at the first reading within one sensor step (**0.1 °C**) of its target. A room sensor reports when its value changes, so that reading is when the room got there: no time between two readings is guessed. The smoothed temperature the anticipation reads (VTherm's `ema_temp`) is not used here, as it lags the room.
- The **arrival error** is the arrival minus the slot time: **negative = early**, **positive = late**.
- A room still short of its target at the slot is watched for up to **60 minutes** after it, so a late arrival is measured. A room still short after that is counted as at least 60 minutes late (more when its remaining gap, divided by the slope in effect, says so). Errors are capped at 6 hours.
- The measurement survives a Home Assistant restart.

**Left out of the confidence** (recorded, but not counted):
- a user changed the thermostat from Home Assistant before the room arrived;
- the thermostat reported **load shedding**, **safety mode** or an **open window** (a VTherm that turns itself off while still asked to heat) before the room arrived.

**Not recorded at all:** a preheat cancelled before its slot (slot moved or removed, scheduler disabled, IHP switched off). A **postponed** preheat goes on being measured: its slot did not change.

### How Is the Percentage Calculated?

1. Each measured preheat gets a **score on a bell curve** of its arrival error: 100 % on the slot, 50 % at the half-width, almost 0 % beyond twice it. Every minute gained counts: there is no threshold where 14 minutes is perfect and 16 minutes is a failure.
2. The bell is centred on **30 minutes** but slightly **asymmetric**: arriving late leaves the room cold, so lateness costs more. A late room scores 50 % at **24 minutes**, an early one at **37.5 minutes**.

   | Arrival error | Score |
   |---------------|-------|
   | on the slot | 100 % |
   | 15 min early / late | 89 % / 76 % |
   | 30 min early / late | 64 % / 34 % |
   | 60 min early / late | 17 % / 1 % |

   A slow room gets a wider bell, in proportion to the time one sensor step (0.1 °C) takes at its slope when that is longer than 15 minutes (20 minutes at 0.3 °C/h): a sensor cannot time it closer.
3. The confidence is the mean score, **recent preheats weighing more** (a preheat counts half as much every 7 days).
4. Below **5 measured preheats**, it is scaled down: one preheat right on its slot gives 20 %, not 100 %.
5. With **no** measured preheat, the sensor is **unknown**: IHP has nothing to judge itself on yet.

Preheats are kept as long as heating cycles (the **Data Retention** setting, 30 days by default). A **learning reset** forgets them: they judged what was learned before.

### Sensor Attributes

| Attribute | Meaning |
|-----------|---------|
| `preheats_count` | Measured preheats that count |
| `within_tolerance_count` | Those that arrived within ±15 minutes (for information) |
| `median_error_minutes` | Typical error: robust to one odd morning |
| `mean_error_minutes` | Average error: a **systematic bias** shows here (always late > 0, always early < 0) |
| `mean_absolute_error_minutes` | Average size of the error, early or late |
| `last_error_minutes` | Error of the latest counted preheat |
| `tolerance_minutes` | Nominal tolerance (15) |
| `priority` | Which miss costs more: `comfort` (lateness, today's only mode) |

**What this means:**
- A confidence that rises over the days means IHP is learning your room
- A low confidence with a positive mean error means the preheats start too late: see [Troubleshooting](TROUBLESHOOTING.md#prediction-confidence-is-low-or-unknown)
- The confidence does not block anything: IHP preheats whatever its value

### First-Time Setup: Default Behavior

When IHP has no learned cycle (new device with no usable recorder history, or after `reset_learning` until the history is read again):

- It uses a default slope of **2.0 °C/hour** and the **Initial Dead Time** setting
- A room heating slower than that starts **too late**; a faster room starts too early
- As soon as cycles are learned, the slope and dead time are your room's

---

## 📉 How the Room Cools

IHP also learns how many degrees each room loses once its heating stops. For now it only shows it: nothing in the preheating uses it yet.

The **Temperature Lost in One Hour** sensor gives the °C lost in the first hour. The value is for the difference between indoor and outdoor temperatures the room usually has at night, so it does not follow the weather of the day.

### Which Periods Are Learned?

A period starts when the thermostat stops heating after sunset. It is followed for 8 hours at most, and ends as soon as:

- the heating starts again, even briefly;
- a window opens, if the thermostat tells it (see below);
- the sun rises;
- something else warms the room (it regains 0.3 °C).

A period shorter than 30 minutes, or with less than 3 °C between the room and the outside, is not used. A thermostat switched off is learned like a lowered setpoint. At least 3 nights are needed.

IHP then finds the curve that fits these nights best. It is nearly a straight line in a room with underfloor heating, and bends in a room that cools fast at first, then slowly.

### With Which Thermostats?

| Thermostat | How IHP knows that it is not heating | Open window |
|---|---|---|
| Versatile Thermostat | `hvac_action` | Its own window sensor, when its window detection is on, whatever it does then (off, frost, eco…) |
| Climate with `hvac_action` | `hvac_action` | Not known |
| Climate without `hvac_action` | It is off, or its target is at least 1 °C below the room | Not known |

When windows are not known, a few nights with a window open hardly change the result.

Without an outdoor temperature source, the loss is learned in °C whatever the weather, which is less accurate.

### Sensor Attributes

| Attribute | What it says |
|---|---|
| `status` | `no_segment` (no usable night yet), `learning`, or `learned` |
| `segments_count` | Number of nights kept |
| `temperature_lost` | °C lost after 30 minutes to 8 hours, as far as the room was observed |
| `usual_gap` | The indoor-outdoor difference these losses are given for |
| `outdoor_source` | Whether the outdoor temperature is taken into account |
| `window_source` | The window sensor used, if the thermostat has one |
| `speed_hours`, `shape` | The two learned coefficients: a larger speed is a slower room; a shape near 1 is a straight line, below 1 a drop that slows down |

Nights are kept as long as the heating cycles (**Data Retention**). `reset_learning` forgets them and reads the recorder history again.

---

## 🔄 Complete Flow: From Schedule to Heating

Here's the full journey from a scheduled event to IHP triggering heating:

```
1. SCHEDULER ACTIVATION
   └─ "Heat to 21°C at 06:00" → IHP detects this event

2. PREDICTION CALCULATION
   └─ Calculate when to start heating to reach 21°C by 06:00
      ├─ Get current temp (18°C)
      ├─ Calculate delta (21°C - 18°C = 3°C)
      ├─ Use learned slope (2°C/hour)
      ├─ Add the dead time and apply environmental adjustments
      ├─ Add the 5-minute margin and apply safety bounds (10 min to 6 hours)
      └─ Result: "Start heating at 04:30"

3. HEATING CYCLE STARTS
   └─ At 04:30 → IHP triggers the HACS Scheduler slot
      └─ VTherm takes the 21°C target
      └─ Temperature rises toward 21°C

4. HEATING CYCLE MONITORING
   └─ IHP keeps recalculating
      ├─ Postpones preheating if the room heats faster than predicted
      └─ Keeps preheating until the slot

5. CYCLE LEARNING
   └─ IHP reads the new cycle from the recorder history (at the latest at the daily refresh)
      ├─ Measures its dead time and heating slope
      ├─ Adds them to the cycle cache
      └─ Recalculates the learned slopes and dead time

6. NEXT CYCLE
   └─ Next scheduled heating event
      └─ IHP uses updated slope for even better predictions
```

### Important: IHP Starts Heating Through HACS Scheduler

**Key architectural principle:**
- IHP starts preheating through **HACS Scheduler's `run_action` service**, not by setting the thermostat itself
- A native `schedule.*` helper has no such service: IHP only computes its anticipated start (see [Supported Schedulers](CONFIGURATION.md#supported-schedulers))
- The scheduler then controls VTherm based on its configuration
- This ensures all your scheduler conditions and automations work as expected

**Benefits:**
- ✅ Vacation mode works automatically (scheduler conditions)
- ✅ Input boolean conditions are respected
- ✅ Time-based conditions continue to work
- ✅ You maintain full control through your scheduler
- ✅ IHP is only an intelligent trigger mechanism

**What happens when a HACS Scheduler is switched off:**
```
Scheduler State = "off"
   ├─ IHP detects no upcoming timeslots
   ├─ Anticipation sensors show "unknown"
   ├─ No heating will be triggered
   └─ IHP waits for scheduler to be re-enabled
```

---

## ⚠️ Common Scenarios & Expected Behavior

### Scenario 1: New Device

**Expected:**
- IHP reads your heating cycles from the recorder history in the background
- Until it finds some, it uses the default 2.0 °C/h slope: a slow room starts too late, a fast one too early

**Why:** No learned cycle yet

**Next:** As soon as cycles are learned, predictions use your room's slope and dead time

### Scenario 2: After a Few Days

**Expected:**
- The **Contextual Learned Heating Slope** gets a value for the hours of your slots
- Predictions get **closer to actual scheduled time**

**Why:** Each slot uses the slope learned from the preheats aimed at it

### Scenario 3: Very Cold Weather

**Expected:**
- Predictions **increase slightly** (start heating earlier)
- More heat loss through walls

**Why:** Heating cycles learned during cold days have lower slopes, so the learned heating slope already lengthens predictions

### Scenario 4: High Humidity

**Expected:**
- Predictions **increase slightly** (start heating earlier)
- Humidity affects thermal transfer

**Why:** Environmental adjustment for humidity

### Scenario 5: Very Sunny Day

**Expected:**
- Predictions **might decrease slightly** (start heating later), for preheats while the sun is up
- Solar gain helps heating
- Preheats ending before sunrise are not shortened

**Why:** Environmental adjustment for solar gain, applied only to the part of the heating phase in daylight

### Scenario 6: Vacation Mode / HACS Scheduler Switched Off

**Expected:**
- Anticipation sensors show `unknown`
- No heating triggers occur
- IHP remains installed but inactive
- Learning data is preserved

**Why:** When scheduler state is "off", IHP detects no upcoming timeslots

**How to trigger vacation mode:**
1. Turn off your HACS Scheduler switch (state becomes "off")
2. OR: Use scheduler conditions (e.g., `input_boolean.vacation`)

A native `schedule.*` helper cannot be switched off: IHP keeps computing its anticipated start. It never starts the heating for it anyway.
3. IHP automatically stops monitoring
4. When you return, re-enable scheduler
5. IHP resumes normal operation with preserved learning

**What's preserved:**
- ✅ Learned heating slope
- ✅ Historical data
- ✅ All configuration

**What happens:**
- ❌ No heating triggers
- ❌ Sensors show "unknown" (no upcoming timeslots)
- ❌ No predictions calculated

### Scenario 7: Scheduler Conditions Not Met

**Expected:**
- IHP calculates anticipation time normally
- At trigger time, IHP calls `run_action`
- Scheduler evaluates its conditions
- IHP waits up to 10 seconds for the thermostat to take the slot's temperature
- If it does not, the scheduler's conditions failed: heating is skipped for this scheduler, and IHP tries the next configured scheduler, if any, right away
- When every scheduler is blocked, the anticipation sensor lists them in its `blocked_schedulers` attribute
- IHP continues monitoring for next timeslot

**Why:** IHP uses `skip_conditions: false` to respect scheduler logic

**Example:**
```yaml
# Your scheduler has a condition:
condition:
  - condition: state
    entity_id: input_boolean.vacation
    state: 'off'

# When input_boolean.vacation is 'on':
- IHP still calculates trigger time
- IHP calls run_action at 04:30
- Scheduler checks condition → fails
- Heating is NOT triggered
- IHP tries again next scheduled time
```

---

## 🐛 Troubleshooting: Why is prediction inaccurate?

### Problem: Always heats too early

**Possible Causes:**
- Learned slope is **too low** (IHP thinks heating is slower than it is)
- **Few cycles observed** - Still in learning phase
- **External heat source** (sunlight, other heating) not accounted for

**Solution:**
- Check the **Contextual Learned Heating Slope** of the slot's hour: *unknown* means the global slope is used
- Or reset learning, which relearns from the recorder history:
  ```yaml
  action: intelligent_heating_pilot.reset_learning
  data:
    entity_id: sensor.living_room_anticipated_start_time
  ```

### Problem: Always heats too late (room never reaches target)

**Possible Causes:**
- Learned slope is **too high** (IHP thinks heating is faster than it is)
- **Radiators blocked** or heating capacity reduced
- **Humidity very high** - Adjustments may be insufficient

**Solution:**
- Check radiators are clear and working
- Verify thermostat sensor readings are correct
- Reset learning and monitor next 5 cycles

### Problem: Prediction jumps around wildly

**Possible Causes:**
- **Very few cycles** - High variability with limited data
- **Inconsistent heating** - System behaves differently each time
- **Sensor errors** - Temperature readings are noisy

**Solution:**
- Wait for 10+ cycles to stabilize
- Check sensor accuracy
- Verify heating system is functioning consistently

### Problem: No prediction at all

**Possible Causes:**
- **No scheduler configured**, or a scheduler IHP does not support (see [Supported Schedulers](CONFIGURATION.md#supported-schedulers))
- **The next slot has no temperature IHP can read**: its action is not `climate.set_temperature` or `climate.set_preset_mode`, or its preset temperature is not exposed by the VTherm
- **Every scheduler is switched off**, or a native schedule is currently ON

**Solution:**
1. Check the scheduler entities in the IHP device's **Configure** form
2. Check the next slot's action in the scheduler
3. Check logs: `logger: custom_components.intelligent_heating_pilot: debug`

---

## 📊 Monitoring IHP

### Key Sensors to Watch

| Sensor | What to Check |
|--------|--------------|
| **Global Learned Heating Slope** | Should stabilize around your room's actual slope; 2.0 °C/h exactly usually means nothing is learned yet |
| **Contextual Learned Heating Slope** | Should get a value for the hours of your slots |
| **Anticipated Start Time** | Should match when heating actually starts |
| **Dead Time** | Should stabilize around your system's response delay |
| **Temperature Lost in One Hour** | Should get a value after 3 nights without heating; its `status` attribute says why not |

### Debug Mode

Enable detailed logging to see what IHP is thinking:

```yaml
logger:
  default: info
  logs:
    custom_components.intelligent_heating_pilot: debug
```

Then check Home Assistant logs for detailed calculations and decision-making.

---

## 🎓 Key Concepts Summary

| Concept | Meaning |
|---------|---------|
| **Learned Heating Slope (LHS)** | How fast your room heats (°C/hour) |
| **Heating Cycle** | A period from when heating starts until it stops |
| **Cycle Detection** | Rules that identify when heating cycles begin and end |
| **Anticipated Start Time** | When to trigger heating to reach target on time |
| **Confidence** | How close to their slot the preheats IHP drove reached their target, lateness costing more |
| **Environmental Adjustments** | Tweaks for indoor humidity and solar gain |

---

## 🔗 Related Documentation

- **[Configuration Guide](CONFIGURATION.md)** - How to set up IHP
- **[Troubleshooting](TROUBLESHOOTING.md)** - Common issues and solutions
- **[Architecture Guide](../architecture/OVERVIEW.md)** - For developers: How IHP is built

---

**Questions?** Check [Troubleshooting](TROUBLESHOOTING.md) or ask on [GitHub Discussions](https://github.com/RastaChaum/Intelligent-Heating-Pilot/discussions)
