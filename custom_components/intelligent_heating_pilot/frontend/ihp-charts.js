// SVG charts of the IHP card (#329). Pure functions returning SVG markup; colors come from
// CSS classes so the card follows the Home Assistant theme, light or dark.

import { esc, fmtDay, fmtHour, fmtNumber, fmtTime } from "./ihp-format.js";

const HOUR_MS = 3600 * 1000;

/** Margins of the charts, in SVG units: the card maps a pointer back to a moment or hour. */
export const TIMELINE_MARGIN = Object.freeze({ left: 34, right: 8, top: 20, bottom: 40 });
export const HOURLY_MARGIN = Object.freeze({ left: 34, right: 8, top: 10, bottom: 22 });
export const CURVE_MARGIN = Object.freeze({ left: 34, right: 10, top: 10, bottom: 22 });
/** Default heights of the charts, in SVG units. */
export const TIMELINE_HEIGHT = 230;
export const HOURLY_HEIGHT = 170;
export const CURVE_HEIGHT = 200;

/** Map a domain interval onto a range, linearly. */
export function linearScale(d0, d1, r0, r1) {
  const span = d1 - d0 || 1;
  return (value) => r0 + ((value - d0) / span) * (r1 - r0);
}

/** Return round tick values covering [min, max], about `count` of them. */
export function niceTicks(min, max, count = 4) {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [];
  if (min === max) return [min];
  const raw = (max - min) / Math.max(1, count);
  const magnitude = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * magnitude).find((s) => s >= raw) || raw;
  const ticks = [];
  for (let value = Math.ceil(min / step) * step; value <= max + step / 1e6; value += step) {
    ticks.push(Number(value.toFixed(6)));
  }
  return ticks;
}

/** Return [min, max] of the finite values, padded, or null without any. */
export function extent(values, padding = 0) {
  const finite = values.filter((v) => Number.isFinite(v));
  if (!finite.length) return null;
  return [Math.min(...finite) - padding, Math.max(...finite) + padding];
}

/** Return the local hour (0-23) of a moment in a time zone (the browser's when undefined). */
export function hourInZone(moment, timeZone) {
  const text = new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    hourCycle: "h23",
    timeZone,
  }).format(moment);
  return Number(text) % 24;
}

/** Return whole-hour tick times between start and end, every `stepHours` local hours. */
export function timeTicks(start, end, stepHours, timeZone) {
  const ticks = [];
  let moment = Math.ceil(start / HOUR_MS) * HOUR_MS;
  for (; moment <= end; moment += HOUR_MS) {
    if (hourInZone(new Date(moment), timeZone) % stepHours === 0) ticks.push(moment);
  }
  return ticks;
}

/** Build an SVG path through points, breaking it where a value is missing. */
export function linePath(points, x, y, { step = false } = {}) {
  let path = "";
  let previous = null;
  for (const point of points) {
    if (!Number.isFinite(point.v)) {
      previous = null;
      continue;
    }
    const px = x(point.t).toFixed(1);
    const py = y(point.v).toFixed(1);
    if (previous === null) path += `M${px},${py}`;
    else if (step) path += `H${px}V${py}`;
    else path += `L${px},${py}`;
    previous = point;
  }
  return path;
}

/** Extend a step series to `end`, so the last setpoint is drawn until now. */
function extendTo(points, end) {
  if (!points.length) return points;
  const last = points[points.length - 1];
  return last.t < end ? [...points, { t: end, v: last.v }] : points;
}

const DEFAULT_RANGE = [15, 22];

/** Temperature range of the timeline: its series and anticipation targets, padded. */
export function timelineRange({ room = [], setpoint = [], anticipations = [] }) {
  const temps = [
    ...room.map((p) => p.v),
    ...setpoint.map((p) => p.v),
    ...anticipations.map((a) => a.target),
  ];
  return extent(temps, 0.5) || DEFAULT_RANGE;
}

/** Time span of a cycle curve: the cycle with a margin of a tenth, 10 minutes at least. */
export function curveSpan(cycle) {
  const cycleStart = Date.parse(cycle.start_time);
  const cycleEnd = Date.parse(cycle.end_time);
  const margin = Math.max(10 * 60 * 1000, (cycleEnd - cycleStart) * 0.1);
  return { start: cycleStart - margin, end: cycleEnd + margin };
}

/**
 * Temperature curve of a cycle: the recorder points within its span, else the values stored
 * with the cycle (start, heating phase, end).
 */
export function curveSeries(cycle, points = []) {
  if (points.length) {
    const { start, end } = curveSpan(cycle);
    return points.filter((p) => p.t >= start && p.t <= end);
  }
  return [
    { t: Date.parse(cycle.start_time), v: cycle.start_temp },
    { t: Date.parse(cycle.heating_phase_start), v: cycle.heating_phase_start_temp },
    { t: Date.parse(cycle.heating_phase_end), v: cycle.heating_phase_end_temp },
    { t: Date.parse(cycle.end_time), v: cycle.end_temp },
  ];
}

/** Temperature range of a cycle curve: its points, target and start temperature, padded. */
export function curveRange(cycle, curve) {
  return extent([...curve.map((p) => p.v), cycle.target_temp, cycle.start_temp], 0.3) || DEFAULT_RANGE;
}

const TICK_STEPS_HOURS = [1, 2, 3, 6, 12, 24];
const MIN_TICK_SPACING = 56;

/**
 * Tick step in hours for a timeline spanning `hours`: with the chart width, the shortest
 * step whose ticks stay apart enough to read; without, by the span alone.
 */
export function tickStepHours(hours, width = null) {
  if (Number.isFinite(width) && hours > 0) {
    const perHour = width / hours;
    return TICK_STEPS_HOURS.find((step) => step * perHour >= MIN_TICK_SPACING) || 24;
  }
  if (hours <= 30) return 6;
  if (hours <= 90) return 12;
  return 24;
}

/**
 * Timeline of a room: temperature, setpoint, cycles as bands, anticipations as bars from
 * the anticipated start to the slot, slots as diamonds and the current time.
 */
export function timelineSvg({
  width,
  height = TIMELINE_HEIGHT,
  start,
  end,
  now,
  room = [],
  setpoint = [],
  cycles = [],
  anticipations = [],
  lang = "en",
  timeZone = undefined,
}) {
  const m = TIMELINE_MARGIN;
  const plotBottom = height - m.bottom;
  const laneY = plotBottom + 8;
  const x = linearScale(start, end, m.left, width - m.right);
  const [yMin, yMax] = timelineRange({ room, setpoint, anticipations });
  const y = linearScale(yMin, yMax, plotBottom, m.top);
  const inView = (t) => t >= start && t <= end;
  const clampX = (t) => x(Math.min(end, Math.max(start, t)));
  const parts = [];

  for (const cycle of cycles) {
    if (cycle.end < start || cycle.start > end) continue;
    const x0 = clampX(cycle.start);
    const w = Math.max(1.5, clampX(cycle.end) - x0);
    const cls = cycle.used ? "band used" : "band unused";
    parts.push(
      `<rect class="${cls}" x="${x0.toFixed(1)}" y="${m.top}" width="${w.toFixed(1)}" height="${plotBottom - m.top}"><title>${esc(cycle.title || "")}</title></rect>`,
    );
  }
  for (const tick of niceTicks(yMin, yMax, 4)) {
    const ty = y(tick).toFixed(1);
    parts.push(`<line class="grid" x1="${m.left}" x2="${width - m.right}" y1="${ty}" y2="${ty}"/>`);
    parts.push(`<text class="axis" x="${m.left - 4}" y="${ty}" dy="3" text-anchor="end">${fmtNumber(tick, 0, lang)}°</text>`);
  }
  const stepHours = tickStepHours((end - start) / HOUR_MS, width - m.left - m.right);
  for (const tick of timeTicks(start, end, stepHours, timeZone)) {
    const tx = x(tick).toFixed(1);
    const label =
      stepHours >= 24 || hourInZone(new Date(tick), timeZone) === 0
        ? fmtDay(tick, lang, timeZone)
        : fmtTime(tick, lang, timeZone);
    parts.push(`<line class="grid" x1="${tx}" x2="${tx}" y1="${m.top}" y2="${plotBottom}"/>`);
    parts.push(`<text class="axis" x="${tx}" y="${height - 6}" text-anchor="middle">${esc(label)}</text>`);
  }
  parts.push(`<path class="setpoint" d="${linePath(extendTo(setpoint, Math.min(now, end)), x, y, { step: true })}"/>`);
  parts.push(`<path class="room" d="${linePath(room, x, y)}"/>`);
  for (const a of anticipations) {
    if (a.slot < start || a.start > end) continue;
    const x0 = clampX(a.start);
    const x1 = clampX(a.slot);
    const cls = a.slot > now ? "anticipation planned" : "anticipation";
    parts.push(
      `<rect class="${cls}" x="${x0.toFixed(1)}" y="${laneY}" width="${Math.max(2, x1 - x0).toFixed(1)}" height="7" rx="3"><title>${esc(a.title || "")}</title></rect>`,
    );
    if (inView(a.slot)) {
      const sx = x(a.slot).toFixed(1);
      parts.push(
        `<path class="${a.slot > now ? "slot planned" : "slot"}" d="M${sx},${m.top - 14}l5,5l-5,5l-5,-5z"><title>${esc(a.title || "")}</title></path>`,
      );
    }
  }
  if (inView(now)) {
    const nx = x(now).toFixed(1);
    parts.push(`<line class="now" x1="${nx}" x2="${nx}" y1="${m.top - 4}" y2="${laneY + 7}"/>`);
  }
  return `<svg class="chart" viewBox="0 0 ${width} ${height}" width="100%" role="img">${parts.join("")}</svg>`;
}

/**
 * Learned slope of each hour as bars, rejected hours hatched at the global slope they fall
 * back to, the global slope as a dashed line and the hour of the next slot highlighted.
 */
export function hourlySvg({
  width,
  height = HOURLY_HEIGHT,
  hours = [],
  globalLhs = null,
  highlightHour = null,
  selectedHour = null,
  lang = "en",
  idPrefix = "ihp",
  tooltip = () => "",
}) {
  const m = HOURLY_MARGIN;
  const plotBottom = height - m.bottom;
  const values = hours.map((h) => h.learned_lhs).concat([globalLhs]);
  const maxValue = Math.max(0.5, ...values.filter((v) => Number.isFinite(v))) * 1.15;
  const y = linearScale(0, maxValue, plotBottom, m.top);
  const slot = (width - m.left - m.right) / 24;
  const barWidth = Math.max(2, slot * 0.7);
  const hatch = `${idPrefix}-hatch`;
  const parts = [
    `<defs><pattern id="${hatch}" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><line class="hatch" x1="0" y1="0" x2="0" y2="6"/></pattern></defs>`,
  ];
  for (const tick of niceTicks(0, maxValue, 4)) {
    const ty = y(tick).toFixed(1);
    parts.push(`<line class="grid" x1="${m.left}" x2="${width - m.right}" y1="${ty}" y2="${ty}"/>`);
    parts.push(`<text class="axis" x="${m.left - 4}" y="${ty}" dy="3" text-anchor="end">${fmtNumber(tick, 1, lang)}</text>`);
  }
  if (Number.isInteger(selectedHour)) {
    parts.push(
      `<rect class="column selected" x="${(m.left + selectedHour * slot).toFixed(1)}" y="${m.top}" width="${slot.toFixed(1)}" height="${plotBottom - m.top}" rx="3"/>`,
    );
  }
  for (const h of hours) {
    const bx = m.left + h.hour * slot + (slot - barWidth) / 2;
    const next = `${h.hour === highlightHour ? " next" : ""}${h.hour === selectedHour ? " selected" : ""}`;
    let value = h.learned_lhs;
    let cls = `bar${next}`;
    if (!Number.isFinite(value) && h.rejected && Number.isFinite(globalLhs)) {
      value = globalLhs;
      cls = `bar rejected${next}`;
    }
    const title = `<title>${esc(tooltip(h))}</title>`;
    if (Number.isFinite(value)) {
      const top = y(value);
      const fill = cls.includes("rejected") ? ` style="fill:url(#${hatch})"` : "";
      parts.push(
        `<rect class="${cls}"${fill} x="${bx.toFixed(1)}" y="${top.toFixed(1)}" width="${barWidth.toFixed(1)}" height="${(plotBottom - top).toFixed(1)}" rx="2">${title}</rect>`,
      );
    } else {
      parts.push(
        `<rect class="bar empty${next}" x="${bx.toFixed(1)}" y="${plotBottom - 2}" width="${barWidth.toFixed(1)}" height="2">${title}</rect>`,
      );
    }
    if (h.hour % 3 === 0) {
      parts.push(
        `<text class="axis" x="${(bx + barWidth / 2).toFixed(1)}" y="${height - 6}" text-anchor="middle">${esc(fmtHour(h.hour, lang).replace(":00", ""))}</text>`,
      );
    }
  }
  if (Number.isFinite(globalLhs)) {
    const gy = y(globalLhs).toFixed(1);
    parts.push(`<line class="global" x1="${m.left}" x2="${width - m.right}" y1="${gy}" y2="${gy}"/>`);
  }
  return `<svg class="chart" viewBox="0 0 ${width} ${height}" width="100%" role="img">${parts.join("")}</svg>`;
}

/**
 * Curve of one cycle: the recorded room temperature when the recorder still has it, else
 * the stored values joined. Dead time shaded, measured slope dotted, target dashed.
 */
export function cycleCurveSvg({
  width,
  height = CURVE_HEIGHT,
  cycle,
  points = [],
  lang = "en",
  timeZone = undefined,
}) {
  const m = CURVE_MARGIN;
  const cycleStart = Date.parse(cycle.start_time);
  const cycleEnd = Date.parse(cycle.end_time);
  const { start, end } = curveSpan(cycle);
  const phaseStart = Date.parse(cycle.heating_phase_start);
  const phaseEnd = Date.parse(cycle.heating_phase_end);
  const curve = curveSeries(cycle, points);
  const [yMin, yMax] = curveRange(cycle, curve);
  const x = linearScale(start, end, m.left, width - m.right);
  const y = linearScale(yMin, yMax, height - m.bottom, m.top);
  const parts = [];
  if (phaseStart > cycleStart) {
    parts.push(
      `<rect class="deadtime" x="${x(cycleStart).toFixed(1)}" y="${m.top}" width="${(x(phaseStart) - x(cycleStart)).toFixed(1)}" height="${height - m.bottom - m.top}"/>`,
    );
  }
  for (const tick of niceTicks(yMin, yMax, 4)) {
    const ty = y(tick).toFixed(1);
    parts.push(`<line class="grid" x1="${m.left}" x2="${width - m.right}" y1="${ty}" y2="${ty}"/>`);
    parts.push(`<text class="axis" x="${m.left - 4}" y="${ty}" dy="3" text-anchor="end">${fmtNumber(tick, 1, lang)}</text>`);
  }
  for (const tick of [cycleStart, cycleEnd]) {
    parts.push(
      `<text class="axis" x="${x(tick).toFixed(1)}" y="${height - 6}" text-anchor="middle">${esc(fmtTime(tick, lang, timeZone))}</text>`,
    );
  }
  const ty = y(cycle.target_temp).toFixed(1);
  parts.push(`<line class="target" x1="${m.left}" x2="${width - m.right}" y1="${ty}" y2="${ty}"/>`);
  parts.push(`<path class="room${points.length ? "" : " stored"}" d="${linePath(curve, x, y, { step: points.length > 0 })}"/>`);
  parts.push(
    `<line class="fitted" x1="${x(phaseStart).toFixed(1)}" y1="${y(cycle.heating_phase_start_temp).toFixed(1)}" x2="${x(phaseEnd).toFixed(1)}" y2="${y(cycle.heating_phase_end_temp).toFixed(1)}"/>`,
  );
  return `<svg class="chart" viewBox="0 0 ${width} ${height}" width="100%" role="img">${parts.join("")}</svg>`;
}

/** Position of a moment on a time chart, in SVG units. */
export function xOfTime(t, { width, start, end, margin }) {
  return linearScale(start, end, margin.left, width - margin.right)(t);
}

/** Moment under a horizontal position of a time chart (SVG units), clamped to the chart. */
export function timeAtX(px, { width, start, end, margin }) {
  const left = margin.left;
  const right = width - margin.right;
  const clamped = Math.min(right, Math.max(left, px));
  return start + ((clamped - left) / (right - left || 1)) * (end - start);
}

/** Hour (0-23) under a horizontal position of the hourly chart (SVG units). */
export function hourAtX(px, width, margin = HOURLY_MARGIN) {
  const slot = (width - margin.left - margin.right) / 24;
  return Math.min(23, Math.max(0, Math.floor((px - margin.left) / slot)));
}

/** Vertical position of a value on a chart, in SVG units, with the chart's value range. */
export function yOfValue(value, { height, margin, min, max }) {
  return linearScale(min, max, height - margin.bottom, margin.top)(value);
}
