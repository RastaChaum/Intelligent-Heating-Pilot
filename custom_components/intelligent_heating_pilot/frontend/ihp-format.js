// Formatting helpers of the IHP card (#329). Pure functions: no DOM, no Home Assistant.

/** Escape a value for HTML text and attribute content. */
export function esc(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** Return the time zone the user wants dates shown in, undefined for the browser's. */
export function timeZoneOf(hass) {
  return hass?.locale?.time_zone === "server" ? hass?.config?.time_zone : undefined;
}

/** Return the BCP 47 language of the user, falling back to English. */
export function languageOf(hass) {
  return hass?.locale?.language || hass?.language || "en";
}

/** Parse an ISO string or a Date; null for anything unusable. */
export function toDate(value) {
  if (value === null || value === undefined || value === "") return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

/** Format a number with a fixed count of decimals; "–" when unknown. */
export function fmtNumber(value, digits, lang = "en") {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return "–";
  return new Intl.NumberFormat(lang, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(Number(value));
}

/** Format a temperature in °C. */
export function fmtTemp(value, lang = "en", digits = 1) {
  const text = fmtNumber(value, digits, lang);
  return text === "–" ? text : `${text} °C`;
}

/** Format a heating slope in °C/h. */
export function fmtSlope(value, lang = "en") {
  const text = fmtNumber(value, 2, lang);
  return text === "–" ? text : `${text} °C/h`;
}

/** Format a duration given in minutes: "45 min", "1 h 05". */
export function fmtDuration(minutes) {
  if (minutes === null || minutes === undefined || Number.isNaN(Number(minutes))) return "–";
  const total = Math.round(Number(minutes));
  if (Math.abs(total) < 60) return `${total} min`;
  const hours = Math.trunc(total / 60);
  const rest = Math.abs(total % 60);
  return `${hours} h ${String(rest).padStart(2, "0")}`;
}

/** Format a time of day: "07:00". */
export function fmtTime(value, lang = "en", timeZone = undefined) {
  const date = toDate(value);
  if (!date) return "–";
  return new Intl.DateTimeFormat(lang, {
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone,
  }).format(date);
}

/** Format a short date and time: "Mon 12, 07:00". */
export function fmtDateTime(value, lang = "en", timeZone = undefined) {
  const date = toDate(value);
  if (!date) return "–";
  return new Intl.DateTimeFormat(lang, {
    weekday: "short",
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZone,
  }).format(date);
}

/** Format a short day label: "Mon 12". */
export function fmtDay(value, lang = "en", timeZone = undefined) {
  const date = toDate(value);
  if (!date) return "–";
  return new Intl.DateTimeFormat(lang, { weekday: "short", day: "numeric", timeZone }).format(
    date,
  );
}

/** Format an hour of day: 7 -> "07 h" in French, "07:00" in English. */
export function fmtHour(hour, lang = "en") {
  const padded = String(hour).padStart(2, "0");
  return lang.startsWith("fr") ? `${padded} h` : `${padded}:00`;
}

/** Format a percentage: 82 -> "82 %". */
export function fmtPercent(value, lang = "en") {
  const text = fmtNumber(value, 0, lang);
  return text === "–" ? text : `${text} %`;
}

/** Format a moment near now: the time alone today, else the short weekday and the time. */
export function fmtWhen(value, lang = "en", timeZone = undefined, now = Date.now()) {
  const date = toDate(value);
  if (!date) return "–";
  const day = (d) => new Intl.DateTimeFormat("en-CA", { timeZone }).format(d);
  const time = fmtTime(date, lang, timeZone);
  if (day(date) === day(new Date(now))) return time;
  const weekday = new Intl.DateTimeFormat(lang, { weekday: "short", timeZone }).format(date);
  return `${weekday} ${time}`;
}

/** Format a date without time: "Mon 30 Nov". */
export function fmtDate(value, lang = "en", timeZone = undefined) {
  const date = toDate(value);
  if (!date) return "–";
  return new Intl.DateTimeFormat(lang, {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone,
  }).format(date);
}

/** Return the calendar day of a moment in a time zone, as "YYYY-MM-DD". */
export function dayKey(moment, timeZone = undefined) {
  return new Intl.DateTimeFormat("en-CA", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    timeZone,
  }).format(toDate(moment));
}

/** Return the calendar day `count` days after a "YYYY-MM-DD" day (before when negative). */
export function addDays(key, count) {
  const [year, month, day] = key.split("-").map(Number);
  return new Date(Date.UTC(year, month - 1, day + count)).toISOString().slice(0, 10);
}

/** Offset of a time zone from UTC at a moment, in milliseconds (local minus UTC). */
function zoneOffset(moment, timeZone) {
  const parts = new Intl.DateTimeFormat("en-GB", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
    timeZone,
  }).formatToParts(new Date(moment));
  const part = (type) => Number(parts.find((p) => p.type === type).value);
  const local = Date.UTC(part("year"), part("month") - 1, part("day"), part("hour") % 24, part("minute"), part("second"));
  return local - Math.floor(moment / 1000) * 1000;
}

/**
 * Return the moment a "YYYY-MM-DD" day starts in a time zone (the browser's when undefined).
 * The offset is read twice, so a day starting near a daylight saving change is right.
 */
export function dayStart(key, timeZone = undefined) {
  const [year, month, day] = key.split("-").map(Number);
  const midnightUtc = Date.UTC(year, month - 1, day);
  const guess = midnightUtc - zoneOffset(midnightUtc, timeZone);
  return midnightUtc - zoneOffset(guess, timeZone);
}
