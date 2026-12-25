// Data shaping of the IHP card (#329). Pure functions: recorder history and API results in,
// what the card draws out.

import { addDays, dayKey, dayStart, toDate } from "./ihp-format.js";

const HOUR_MS = 3600 * 1000;
const DAY_MS = 24 * HOUR_MS;
/** Hours of the future a live timeline shows at least, and at most. */
export const FUTURE_HOURS = 12;
export const MAX_FUTURE_HOURS = 24;

export const MISSING_INFORMATION_ORDER = [
  "disturbed",
  "heating_phase_observed",
  "dead_time_end_temp",
  "scheduled_slot_time",
  "plateau",
];

/**
 * Read the states of one entity from a `history/history_during_period` result, in the
 * compressed format: {s: state, a: attributes, lu: seconds}. Attributes missing from an
 * entry are carried over from the one before.
 */
export function parseHistory(result, entityId) {
  const raw = result?.[entityId] || [];
  const states = [];
  let attributes = {};
  for (const entry of raw) {
    if (entry.a) attributes = entry.a;
    const seconds = entry.lu ?? entry.lc;
    if (!Number.isFinite(seconds)) continue;
    states.push({ t: seconds * 1000, s: entry.s, a: attributes });
  }
  return states;
}

function numberOrNull(value) {
  const number = Number(value);
  return value === null || value === undefined || Number.isNaN(number) ? null : number;
}

/** Room temperature and setpoint of a climate entity; no setpoint while it is off. */
export function climateSeries(states) {
  const room = [];
  const setpoint = [];
  for (const { t, s, a } of states) {
    const unavailable = s === "unavailable" || s === "unknown";
    room.push({ t, v: unavailable ? null : numberOrNull(a.current_temperature) });
    setpoint.push({ t, v: unavailable || s === "off" ? null : numberOrNull(a.temperature) });
  }
  return { room, setpoint };
}

/**
 * Anticipations from the history of the anticipated start sensor: one per slot, the last
 * anticipated start computed for it. A start after its slot is dropped (nothing to show).
 */
export function anticipationsFromHistory(states) {
  const bySlot = new Map();
  for (const { s, a } of states) {
    const start = toDate(s);
    const slot = toDate(a?.next_schedule_time);
    if (!start || !slot || start > slot) continue;
    bySlot.set(slot.getTime(), {
      start: start.getTime(),
      slot: slot.getTime(),
      target: numberOrNull(a?.next_target_temperature),
    });
  }
  return [...bySlot.values()].sort((p, q) => p.slot - q.slot);
}

/** Add the current anticipation when the history has not recorded it yet. */
export function withCurrentAnticipation(anticipations, sensorState) {
  const start = toDate(sensorState?.state);
  const slot = toDate(sensorState?.attributes?.next_schedule_time);
  if (!start || !slot || start > slot) return anticipations;
  const current = {
    start: start.getTime(),
    slot: slot.getTime(),
    target: numberOrNull(sensorState.attributes.next_target_temperature),
  };
  return [...anticipations.filter((a) => a.slot !== current.slot), current].sort(
    (p, q) => p.slot - q.slot,
  );
}

/** What IHP is doing now: disabled, preheating (between start and slot) or waiting. */
export function deriveState({ enabled, anticipatedStart, nextSlot, now }) {
  if (enabled === false) return "disabled";
  const start = toDate(anticipatedStart);
  const slot = toDate(nextSlot);
  if (start && slot && start.getTime() <= now && now < slot.getTime()) return "preheating";
  if (enabled === true) return "waiting";
  return "unknown";
}

/** Whether a cycle is a regulation pulse rather than a preheat (#345). */
export function isRegulationCycle(cycle) {
  return cycle.learning?.reason === "regulation";
}

/** Cycles of the timeline, regulation pulses left out: start, end and whether learning uses them. */
export function cycleBands(cycles) {
  return cycles.filter((cycle) => !isRegulationCycle(cycle)).map((cycle) => ({
    id: cycle.id,
    start: Date.parse(cycle.start_time),
    end: Date.parse(cycle.end_time),
    used: cycle.learning?.used === true,
  }));
}

/**
 * Keep the cycles a filter of the table shows: all, not used, older format, or regulation.
 * Regulation pulses are hidden from all and not used: they are listed by their own filter
 * (#345).
 */
export function filterCycles(cycles, filter) {
  if (filter === "regulation") return cycles.filter(isRegulationCycle);
  if (filter === "outdated") return cycles.filter((c) => c.outdated_format);
  const preheats = cycles.filter((c) => !isRegulationCycle(c));
  if (filter === "unused") return preheats.filter((c) => !c.learning?.used);
  return preheats;
}

/** The newest first, as the table lists them. */
export function newestFirst(cycles) {
  return [...cycles].sort((p, q) => Date.parse(q.start_time) - Date.parse(p.start_time));
}

/**
 * What the card says about the cycles stored in an older format: the ones still learned
 * from (to exclude in one action), the ones excluded for that reason (to learn from again),
 * and the information they miss, in a stable order.
 */
export function outdatedSummary(cycles) {
  const outdated = cycles.filter((c) => c.outdated_format);
  const pending = outdated.filter((c) => !c.excluded);
  const excludedForFormat = cycles.filter((c) => c.exclusion_reason === "outdated_format");
  const missing = new Set(outdated.flatMap((c) => c.missing_information || []));
  return {
    pending,
    excludedForFormat,
    missing: MISSING_INFORMATION_ORDER.filter((name) => missing.has(name)),
  };
}

/** The newest stored cycle that is not a regulation pulse, or null. */
export function lastCycle(cycles) {
  return newestFirst(cycles.filter((c) => !isRegulationCycle(c)))[0] || null;
}

/** The temperature curve of a cycle from the climate history, as {t, v} points. */
export function curvePoints(states) {
  return climateSeries(states).room.filter((p) => Number.isFinite(p.v));
}

/**
 * Hour of day a slot reads its learned slope under: the nearest hour on the slots' clock,
 * a moment exactly on the half hour staying with the earlier hour (same rule as IHP).
 */
export function contextualHour(moment, timeZone = undefined) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
    timeZone,
  }).formatToParts(moment);
  const part = (type) => Number(parts.find((p) => p.type === type)?.value || 0);
  const hour = part("hour") % 24;
  const pastTheHour = part("minute") * 60 + part("second") + moment.getMilliseconds() / 1000;
  return pastTheHour > 30 * 60 ? (hour + 1) % 24 : hour;
}

/**
 * How a measured preheat arrived (#301): "left_out" when it does not count, "not_reached"
 * when the room was still short of its target an hour after its slot, "on_time" within its
 * tolerance, else "early" or "late"; with the error in whole minutes, always positive.
 */
export function arrivalSummary(outcome) {
  if (!outcome) return null;
  const error = Number(outcome.error_minutes);
  const minutes = Math.round(Math.abs(error));
  if (!outcome.counts) return { kind: "left_out", minutes, reason: outcome.exclusion_reason };
  if (!outcome.reached) return { kind: "not_reached", minutes };
  if (outcome.within_tolerance) return { kind: "on_time", minutes, early: error < 0 };
  return { kind: error < 0 ? "early" : "late", minutes };
}

/**
 * Period of the timeline: `days` days ending now (live, with the next hours), or `days`
 * whole calendar days ending on `anchor` ("YYYY-MM-DD"). An anchor of today or later, or
 * none, is live. A live period stretches to an hour past the next slot, within a day.
 */
export function timelineWindow({ days, anchor = null, now, timeZone = undefined, nextSlot = null }) {
  const today = dayKey(now, timeZone);
  if (!anchor || anchor >= today) {
    const slotEnd = Number.isFinite(nextSlot) && nextSlot > now ? nextSlot + HOUR_MS : 0;
    const end = Math.min(Math.max(now + FUTURE_HOURS * HOUR_MS, slotEnd), now + MAX_FUTURE_HOURS * HOUR_MS);
    return { start: now - days * DAY_MS, end, live: true, anchor: null };
  }
  return {
    start: dayStart(addDays(anchor, 1 - days), timeZone),
    end: dayStart(addDays(anchor, 1), timeZone),
    live: false,
    anchor,
  };
}

/**
 * Anchor of the period before (direction -1) or after (+1) the one shown: one period
 * earlier or later. Live counts as ending today; reaching today goes back to live (null).
 */
export function shiftAnchor({ anchor = null, days, direction, today }) {
  const next = addDays(anchor && anchor < today ? anchor : today, direction * days);
  return next >= today ? null : next;
}

/** Period of the timeline by default: `daysNarrow` on a narrow card, else `days`. */
export function defaultDays({ days, daysNarrow, narrow }) {
  return narrow ? daysNarrow : days;
}

/**
 * Value of a series at a moment: the last value at or before it on a step series, else
 * interpolated between the points around it. Null before the first point, in a gap (a
 * missing value) and after `until`.
 */
export function valueAt(points, t, { step = false, until = Infinity } = {}) {
  if (t > until) return null;
  let index = -1;
  for (let i = 0; i < points.length && points[i].t <= t; i += 1) index = i;
  if (index < 0) return null;
  const point = points[index];
  if (!Number.isFinite(point.v)) return null;
  const after = points[index + 1];
  if (step || !after || !Number.isFinite(after.v) || after.t === point.t) return point.v;
  return point.v + ((after.v - point.v) * (t - point.t)) / (after.t - point.t);
}

/**
 * What the timeline shows at a moment: room temperature and setpoint (until now), the
 * cycle band and the anticipation that contain it, if any.
 */
export function timelineReadout({ t, now, room = [], setpoint = [], cycles = [], anticipations = [] }) {
  return {
    t,
    room: valueAt(room, t, { until: now }),
    setpoint: valueAt(setpoint, t, { step: true, until: now }),
    cycle: cycles.find((c) => c.start <= t && t <= c.end) || null,
    anticipation: anticipations.find((a) => a.start <= t && t <= a.slot) || null,
  };
}

/**
 * Cycles of a scope of the list: those overlapping the period shown ("period"), those
 * learned under an hour of day whatever their date ("hour"), or every stored one ("all").
 */
export function cyclesInScope(cycles, scope, period) {
  if (scope?.kind === "hour") return cycles.filter((c) => c.contextual_hour === scope.hour);
  if (scope?.kind === "period" && period) {
    return cycles.filter(
      (c) => Date.parse(c.start_time) < period.end && Date.parse(c.end_time) > period.start,
    );
  }
  return cycles;
}

/** Sources the cycle list can show: the cycles IHP stored, then each detection mode run live (#351). */
export function cycleSources(detection) {
  return ["stored", ...(detection?.modes || [])];
}

/** Period a live detection covers: the one shown, up to now. */
export function detectionRange(period, now) {
  return { start: period.start, end: Math.min(period.end, now) };
}

/**
 * Days of the period shown that IHP can read again (#352): finished days only, within the
 * retention. `timeZone` is the one of Home Assistant, whose days IHP counts. Null when the
 * period has none.
 */
export function rereadRange({ period, now, retentionDays, timeZone = undefined }) {
  const today = dayKey(now, timeZone);
  const oldest = addDays(today, -retentionDays);
  const yesterday = addDays(today, -1);
  const first = dayKey(period.start, timeZone);
  const last = dayKey(period.end - 1, timeZone);
  const start = first > oldest ? first : oldest;
  const end = last < yesterday ? last : yesterday;
  return start <= end ? { start, end } : null;
}

/**
 * Rows comparing what each detection mode finds on the period (#351): the mode IHP learns
 * from is flagged, the cycles learning would not use are counted, and the arrivals of the
 * preheats driven while learning from each mode are attached (null when none was measured).
 */
export function comparisonRows(summaries, learningMode, confidenceByMode = {}) {
  return (summaries || []).map((summary) => ({
    ...summary,
    learning: summary.mode === learningMode,
    unused: summary.total - summary.used,
    arrivals: confidenceByMode?.[summary.mode] || null,
  }));
}
