"""Domain constants for heating prediction business logic.

These constants define the business rules for heating anticipation calculations.
They are part of the domain layer and independent of infrastructure concerns.
"""

# Anticipation time constraints (in minutes)
MIN_ANTICIPATION_TIME = 10  # Minimum anticipation before heating starts
MAX_ANTICIPATION_TIME = 360  # Maximum anticipation (6 hours)
DEFAULT_ANTICIPATION_BUFFER = 5  # Safety buffer to ensure target is reached on time

# Heating slope thresholds (in °C/hour)
MIN_VALID_SLOPE = 0.1  # Minimum valid heating slope (technical threshold)
# Former speed floor of the learning rule. A cycle is now excluded for an explicit
# disturbance signal, not for its speed (#255). Cycles cached before their disturbance
# was recorded keep this floor: some of them are safety-mode cycles (#223).
LEGACY_MINIMUM_REALISTIC_LHS = 0.2
DEFAULT_LEARNED_SLOPE = 2.0  # Default slope when no learning data exists

# Presets VTherm applies by itself when it cannot heat normally: "power" while shedding
# load (overpowering), "safety" when its temperature sensors stop reporting. They are
# the only disturbance signals the Recorder keeps: VTherm does not record its safety,
# power and window manager states. A cycle during which one is recorded is not learned,
# except for a load shedding shorter than the grace period: it is bridged within the
# cycle, like a brief window opening (#260).
LOAD_SHEDDING_PRESET = "power"
SAFETY_PRESET = "safety"
DISTURBANCE_PRESETS = frozenset({LOAD_SHEDDING_PRESET, SAFETY_PRESET})

# Dead time (in minutes)
DEFAULT_DEAD_TIME_MINUTES = 0.0  # Default dead time when no learning data exists
# Indoor temperature rise (°C) that ends a cycle's dead time: above typical sensor noise,
# yet sensitive enough to catch early heat propagation.
DEAD_TIME_TEMP_RISE_C = 0.2
# A cycle's heating phase ends at its first plateau: a reading after which the room gains
# less than PLATEAU_RISE_TOLERANCE_C (one sensor step) for at least
# PLATEAU_MIN_DURATION_MINUTES. A TPI thermostat often settles a few tenths below its
# target; counting that plateau as heating time lowered the learned slope at every
# preheat (#267). A room still warming faster than 0.1 °C/h is never on a plateau.
PLATEAU_RISE_TOLERANCE_C = 0.1
PLATEAU_MIN_DURATION_MINUTES = 60
# Absorbs floating-point error when comparing a temperature difference with a threshold
# (18.2 - 18.0 is 0.19999999999999929); far below any sensor resolution.
TEMP_FLOAT_TOLERANCE_C = 1e-6
# A cycle that starts less than REGULATION_MAX_START_GAP_C below its target and never ends
# its dead time is a regulation pulse: a TPI thermostat holding the room a few tenths below
# its target heats in short pulses, each of which starts a cycle with nothing to preheat.
# Above the static error of a TPI thermostat, below the gap of a preheat from an eco
# setpoint (#345).
REGULATION_MAX_START_GAP_C = 0.5

# Cycle identification from the temperature response (#351): the rise_fit detection mode.
# A rise is anchored on the start of a heating demand and followed until the room reaches its
# target; dead time and slope are then fitted on the whole rise instead of read from one reading.
# Heating resumed after at least this long without heating anchors a rise: three times a usual
# 10-minute TPI cycle, so the flapping of a regulating thermostat does not.
RISE_ANCHOR_MIN_IDLE_MINUTES = 30
# A reading at the target ends the rise only if no reading falls back below it within this
# delay, so a single high outlier does not.
RISE_TARGET_HOLD_MINUTES = 5
# A rise that never reaches its target is followed this long after its anchor at most.
RISE_HORIZON_MINUTES = MAX_ANTICIPATION_TIME
# A load shedding is frequent and short: one ending within this delay is bridged, the rise goes
# on and the shedding is left out of its heating time. A longer one ends the rise as disturbed.
RISE_MAX_BRIDGED_SHEDDING_MINUTES = 15
# A central load shedding often switches the heating mode off for a few minutes, many times
# during a preheat. An off ending within this delay is bridged: the rise goes on, in clock time
# since such offs recur during preheats, and heating back on is not a new demand. A longer off
# (window open, heating switched off) ends the rise where it started.
RISE_MAX_BRIDGED_OFF_MINUTES = 15
# A setpoint lowered and raised back within this delay (a scheduler applying two slots in a row)
# does not end the rise; one lowered for longer ends it when it was lowered.
RISE_SETPOINT_DROP_DEBOUNCE_MINUTES = 2
# Readings are resampled on this grid, last value held, before the fit.
RISE_RESAMPLE_STEP_MINUTES = 1
# Hinges are first searched on this coarser grid, then refined to the resampling step.
RISE_HINGE_COARSE_STEP_MINUTES = 5
# Shortest ramp, and shortest plateau after it, the fit may place.
RISE_MIN_RAMP_MINUTES = 10
RISE_MIN_PLATEAU_MINUTES = 15
# Quality a fit needs for the rise to be learnable: enough readings, residuals within sensor
# noise, a model explaining most of the variation and a rise of more than one sensor step.
RISE_MIN_READINGS = 3
RISE_MAX_RMSE_C = 0.15
RISE_MIN_R_SQUARED = 0.5
RISE_MIN_AMPLITUDE_C = 0.2
# Lower bound of the residual level when comparing models: a staircase of rounded readings can
# be fitted almost exactly, which would make the log-likelihood diverge.
RISE_RMSE_FLOOR_C = 0.02
# Heat from another source (#310): the most a room gains within this window during a cycle is
# compared with its other cycles.
WARMING_PEAK_WINDOW_MINUTES = 15
# A peak is abnormal above median + this many robust standard deviations (Iglewicz and Hoaglin's
# usual cut-off). The scale makes the median absolute deviation (MAD) estimate a standard
# deviation.
WARMING_ANOMALY_DEVIATIONS = 3.5
MAD_TO_STANDARD_DEVIATION = 1.4826
# Readings are rounded, so a gain is only known to within two sensor steps: a peak closer than
# that to the median is never abnormal, even when every other cycle has the same one.
WARMING_ANOMALY_MIN_STEPS = 2
# Fewer learnable cycles do not tell what is usual for the room.
WARMING_ANOMALY_MIN_REFERENCES = 8
# A slope this many times the reference slope is implausible: heat from the sun or cooking
# inflated it. The reference needs this many learnable rises.
RISE_IMPLAUSIBLE_SLOPE_RATIO = 3.0
RISE_PLAUSIBILITY_MIN_REFERENCES = 3

# Environmental correction factors
HUMIDITY_REFERENCE = 50.0  # Reference humidity percentage
HUMIDITY_FACTOR = 0.002  # Impact factor per humidity percentage point
CLOUD_COVERAGE_FACTOR = 0.001  # Solar gain factor per cloud coverage percentage

# Prediction confidence: how often a driven preheat got the room to its target on time (#301).
# The room has arrived once it is within one sensor step of its target: most room sensors
# report in 0.1 °C steps, and a value one step below cannot be told apart from the target.
ARRIVAL_SENSOR_STEP_C = 0.1
# An arrival within this many minutes of the slot is on time. A slow room gets the time one
# sensor step takes at its slope instead, when longer: 0.1 °C at 0.3 °C/h is 20 minutes.
ARRIVAL_TOLERANCE_MINUTES = 15.0
# A room not arrived at its slot is watched this long after it, so that a late arrival is
# measured rather than guessed from a slope that may be the very cause of the delay.
ARRIVAL_OBSERVATION_AFTER_SLOT_MINUTES = 60.0
# Arrival errors are capped at the longest anticipation, so one odd morning cannot swamp the mean.
ARRIVAL_ERROR_LIMIT_MINUTES = float(MAX_ANTICIPATION_TIME)
# Each measured preheat scores on a bell curve of its arrival error: 100 % on the slot, 50 % at
# the half-width, close to 0 % beyond twice it. The half-width is 30 minutes for the nominal
# tolerance, and grows with it for a slow room (a sensor step cannot be timed closer).
ARRIVAL_SCORE_HALF_WIDTH_MINUTES = 30.0
# The bell is slightly asymmetric: the side the priority cares about more is narrower by this
# factor, the other one wider. With comfort first, a late room scores 50 % at 24 minutes and
# an early one at 37.5 minutes; an economy priority swaps them.
ARRIVAL_SCORE_ASYMMETRY = 1.25
# A measured preheat weighs half as much every this many days: recent learning matters more.
ARRIVAL_WEIGHT_HALF_LIFE_DAYS = 7.0
# Below this many measured preheats the confidence is scaled down: one preheat on time is
# luck, not proof (one preheat gives at most 20 %).
ARRIVAL_FULL_CONFIDENCE_PREHEATS = 5
# Readings kept for the preheat being measured: a value changes every 0.1 °C, so this covers
# the longest anticipation of any room, and bounds the storage when a sensor flickers.
ARRIVAL_MAX_READINGS = 300

# Scheduler action verification
# Absorbs floating-point representation noise only (VTherm's own step is 0.1-0.5°C);
# not a user-facing tuning knob.
TARGET_TEMP_MATCH_TOLERANCE_C = 0.05
# Longest wait for the VTherm to apply a triggered scheduler action. scheduler-component
# returns from run_action before the climate entity has changed (8 ms later in the #256
# logs); past this delay with no matching target, the scheduler is reported blocked.
ACTION_EFFECT_TIMEOUT_SECONDS = 10.0
# After a restart, a scheduler can set the thermostat back to its current slot once Home
# Assistant has started or once the thermostat is ready, which can come after IHP resumed its
# preheat (#155: ha-chauffage, 37 s later). For this long after a resumed preheat, IHP puts its
# value back when something other than a user changed it.
RESUMED_PREHEAT_GUARD_SECONDS = 10 * 60
# HACS Scheduler's run_action looks for the timeslot at the given time on the day it is
# called. A preheat starting the day before its slot therefore does nothing on a schedule
# that does not run today (#250): the same scheduler is retried this long after the
# slot's local midnight, so that the scheduler's "today" is the slot's day.
SLOT_DAY_RETRY_DELAY_SECONDS = 60
# Within this delay of a slot, cancelling a preheat is a completion, not a cancellation: the
# scheduler is about to apply the very same action, so restoring the earlier state would undo it
# for a moment, or for good when the scheduler skips an action that already has its effect.
PREHEAT_RESTORE_GUARD_MINUTES = 5

# Temperature that feeds the anticipation when a slot only names a preset and the thermostat
# does not publish that preset's temperature (the same stand-in native schedules use).
DEFAULT_PRESET_TEMPERATURE_C = 20.0

# A wake-up source does not necessarily change at its deadline: the recalculation that completes
# the preheat and starts its hold is requested this long after it, once the deadline has passed.
DEADLINE_RECALC_DELAY_SECONDS = 1

# Setting keys and built-in defaults of the configurable settings. They are declared here, in the
# domain, so that the settings catalog depends only on domain code; `const.py` re-exports them.
CONF_CLIMATE_ENTITY = "vtherm_entity_id"
CONF_SCHEDULER_ENTITIES = "scheduler_entities"
CONF_HUMIDITY_IN_ENTITY = "humidity_in_entity_id"
CONF_HUMIDITY_OUT_ENTITY = "humidity_out_entity_id"
CONF_TEMPERATURE_OUT_ENTITY = "temperature_out_entity_id"
CONF_CLOUD_COVER_ENTITY = "cloud_cover_entity_id"
CONF_LHS_RETENTION_DAYS = "lhs_retention_days"
CONF_DEAD_TIME_MINUTES = "dead_time_minutes"
CONF_AUTO_LEARNING = "auto_learning"
CONF_TEMP_DELTA_THRESHOLD = "temp_delta_threshold"
CONF_CYCLE_SPLIT_DURATION_MINUTES = "cycle_split_duration_minutes"
CONF_MIN_CYCLE_DURATION_MINUTES = "min_cycle_duration_minutes"
CONF_MAX_CYCLE_DURATION_MINUTES = "max_cycle_duration_minutes"
CONF_TASK_RANGE_DAYS = "task_range_days"
CONF_ANTICIPATION_RECALC_TOLERANCE_MINUTES = "anticipation_recalc_tolerance_minutes"
CONF_SAFETY_SHUTOFF_GRACE_MINUTES = "safety_shutoff_grace_minutes"
CONF_NATIVE_SCHEDULE_DRIVE = "native_schedule_drive"
CONF_NATIVE_SCHEDULE_PRESET_KEY = "native_schedule_preset_key"
CONF_NATIVE_SCHEDULE_TEMPERATURE_KEY = "native_schedule_temperature_key"
CONF_NATIVE_SCHEDULE_FALLBACK_PRESET = "native_schedule_fallback_preset"
CONF_WAKE_UP_SOURCES = "wake_up_sources"
DEFAULT_LHS_RETENTION_DAYS = 30
DEFAULT_AUTO_LEARNING = True
DEFAULT_TASK_RANGE_DAYS = 7
DEFAULT_ANTICIPATION_RECALC_TOLERANCE_MINUTES = 15
DEFAULT_TEMP_DELTA_THRESHOLD = 0.2
DEFAULT_CYCLE_SPLIT_DURATION_MINUTES = 0
DEFAULT_MIN_CYCLE_DURATION_MINUTES = 5
DEFAULT_MAX_CYCLE_DURATION_MINUTES = 300
DEFAULT_SAFETY_SHUTOFF_GRACE_MINUTES = 10
DEFAULT_NATIVE_SCHEDULE_DRIVE = False
DEFAULT_NATIVE_SCHEDULE_PRESET_KEY = "preset"
DEFAULT_NATIVE_SCHEDULE_TEMPERATURE_KEY = "temperature"
DEFAULT_NATIVE_SCHEDULE_FALLBACK_PRESET = "comfort"
# Temperature the user maps to each preset of a climate that does not publish it (#252),
# stored as {preset name: temperature}
CONF_PRESET_TEMPERATURES = "preset_temperatures"

# Cooling of a room once its heater stopped (#332).
# Durations after the stop, in minutes, at which the temperature is sampled: closer together
# at first, where the drop bends the most. The last one bounds what can be predicted.
COOLING_SAMPLE_MINUTES = (30, 60, 90, 120, 180, 240, 360, 480)
# Below this gap between the room and the outside, the drop says little about the room.
COOLING_MIN_GAP_C = 3.0
# A thermostat that does not say when it heats is known to have stopped only with its setpoint
# this far below the room: beyond the hysteresis of usual radiator valves.
COOLING_MIN_SETPOINT_DROP_C = 1.0
# Once below its start temperature, a room regaining this much is warmed by something else.
COOLING_MAX_REGAIN_C = 0.3
# Fewer nights do not tell what is usual for the room.
COOLING_MIN_SEGMENTS = 3
# Shapes the fit may choose: 1 is nearly a straight line, below 1 the room cools fast then slower,
# above 1 the emitter keeps it warm at first.
COOLING_MIN_SHAPE = 0.3
COOLING_MAX_SHAPE = 2.0
COOLING_SHAPE_STEP = 0.05
# Duration the sensor shows the loss of; a display choice only.
COOLING_DISPLAY_MINUTES = 60
