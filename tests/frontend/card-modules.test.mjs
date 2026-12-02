// Unit tests of the pure modules of the IHP card (#329). Run with: node --test tests/frontend

import assert from "node:assert/strict";
import { test } from "node:test";

import {
  extent,
  hourlySvg,
  linePath,
  linearScale,
  niceTicks,
  tickStepHours,
  timeTicks,
  timelineSvg,
  cycleCurveSvg,
} from "../../custom_components/intelligent_heating_pilot/frontend/ihp-charts.js";
import {
  anticipationsFromHistory,
  arrivalSummary,
  climateSeries,
  contextualHour,
  cycleBands,
  deriveState,
  filterCycles,
  lastCycle,
  newestFirst,
  outdatedSummary,
  parseHistory,
  withCurrentAnticipation,
} from "../../custom_components/intelligent_heating_pilot/frontend/ihp-data.js";
import {
  esc,
  fmtDuration,
  fmtHour,
  fmtNumber,
  fmtSlope,
  fmtTemp,
  fmtWhen,
} from "../../custom_components/intelligent_heating_pilot/frontend/ihp-format.js";
import { STRINGS, translator } from "../../custom_components/intelligent_heating_pilot/frontend/ihp-i18n.js";

const UTC = "UTC";
const iso = (s) => new Date(s).toISOString();

test("every English string is translated into French, with the same placeholders", () => {
  const placeholders = (text) => [...text.matchAll(/\{(\w+)\}/g)].map((m) => m[1]).sort();
  assert.deepEqual(Object.keys(STRINGS.fr).sort(), Object.keys(STRINGS.en).sort());
  for (const [key, text] of Object.entries(STRINGS.en)) {
    assert.deepEqual(placeholders(STRINGS.fr[key]), placeholders(text), key);
  }
});

test("translator fills placeholders and falls back to English", () => {
  assert.equal(translator("fr-FR")("outdated.exclude", { count: 4 }), "Exclure ces 4 cycles");
  assert.equal(translator("de")("outdated.exclude", { count: 4 }), "Exclude these 4 cycles");
  assert.equal(translator("en")("no.such.key"), "no.such.key");
});

test("esc escapes markup", () => {
  assert.equal(esc(`<b a="1">'&`), "&lt;b a=&quot;1&quot;&gt;&#39;&amp;");
  assert.equal(esc(null), "");
});

test("number formats follow the language and show unknown values as a dash", () => {
  assert.equal(fmtNumber(1.234, 2, "en"), "1.23");
  assert.equal(fmtNumber(1.234, 2, "fr"), "1,23");
  assert.equal(fmtTemp(null), "–");
  assert.equal(fmtSlope(0.5, "en"), "0.50 °C/h");
  assert.equal(fmtHour(7, "fr"), "07 h");
  assert.equal(fmtHour(7, "en"), "07:00");
});

test("durations read as minutes, then hours", () => {
  assert.equal(fmtDuration(45), "45 min");
  assert.equal(fmtDuration(65), "1 h 05");
  assert.equal(fmtDuration(null), "–");
});

test("a moment today shows its time only", () => {
  const now = Date.parse("2026-12-01T10:00:00Z");
  assert.equal(fmtWhen("2026-12-01T07:00:00Z", "en", UTC, now), "07:00");
  assert.equal(fmtWhen("2026-11-30T07:00:00Z", "en", UTC, now), "Mon 07:00");
});

test("contextual hour rounds to the nearest hour, the half hour staying earlier", () => {
  assert.equal(contextualHour(new Date("2026-12-01T06:58:00Z"), UTC), 7);
  assert.equal(contextualHour(new Date("2026-12-01T06:30:00Z"), UTC), 6);
  assert.equal(contextualHour(new Date("2026-12-01T23:45:00Z"), UTC), 0);
});

test("history keeps attributes across entries and reads climate series", () => {
  const states = parseHistory(
    {
      "climate.room": [
        { s: "heat", a: { current_temperature: 18, temperature: 20 }, lu: 100 },
        { s: "off", lu: 200 },
        { s: "unavailable", a: {}, lu: 300 },
      ],
    },
    "climate.room",
  );
  assert.equal(states.length, 3);
  const { room, setpoint } = climateSeries(states);
  assert.deepEqual(room.map((p) => p.v), [18, 18, null]);
  assert.deepEqual(setpoint.map((p) => p.v), [20, null, null]);
  assert.deepEqual(parseHistory({}, "climate.none"), []);
});

test("anticipations keep the last start computed for each slot", () => {
  const slot = "2026-12-01T07:00:00Z";
  const states = [
    { s: "2026-12-01T05:30:00Z", a: { next_schedule_time: slot, next_target_temperature: 20 } },
    { s: "2026-12-01T05:50:00Z", a: { next_schedule_time: slot, next_target_temperature: 20 } },
    { s: "2026-12-01T08:00:00Z", a: { next_schedule_time: slot } },
    { s: "unknown", a: {} },
  ];
  assert.deepEqual(anticipationsFromHistory(states), [
    { start: Date.parse("2026-12-01T05:50:00Z"), slot: Date.parse(slot), target: 20 },
  ]);
  const withLive = withCurrentAnticipation([], {
    state: "2026-12-02T05:40:00Z",
    attributes: { next_schedule_time: "2026-12-02T07:00:00Z", next_target_temperature: 21 },
  });
  assert.equal(withLive.length, 1);
  assert.equal(withLive[0].target, 21);
});

test("state is disabled, preheating between start and slot, or waiting", () => {
  const start = "2026-12-01T06:00:00Z";
  const slot = "2026-12-01T07:00:00Z";
  const at = (s) => Date.parse(s);
  assert.equal(deriveState({ enabled: false, anticipatedStart: start, nextSlot: slot, now: at("2026-12-01T06:30:00Z") }), "disabled");
  assert.equal(deriveState({ enabled: true, anticipatedStart: start, nextSlot: slot, now: at("2026-12-01T06:30:00Z") }), "preheating");
  assert.equal(deriveState({ enabled: true, anticipatedStart: start, nextSlot: slot, now: at("2026-12-01T05:00:00Z") }), "waiting");
  assert.equal(deriveState({ enabled: undefined, now: 0 }), "unknown");
});

const cycles = [
  { id: "a", start_time: iso("2026-11-20T05:00Z"), learning: { used: true }, outdated_format: true, excluded: false, missing_information: ["plateau", "disturbed"] },
  { id: "b", start_time: iso("2026-11-22T05:00Z"), learning: { used: false }, outdated_format: true, excluded: true, exclusion_reason: "outdated_format", missing_information: ["disturbed"] },
  { id: "c", start_time: iso("2026-11-21T05:00Z"), learning: { used: false }, outdated_format: false, excluded: true, exclusion_reason: "user", missing_information: [] },
];

test("cycle filters and order", () => {
  assert.deepEqual(filterCycles(cycles, "unused").map((c) => c.id), ["b", "c"]);
  assert.deepEqual(filterCycles(cycles, "outdated").map((c) => c.id), ["a", "b"]);
  assert.equal(filterCycles(cycles, "all").length, 3);
  assert.deepEqual(newestFirst(cycles).map((c) => c.id), ["b", "c", "a"]);
});

const withRegulation = [
  { id: "used", start_time: iso("2026-11-25T05:00Z"), end_time: iso("2026-11-25T07:00Z"), learning: { used: true, reason: "used" } },
  { id: "idle", start_time: iso("2026-11-26T05:00Z"), end_time: iso("2026-11-26T06:00Z"), learning: { used: false, reason: "no_heating_phase" } },
  { id: "pulse", start_time: iso("2026-11-27T15:51Z"), end_time: iso("2026-11-27T16:50Z"), learning: { used: false, reason: "regulation" } },
];

test("regulation cycles are hidden by default and listed by their own filter (#345)", () => {
  assert.deepEqual(filterCycles(withRegulation, "all").map((c) => c.id), ["used", "idle"]);
  assert.deepEqual(filterCycles(withRegulation, "unused").map((c) => c.id), ["idle"]);
  assert.deepEqual(filterCycles(withRegulation, "regulation").map((c) => c.id), ["pulse"]);
});

test("the timeline and the last cycle leave regulation cycles out (#345)", () => {
  assert.deepEqual(cycleBands(withRegulation).map((b) => b.id), ["used", "idle"]);
  assert.equal(lastCycle(withRegulation).id, "idle");
  assert.equal(lastCycle([withRegulation[2]]), null);
});

test("outdated summary splits pending from excluded, missing fields in a stable order", () => {
  const summary = outdatedSummary(cycles);
  assert.deepEqual(summary.pending.map((c) => c.id), ["a"]);
  assert.deepEqual(summary.excludedForFormat.map((c) => c.id), ["b"]);
  assert.deepEqual(summary.missing, ["disturbed", "plateau"]);
});

test("scales and ticks", () => {
  assert.equal(linearScale(0, 10, 0, 100)(5), 50);
  assert.deepEqual(niceTicks(17, 21, 4), [17, 18, 19, 20, 21]);
  assert.deepEqual(niceTicks(5, 5), [5]);
  assert.deepEqual(extent([3, null, 1, Number.NaN], 1), [0, 4]);
  assert.equal(extent([]), null);
  assert.equal(tickStepHours(24), 6);
  assert.equal(tickStepHours(72), 12);
  assert.equal(tickStepHours(168), 24);
  const start = Date.parse("2026-12-01T00:30:00Z");
  assert.deepEqual(
    timeTicks(start, start + 24 * 3600e3, 6, UTC).map((t) => new Date(t).getUTCHours()),
    [6, 12, 18, 0],
  );
});

test("line paths break on missing values and step when asked", () => {
  const x = (t) => t;
  const y = (v) => v;
  const points = [{ t: 0, v: 1 }, { t: 1, v: 2 }, { t: 2, v: null }, { t: 3, v: 4 }];
  assert.equal(linePath(points, x, y), "M0.0,1.0L1.0,2.0M3.0,4.0");
  assert.equal(linePath(points.slice(0, 2), x, y, { step: true }), "M0.0,1.0H1.0V2.0");
});

test("hourly chart hatches rejected hours at the global slope and highlights the next hour", () => {
  const hours = Array.from({ length: 24 }, (_, hour) => ({
    hour,
    learned_lhs: hour === 7 ? 1.2 : null,
    rejected: hour === 18,
    cycles: hour === 7 || hour === 18 ? 1 : 0,
    learnable_cycles: hour === 7 ? 1 : 0,
  }));
  const svg = hourlySvg({ width: 600, hours, globalLhs: 0.9, highlightHour: 7, idPrefix: "t" });
  assert.equal((svg.match(/class="bar next"/g) || []).length, 1);
  assert.equal((svg.match(/class="bar rejected"/g) || []).length, 1);
  assert.match(svg, /style="fill:url\(#t-hatch\)"/);
  assert.match(svg, /class="global"/);
});

test("timeline draws cycles, anticipations, slots and now", () => {
  const start = Date.parse("2026-11-30T00:00:00Z");
  const now = start + 30 * 3600e3;
  const svg = timelineSvg({
    width: 800,
    start,
    end: now + 12 * 3600e3,
    now,
    room: [{ t: start, v: 18 }, { t: now, v: 19 }],
    setpoint: [{ t: start, v: 20 }],
    cycles: [{ start: start + 5 * 3600e3, end: start + 7 * 3600e3, used: true, title: "<x>" }],
    anticipations: [{ start: now + 3600e3, slot: now + 2 * 3600e3, target: 20 }],
    timeZone: UTC,
  });
  assert.match(svg, /class="band used"/);
  assert.match(svg, /class="anticipation planned"/);
  assert.match(svg, /class="slot planned"/);
  assert.match(svg, /class="now"/);
  assert.match(svg, /&lt;x&gt;/);
});

test("cycle curve falls back to the stored values without recorder points", () => {
  const cycle = {
    start_time: "2026-11-30T05:00:00Z",
    end_time: "2026-11-30T07:00:00Z",
    heating_phase_start: "2026-11-30T05:20:00Z",
    heating_phase_end: "2026-11-30T07:00:00Z",
    start_temp: 17,
    heating_phase_start_temp: 17.2,
    heating_phase_end_temp: 19,
    end_temp: 19,
    target_temp: 19.2,
  };
  const svg = cycleCurveSvg({ width: 600, cycle, timeZone: UTC });
  assert.match(svg, /class="room stored"/);
  assert.match(svg, /class="deadtime"/);
  assert.match(svg, /class="fitted"/);
});

test("arrivalSummary tells how a measured preheat arrived (#301)", () => {
  const outcome = (o) => ({ counts: true, reached: true, within_tolerance: false, ...o });
  assert.equal(arrivalSummary(undefined), null);
  assert.deepEqual(arrivalSummary(outcome({ error_minutes: -4.6, within_tolerance: true })), {
    kind: "on_time",
    minutes: 5,
    early: true,
  });
  assert.deepEqual(arrivalSummary(outcome({ error_minutes: -32 })), { kind: "early", minutes: 32 });
  assert.deepEqual(arrivalSummary(outcome({ error_minutes: 57.2 })), { kind: "late", minutes: 57 });
  assert.deepEqual(arrivalSummary(outcome({ error_minutes: 60, reached: false })), {
    kind: "not_reached",
    minutes: 60,
  });
  assert.deepEqual(
    arrivalSummary(outcome({ error_minutes: 3, counts: false, exclusion_reason: "user_change" })),
    { kind: "left_out", minutes: 3, reason: "user_change" },
  );
});
