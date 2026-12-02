// Data shaping of the IHP card (#329). Pure functions: recorder history and API results in,
// what the card draws out.

import { toDate } from "./ihp-format.js";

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
