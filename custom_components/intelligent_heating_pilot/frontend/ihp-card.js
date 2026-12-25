// Lovelace card of an Intelligent Heating Pilot device (#329): status, timeline, learned
// slope by hour and heating cycles, with the exclusion of cycles from learning. The cycle list
// can also show the cycles each detection mode finds live on the period shown, to compare the
// modes (#351).
//
// Plain Web Components and native ES modules: nothing to build, no third-party code. The
// integration serves this directory under a versioned URL and loads this module.

import "./ihp-card-editor.js";
import {
  detectCycles,
  excludeOutdatedCycles,
  fetchHistory,
  getCycles,
  getPreheats,
  getSlopes,
  listInstances,
  reextractCycles,
  resetLearning,
  setCyclesExcluded,
  setLearningMode,
} from "./ihp-api.js";
import {
  CURVE_HEIGHT,
  CURVE_MARGIN,
  HOURLY_HEIGHT,
  HOURLY_MARGIN,
  TIMELINE_HEIGHT,
  TIMELINE_MARGIN,
  curveRange,
  curveSeries,
  curveSpan,
  cycleCurveSvg,
  hourAtX,
  hourlySvg,
  timeAtX,
  timelineRange,
  timelineSvg,
  xOfTime,
  yOfValue,
} from "./ihp-charts.js";
import {
  anticipationsFromHistory,
  arrivalSummary,
  climateSeries,
  contextualHour,
  curvePoints,
  comparisonRows,
  cycleBands,
  cycleSources,
  cyclesInScope,
  defaultDays,
  deriveState,
  detectionRange,
  filterCycles,
  lastCycle,
  newestFirst,
  outdatedSummary,
  parseHistory,
  rereadRange,
  shiftAnchor,
  timelineReadout,
  timelineWindow,
  valueAt,
  withCurrentAnticipation,
} from "./ihp-data.js";
import {
  addDays,
  dayKey,
  dayStart,
  esc,
  fmtDate,
  fmtDateTime,
  fmtDuration,
  fmtHour,
  fmtNumber,
  fmtPercent,
  fmtSlope,
  fmtTemp,
  fmtTime,
  fmtWhen,
  languageOf,
  timeZoneOf,
  toDate,
} from "./ihp-format.js";
import { translator } from "./ihp-i18n.js";
import { CARD_STYLES } from "./ihp-styles.js";

export const CARD_TYPE = "intelligent-heating-pilot-card";
export const DEFAULT_CONFIG = {
  days: 3,
  days_narrow: 1,
  show_status: true,
  show_timeline: true,
  show_slopes: true,
  show_cycles: true,
};
const NARROW_WIDTH = 640;
const REFRESH_MS = 5 * 60 * 1000;
const RELOAD_DEBOUNCE_MS = 2000;
const RESET_RELOAD_MS = 5000;
const PAGE_SIZE = 25;
const PERIODS = [1, 3, 7];
const ZOOM_CHROME_PX = 190;
const ZOOM_MIN_HEIGHT = 240;
const DIALOG_PADDING_PX = 36;

// Material Design Icons paths (Apache 2.0), as Home Assistant draws them
const ICONS = {
  previous: "M15.41,16.58L10.83,12L15.41,7.41L14,6L8,12L14,18L15.41,16.58Z",
  next: "M8.59,16.58L13.17,12L8.59,7.41L10,6L16,12L10,18L8.59,16.58Z",
  calendar:
    "M19,19H5V8H19M16,1V3H8V1H6V3H5C3.89,3 3,3.89 3,5V19A2,2 0 0,0 5,21H19A2,2 0 0,0 21,19V5C21,3.89 20.1,3 19,3H18V1M17,12H12V17H17V12Z",
  fullscreen: "M5,5H10V7H7V10H5V5M14,5H19V10H17V7H14V5M17,14H19V19H14V17H17V14M10,17V19H5V14H7V17H10Z",
  close:
    "M19,6.41L17.59,5L12,10.59L6.41,5L5,6.41L10.59,12L5,17.59L6.41,19L12,13.41L17.59,19L19,17.59L13.41,12L19,6.41Z",
  history: "M16,11.78L20.24,4.45L21.97,5.45L16.74,14.5L10.23,10.75L5.46,19H22V21H2V3H4V17.54L9.5,8L16,11.78Z",
};

const icon = (name) =>
  `<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[name]}"/></svg>`;

class IntelligentHeatingPilotCard extends HTMLElement {
  constructor() {
    super();
    this._config = { ...DEFAULT_CONFIG };
    this._hass = null;
    this._data = this._emptyData();
    this._width = 0;
    this._filter = "all";
    this._shown = PAGE_SIZE;
    this._busy = false;
    this._rereading = false;
    this._watched = new Map();
    this._daysOverride = null;
    this._anchor = null;
    this._scope = null;
    this._zoom = null;
    this._source = "stored";
    this._charts = new Map();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.innerHTML = `<style>${CARD_STYLES}</style><ha-card><div id="root"></div></ha-card>
      <dialog id="details"></dialog><dialog id="confirm"></dialog><dialog id="zoom" class="zoom"></dialog>`;
    this._root = this.shadowRoot.getElementById("root");
    this._details = this.shadowRoot.getElementById("details");
    this._confirm = this.shadowRoot.getElementById("confirm");
    this._zoomDialog = this.shadowRoot.getElementById("zoom");
    for (const node of [this._root, this._details, this._confirm, this._zoomDialog]) {
      node.addEventListener("click", (event) => this._onClick(event));
      node.addEventListener("change", (event) => this._onChange(event));
      node.addEventListener("pointermove", (event) => this._onPointer(event));
      node.addEventListener("pointerdown", (event) => this._onPointer(event));
      node.addEventListener("pointerleave", (event) => this._onPointerLeave(event), true);
    }
    this._details.addEventListener("close", () => {
      this._dialog = null;
    });
    this._zoomDialog.addEventListener("close", () => {
      this._zoom = null;
    });
    this._onWindowResize = () => this._renderZoom();
  }

  static getConfigElement() {
    return document.createElement(`${CARD_TYPE}-editor`);
  }

  static getStubConfig() {
    return { days: DEFAULT_CONFIG.days };
  }

  setConfig(config) {
    if (!config || typeof config !== "object") throw new Error("Invalid configuration");
    const previous = this._config.entry_id;
    this._config = { ...DEFAULT_CONFIG, ...config };
    if (previous !== this._config.entry_id) {
      this._data = this._emptyData();
      if (this._hass) this._load();
    }
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) {
      this._load();
      return;
    }
    if (this._watchedChanged()) {
      this._scheduleReload();
      this._render();
    }
  }

  get hass() {
    return this._hass;
  }

  getCardSize() {
    return 12;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  connectedCallback() {
    this._observer = new ResizeObserver((entries) => {
      const width = Math.round(entries[0].contentRect.width);
      if (Math.abs(width - this._width) > 8) {
        const days = this._days;
        this._width = width;
        if (days !== this._days) this._reloadHistory();
        else this._render();
      }
    });
    this._observer.observe(this);
    this._timer = setInterval(() => this._load({ quiet: true }), REFRESH_MS);
    window.addEventListener("resize", this._onWindowResize);
    if (this._hass && !this._data.loaded) this._load();
  }

  disconnectedCallback() {
    this._observer?.disconnect();
    clearInterval(this._timer);
    clearTimeout(this._reloadTimer);
    window.removeEventListener("resize", this._onWindowResize);
  }

  // ---------------------------------------------------------------- data

  _emptyData() {
    return {
      loaded: false,
      error: null,
      instances: null,
      cycles: null,
      slopes: null,
      preheats: [],
      history: null,
      detection: null,
      reread: null,
    };
  }

  get _t() {
    return translator(languageOf(this._hass));
  }

  get _lang() {
    return languageOf(this._hass);
  }

  get _tz() {
    return timeZoneOf(this._hass);
  }

  get _instance() {
    const instances = this._data.instances || [];
    if (this._config.entry_id) return instances.find((i) => i.entry_id === this._config.entry_id);
    return instances.find((i) => i.loaded) || instances[0];
  }

  get _isAdmin() {
    return this._hass?.user?.is_admin === true;
  }

  /** Whether the card is as narrow as a phone: the cycle table becomes a list. */
  get _narrow() {
    const width = this._width || this.clientWidth || window.innerWidth || NARROW_WIDTH;
    return width < NARROW_WIDTH;
  }

  /** Days of the timeline: the user's pick, else the configured period for this width. */
  get _days() {
    if (this._daysOverride) return this._daysOverride;
    return defaultDays({
      days: Number(this._config.days),
      daysNarrow: Number(this._config.days_narrow),
      narrow: this._narrow,
    });
  }

  get _today() {
    return dayKey(Date.now(), this._tz);
  }

  /** Period the timeline shows and the cycle list filters on by default. */
  _period(now = Date.now()) {
    const slot = toDate(this._state("next_schedule_time")?.state);
    return timelineWindow({
      days: this._days,
      anchor: this._anchor,
      now,
      timeZone: this._tz,
      nextSlot: slot ? slot.getTime() : null,
    });
  }

  _periodKey() {
    return `${this._days}|${this._anchor || "live"}`;
  }

  /** Scope of the cycle list: the period shown by default, everything without a timeline. */
  get _cycleScope() {
    const scope = this._scope || { kind: "period" };
    if (scope.kind === "period" && !this._config.show_timeline) return { kind: "all" };
    return scope;
  }

  _state(key) {
    const entityId = this._instance?.entities?.[key];
    return entityId ? this._hass?.states?.[entityId] : undefined;
  }

  _watchedChanged() {
    const instance = this._instance;
    if (!instance) return false;
    const ids = [...Object.values(instance.entities || {}), instance.climate_entity];
    let changed = false;
    for (const id of ids.filter(Boolean)) {
      const state = this._hass.states[id];
      if (this._watched.get(id) !== state) {
        this._watched.set(id, state);
        changed = true;
      }
    }
    return changed;
  }

  _scheduleReload() {
    clearTimeout(this._reloadTimer);
    this._reloadTimer = setTimeout(() => this._load({ quiet: true }), RELOAD_DEBOUNCE_MS);
  }

  async _load({ quiet = false } = {}) {
    if (!this._hass || this._loading) return;
    this._loading = true;
    try {
      const { instances } = await listInstances(this._hass);
      this._data.instances = instances;
      const instance = this._instance;
      if (instance?.loaded) {
        const id = instance.entry_id;
        const kept = this._data.history;
        const reuse = kept && !kept.live && kept.key === this._periodKey();
        const [cycles, slopes, preheats, history] = await Promise.all([
          getCycles(this._hass, id),
          getSlopes(this._hass, id),
          getPreheats(this._hass, id),
          reuse ? kept : this._loadHistory(instance),
        ]);
        Object.assign(this._data, {
          cycles,
          slopes,
          preheats: preheats.preheats,
          outcomes: preheats.outcomes || [],
          confidenceByMode: preheats.confidence_by_mode || {},
        });
        if (!history || history.key === this._periodKey()) this._data.history = history;
        if (this._source !== "stored") this._loadDetection({ quiet: true });
      }
      this._data.error = null;
      this._watchedChanged();
    } catch (err) {
      if (!quiet || !this._data.loaded) this._data.error = err?.message || String(err);
    } finally {
      this._data.loaded = true;
      this._loading = false;
      this._render();
    }
  }

  async _loadHistory(instance) {
    if (!this._config.show_timeline) return null;
    const climate = instance.climate_entity;
    const anticipated = instance.entities?.anticipated_start_time;
    const now = Date.now();
    const { start, end, live } = this._period(now);
    const key = this._periodKey();
    try {
      const result = await fetchHistory(
        this._hass,
        [climate, anticipated].filter(Boolean),
        start,
        Math.min(end, now),
      );
      return {
        key,
        live,
        climate: climateSeries(parseHistory(result, climate)),
        anticipations: anticipationsFromHistory(parseHistory(result, anticipated)),
      };
    } catch (_err) {
      return { key, live, climate: { room: [], setpoint: [] }, anticipations: [] };
    }
  }

  /** Load the history of a new period alone, keeping what is shown until it comes. */
  async _reloadHistory() {
    this._data.history = null;
    if (this._source !== "stored") this._loadDetection();
    this._render();
    const instance = this._instance;
    if (!this._hass || !instance?.loaded) return;
    const history = await this._loadHistory(instance);
    if (history && history.key === this._periodKey()) {
      this._data.history = history;
      this._render();
    }
  }

  _detectionKey() {
    return `${this._periodKey()}|${this._source}`;
  }

  /**
   * Detect the cycles of the period shown with the chosen mode, live from the recorder (#351).
   * A quiet refresh of a past period keeps what it has: its history does not change.
   */
  async _loadDetection({ quiet = false } = {}) {
    const instance = this._instance;
    if (!this._hass || !instance?.loaded || this._source === "stored") return;
    const key = this._detectionKey();
    const kept = this._data.detection;
    const now = Date.now();
    const period = this._period(now);
    if (quiet && kept?.key === key && (kept.loading || !period.live || now - kept.at < REFRESH_MS)) return;
    if (!quiet || kept?.key !== key) this._data.detection = { key, loading: true, at: now };
    const { start, end } = detectionRange(period, now);
    let next;
    try {
      const result = await detectCycles(this._hass, instance.entry_id, start, end, this._source);
      next = { key, loading: false, at: now, result };
    } catch (err) {
      next = { key, loading: false, at: now, error: err?.message || String(err) };
    }
    if (key !== this._detectionKey()) return;
    this._data.detection = next;
    this._render();
    this._renderDetails();
  }

  /** Cycles of a source, in the shape of the cycles command: stored, or detected live. */
  _cyclesOf(source) {
    if (source === "stored") return this._data.cycles;
    const detection = this._data.detection;
    return detection?.key === `${this._periodKey()}|${source}` ? detection.result || null : null;
  }

  _setSource(source) {
    if (source === this._source) return;
    this._source = source;
    this._shown = PAGE_SIZE;
    this._filter = "all";
    if (source !== "stored") this._loadDetection();
    this._render();
  }

  // ---------------------------------------------------------------- actions

  _onClick(event) {
    const target = event.target.closest("[data-action]");
    if (!target) return;
    const { action } = target.dataset;
    const handlers = {
      days: () => this._setDays(Number(target.dataset.days)),
      nav: () => this._navigate(Number(target.dataset.direction)),
      today: () => this._setAnchor(null),
      "pick-date": () => this._pickDate(target),
      zoom: () => this._openZoom(target.dataset.zoom),
      "more-info": () => this._moreInfo(target.dataset.entity),
      "pick-hour": () => this._pickHour(target, event),
      scope: () => this._setScope({ kind: target.dataset.scope }),
      filter: () => this._setFilter(target.dataset.filter),
      more: () => this._showMore(),
      open: () => this._openCycle(target.dataset.id, target.dataset.source),
      source: () => this._setSource(target.dataset.source),
      "close-dialog": () => target.closest("dialog").close(),
      exclude: () => this._toggleCycles([target.dataset.id], true),
      include: () => this._toggleCycles([target.dataset.id], false),
      "exclude-outdated": () => this._excludeOutdated(),
      reread: () => this._reread(target.dataset.start, target.dataset.end),
      "include-outdated": () => this._includeOutdated(),
      reset: () => this._askReset(),
      "learn-mode": () => this._askLearningMode(target.dataset.mode),
      "confirm-learn-mode": () => this._chooseLearningMode(target.dataset.mode),
      "confirm-reset": () => this._reset(),
    };
    handlers[action]?.();
  }

  _onChange(event) {
    if (event.target.name === "anchor" && event.target.value) this._setAnchor(event.target.value);
  }

  _setDays(days) {
    this._daysOverride = days;
    this._reloadHistory();
  }

  /** Show the period before or after the one shown; today's goes back to live. */
  _navigate(direction) {
    this._setAnchor(shiftAnchor({ anchor: this._anchor, days: this._days, direction, today: this._today }));
  }

  /** Show the period ending on a day ("YYYY-MM-DD"), or live (null, today or later). */
  _setAnchor(anchor) {
    const next = anchor && anchor < this._today ? anchor : null;
    if (next === this._anchor) return;
    this._anchor = next;
    this._shown = PAGE_SIZE;
    this._reloadHistory();
  }

  /** Open the browser's date picker; its input also opens it on a direct tap. */
  _pickDate(target) {
    const input = target.querySelector("input[type=date]");
    try {
      input?.showPicker();
    } catch (_err) {
      input?.focus();
    }
  }

  /** Open the Home Assistant more-info dialog of an entity: its history and details. */
  _moreInfo(entityId) {
    if (!entityId) return;
    this.dispatchEvent(
      new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }),
    );
  }

  /** List the cycles learned under the hour clicked on the slopes chart, every day. */
  _pickHour(target, event) {
    const model = this._charts.get(target.dataset.chart);
    const point = model && this._chartPoint(target, model, event.clientX, event.clientY);
    if (!point) return;
    const hour = hourAtX(point.x, model.width);
    const current = this._cycleScope;
    const same = current.kind === "hour" && current.hour === hour;
    if (this._zoom) this._zoomDialog.close();
    this._setScope(same ? { kind: "period" } : { kind: "hour", hour });
    if (!same) this.shadowRoot.getElementById("cycles")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  _setScope(scope) {
    this._scope = scope;
    this._shown = PAGE_SIZE;
    this._render();
  }

  _openZoom(chart) {
    this._zoom = chart;
    this._renderZoom();
    if (!this._zoomDialog.open) this._zoomDialog.showModal();
  }

  _setFilter(filter) {
    this._filter = filter;
    this._shown = PAGE_SIZE;
    this._render();
  }

  _showMore() {
    this._shown += PAGE_SIZE;
    this._render();
  }

  _toast(message) {
    this.dispatchEvent(
      new CustomEvent("hass-notification", {
        detail: { message },
        bubbles: true,
        composed: true,
      }),
    );
  }

  async _runAction(call, message) {
    if (this._busy) return;
    this._busy = true;
    this._render();
    try {
      this._toast(message(await call()));
    } catch (err) {
      this._toast(this._t("toast.failed", { error: err?.message || String(err) }));
    } finally {
      this._busy = false;
      await this._load({ quiet: true });
      this._renderDetails();
    }
  }

  _toggleCycles(ids, excluded) {
    const t = this._t;
    return this._runAction(
      () => setCyclesExcluded(this._hass, this._instance.entry_id, ids, excluded),
      ({ changed }) =>
        changed
          ? t(excluded ? "toast.excluded" : "toast.included", { count: changed })
          : t("toast.nothing"),
    );
  }

  _excludeOutdated() {
    const t = this._t;
    return this._runAction(
      () => excludeOutdatedCycles(this._hass, this._instance.entry_id),
      ({ excluded }) =>
        excluded ? t("toast.excluded", { count: excluded }) : t("toast.nothing"),
    );
  }

  /** Read days again from the recorder, and keep what it found under the period (#352). */
  async _reread(start, end) {
    if (this._busy) return;
    const t = this._t;
    const data = this._data;
    const key = this._periodKey();
    this._rereading = true;
    data.reread = null;
    try {
      await this._runAction(
        async () => {
          const report = await reextractCycles(this._hass, this._instance.entry_id, start, end);
          data.reread = { key, report };
          return report;
        },
        ({ found, added }) => t("reread.result", { found, added }),
      );
    } finally {
      this._rereading = false;
      this._render();
    }
  }

  _includeOutdated() {
    const ids = outdatedSummary(this._data.cycles?.cycles || []).excludedForFormat.map((c) => c.id);
    return this._toggleCycles(ids, false);
  }

  _askReset() {
    const t = this._t;
    this._confirm.innerHTML = `<div class="content"><h3>${esc(t("reset.title"))}</h3>
      <p>${esc(t("reset.text"))}</p></div>
      <div class="actions">
        <button class="action" data-action="close-dialog">${esc(t("action.cancel"))}</button>
        <button class="action danger primary" data-action="confirm-reset">${esc(t("reset.confirm"))}</button>
      </div>`;
    this._confirm.showModal();
  }

  /** Ask before learning from another mode: what was learned is learned again (#351). */
  _askLearningMode(mode) {
    const t = this._t;
    const name = t(`mode.${mode}`);
    this._confirm.innerHTML = `<div class="content"><h3>${esc(t("learn_mode.title", { mode: name }))}</h3>
      <p>${esc(t("learn_mode.text", { mode: name }))}</p></div>
      <div class="actions">
        <button class="action" data-action="close-dialog">${esc(t("action.cancel"))}</button>
        <button class="action primary" data-action="confirm-learn-mode" data-mode="${esc(mode)}">${esc(t("learn_mode.confirm"))}</button>
      </div>`;
    this._confirm.showModal();
  }

  async _chooseLearningMode(mode) {
    this._confirm.close();
    const t = this._t;
    await this._runAction(
      () => setLearningMode(this._hass, this._instance.entry_id, mode),
      ({ changed }) => (changed ? t("toast.learning_mode", { mode: t(`mode.${mode}`) }) : t("toast.nothing")),
    );
    this._data.detection = null;
    this._loadDetection();
  }

  async _reset() {
    this._confirm.close();
    const entityId = this._instance?.entities?.anticipated_start_time;
    try {
      await resetLearning(this._hass, entityId);
      this._toast(this._t("toast.reset"));
    } catch (err) {
      this._toast(this._t("toast.failed", { error: err?.message || String(err) }));
    }
    setTimeout(() => this._load({ quiet: true }), RESET_RELOAD_MS);
  }

  async _openCycle(id, source = "stored") {
    this._dialog = { id, source, points: null, loading: true };
    this._renderDetails();
    this._details.showModal();
    const cycle = this._cycleById(id);
    if (!cycle) return;
    const span = curveSpan(cycle);
    let points = [];
    try {
      const climate = this._instance.climate_entity;
      const result = await fetchHistory(this._hass, [climate], span.start, span.end);
      points = curvePoints(parseHistory(result, climate));
    } catch (_err) {
      points = [];
    }
    if (this._dialog?.id === id) {
      this._dialog = { id, source, points, loading: false };
      this._renderDetails();
    }
  }

  _cycleById(id, source = this._dialog?.source || "stored") {
    return (this._cyclesOf(source)?.cycles || []).find((c) => c.id === id);
  }

  // ---------------------------------------------------------------- rendering

  _render() {
    if (!this._root) return;
    const t = this._t;
    const instance = this._instance;
    let body;
    if (!this._data.loaded) body = `<p class="muted">${esc(t("msg.loading"))}</p>`;
    else if (this._data.error) body = `<p>${esc(t("msg.error", { error: this._data.error }))}</p>`;
    else if (!instance) body = `<p>${esc(t("msg.no_instance"))}</p>`;
    else if (!instance.loaded) body = `<p>${esc(t("msg.not_loaded"))}</p>`;
    else body = this._renderSections();
    const name = instance?.name || t("card.name");
    this._root.innerHTML = `<div class="header"><h1>${esc(name)}</h1>${this._renderStateChip()}</div>${body}`;
    this._renderZoom();
  }

  _renderStateChip() {
    const instance = this._instance;
    if (!instance?.loaded) return "";
    const switchState = this._state("enabled_switch")?.state;
    const enabled = switchState === undefined ? instance.enabled : switchState === "on";
    const state = deriveState({
      enabled,
      anticipatedStart: this._state("anticipated_start_time")?.state,
      nextSlot: this._state("next_schedule_time")?.state,
      now: Date.now(),
    });
    return `<span class="chip ${state}">${esc(this._t(`state.${state}`))}</span>`;
  }

  _renderSections() {
    const c = this._config;
    return [
      c.show_status ? this._renderStatus() : "",
      c.show_timeline ? this._renderTimeline() : "",
      c.show_slopes ? this._renderSlopes() : "",
      c.show_cycles ? this._renderCycles() : "",
      this._renderFooter(),
    ].join("");
  }

  /**
   * A status tile. With an entity it opens the Home Assistant more-info dialog (history and
   * details), with a cycle id the details of that cycle; else it only shows.
   */
  _tile(label, value, sub = "", { entity = null, cycle = null } = {}) {
    const inner = `<div class="label">${esc(label)}</div>
      <div class="value">${esc(value)}</div>${sub ? `<div class="sub">${esc(sub)}</div>` : ""}`;
    const entityId = entity ? this._instance?.entities?.[entity] : null;
    if (entityId) {
      return `<button class="tile clickable" data-action="more-info" data-entity="${esc(entityId)}" title="${esc(this._t("tile.open_history"))}">${icon("history")}${inner}</button>`;
    }
    if (cycle) {
      return `<button class="tile clickable" data-action="open" data-id="${esc(cycle)}" title="${esc(this._t("tile.open_cycle"))}">${inner}</button>`;
    }
    return `<div class="tile">${inner}</div>`;
  }

  _renderStatus() {
    const t = this._t;
    const { _lang: lang, _tz: tz } = this;
    const anticipated = this._state("anticipated_start_time");
    const attrs = anticipated?.attributes || {};
    const nextSlot = this._state("next_schedule_time")?.state;
    const contextual = this._state("contextual_slope");
    const hour = contextual?.attributes?.scheduled_hour;
    const last = lastCycle(this._data.cycles?.cycles || []);
    const globalLhs = this._data.slopes?.global_lhs ?? this._state("global_slope")?.state;
    const deadTime = this._state("dead_time")?.state;
    const confidenceState = this._state("confidence");
    const confidence = confidenceState?.state;
    const contextualValue = Number.isFinite(Number(contextual?.state))
      ? fmtSlope(contextual.state, lang)
      : "–";
    const tiles = [
      this._tile(t("tile.next_slot"), fmtWhen(nextSlot, lang, tz), fmtTemp(attrs.next_target_temperature, lang), {
        entity: "next_schedule_time",
      }),
      this._tile(
        t("tile.anticipated_start"),
        fmtWhen(anticipated?.state, lang, tz),
        Number.isFinite(attrs.anticipation_minutes)
          ? t("tile.anticipation", { duration: fmtDuration(attrs.anticipation_minutes) })
          : "",
        { entity: "anticipated_start_time" },
      ),
      this._tile(t("tile.global_slope"), fmtSlope(globalLhs, lang), "", { entity: "global_slope" }),
      this._tile(
        t("tile.contextual_slope", { hour: hour && hour !== "–" ? hour : "–" }),
        contextualValue,
        contextualValue === "–" ? t("tile.contextual_fallback") : "",
        { entity: "contextual_slope" },
      ),
      this._tile(
        t("tile.confidence"),
        fmtPercent(confidence, lang),
        this._confidenceDetail(confidenceState?.attributes || {}),
        { entity: "confidence" },
      ),
      this._lastPreheatTile(),
      this._tile(t("tile.dead_time"), fmtDuration(deadTime), "", { entity: "dead_time" }),
      this._tile(
        t("tile.last_cycle"),
        last ? fmtWhen(last.start_time, lang, tz) : "–",
        last ? `${fmtSlope(last.heating_slope, lang)} · ${t(`reason.${last.learning.reason}`)}` : "",
        { cycle: last?.id },
      ),
    ];
    const notices = [];
    const preheat = this._data.preheats?.[0];
    if (preheat) {
      const action = preheat.applied.preset || fmtTemp(preheat.applied.temperature, lang);
      notices.push(t("status.driving", { time: fmtTime(preheat.slot_time, lang, tz), action }));
    }
    if (attrs.scheduler_blocked) {
      notices.push(t("status.blocked", { entities: (attrs.blocked_schedulers || []).join(", ") }));
    }
    return `<section><h2>${esc(t("section.status"))}</h2><div class="tiles">${tiles.join("")}</div>
      ${notices.map((n) => `<div class="notice muted">${esc(n)}</div>`).join("")}</section>`;
  }

  /** Median arrival error and number of measured preheats under the confidence (#301). */
  _confidenceDetail(attrs) {
    const t = this._t;
    const count = Number(attrs.preheats_count);
    if (!Number.isFinite(count)) return "";
    if (count === 0) return t("tile.confidence_none");
    return t("tile.confidence_detail", {
      median: fmtDuration(attrs.median_error_minutes),
      count,
    });
  }

  /** How early or late the latest measured preheat arrived (#301), measured by the confidence. */
  _lastPreheatTile() {
    const t = this._t;
    const outcome = this._data.outcomes?.[0];
    const summary = arrivalSummary(outcome);
    const link = { entity: "confidence" };
    if (!summary) return this._tile(t("tile.last_preheat"), "–", t("arrival.none"), link);
    const value = t(`arrival.${summary.kind}`, { duration: fmtDuration(summary.minutes) });
    const when = fmtWhen(outcome.slot_time, this._lang, this._tz);
    const signed = `${summary.early ? "−" : "+"}${fmtDuration(summary.minutes)}`;
    let sub = when;
    if (summary.kind === "left_out") sub = t(`arrival.reason.${summary.reason}`);
    else if (summary.kind === "on_time") sub = `${when} · ${signed}`;
    return this._tile(t("tile.last_preheat"), value, sub, link);
  }

  _chartWidth() {
    return Math.max(280, (this._width || 600) - 32);
  }

  /** Width and height of a chart in the full-screen view. */
  _zoomSize() {
    return {
      width: Math.max(280, (window.innerWidth || 800) - DIALOG_PADDING_PX),
      height: Math.max(ZOOM_MIN_HEIGHT, (window.innerHeight || 600) - ZOOM_CHROME_PX),
    };
  }

  /** Label of a period: its day, or its first and last days. */
  _periodLabel(period) {
    const { _lang: lang, _tz: tz } = this;
    const last = period.live ? Date.now() : period.end - 1;
    if (dayKey(period.start, tz) === dayKey(last, tz)) return fmtDate(last, lang, tz);
    return `${fmtDate(period.start, lang, tz)} → ${fmtDate(last, lang, tz)}`;
  }

  _zoomButton(chart) {
    const label = esc(this._t("action.fullscreen"));
    return `<button class="icon-button" data-action="zoom" data-zoom="${chart}" title="${label}" aria-label="${label}">${icon("fullscreen")}</button>`;
  }

  /** Period buttons, previous and next, the date picker and the way back to live. */
  _renderPeriodNav(period) {
    const t = this._t;
    const days = this._days;
    const today = this._today;
    const buttons = PERIODS.map(
      (d) =>
        `<button data-action="days" data-days="${d}" aria-pressed="${d === days}">${esc(t(`period.${d}`))}</button>`,
    ).join("");
    const value = period.anchor || today;
    const min = addDays(today, -(this._data.cycles?.retention_days || 30));
    const previous = esc(t("nav.previous"));
    const next = esc(t("nav.next"));
    const live = period.live
      ? `<span class="live">${esc(t("nav.live"))}</span>`
      : `<button class="link" data-action="today">${esc(t("nav.today"))}</button>`;
    return `<div class="nav">
      <button class="icon-button" data-action="nav" data-direction="-1" title="${previous}" aria-label="${previous}">${icon("previous")}</button>
      <span class="date" data-action="pick-date" title="${esc(t("nav.pick_date"))}">${icon("calendar")}<span>${esc(this._periodLabel(period))}</span>
        <input type="date" name="anchor" value="${value}" min="${min}" max="${today}" aria-label="${esc(t("nav.pick_date"))}"></span>
      <button class="icon-button" data-action="nav" data-direction="1" title="${next}" aria-label="${next}"${period.live ? " disabled" : ""}>${icon("next")}</button>
      ${live}<span class="grow"></span><span class="segmented">${buttons}</span></div>`;
  }

  /** The timeline chart and its hover model, or a loading or empty note. */
  _timelineChart(key, period, { width, height }) {
    const t = this._t;
    const history = this._data.history;
    if (!history) return `<p class="muted">${esc(t("msg.loading"))}</p>`;
    const { _lang: lang, _tz: tz } = this;
    const now = Date.now();
    const anticipations = withCurrentAnticipation(
      history.anticipations,
      period.live ? this._state("anticipated_start_time") : null,
    ).map((a) => ({
      ...a,
      title: `${fmtTime(a.start, lang, tz)} → ${fmtDateTime(a.slot, lang, tz)} · ${fmtTemp(a.target, lang)}`,
    }));
    const shown = this._cyclesOf(this._source)?.cycles || [];
    const cycles = cycleBands(shown).map((band) => ({
      ...band,
      title: this._cycleTitle(this._cycleById(band.id, this._source)),
    }));
    const { room, setpoint } = history.climate;
    const series = { start: period.start, end: period.end, now, room, setpoint, cycles, anticipations };
    const chart = timelineSvg({ width, height, ...series, lang, timeZone: tz });
    this._charts.set(key, this._timelineModel({ width, height, ...series }));
    const empty = room.length ? "" : `<p class="muted small">${esc(t("timeline.no_history"))}</p>`;
    return `${this._chartBox(key, chart)}${empty}`;
  }

  _chartBox(key, chart, action = "") {
    const attrs = action ? ` data-action="${action}"` : "";
    return `<div class="chart-box" data-chart="${key}"${attrs}>${chart}<div class="overlay"></div></div>`;
  }

  /** What the timeline reads under the pointer: time, temperatures, cycle and anticipation. */
  _timelineModel({ width, height, start, end, now, room, setpoint, cycles, anticipations }) {
    const t = this._t;
    const { _lang: lang, _tz: tz } = this;
    const margin = TIMELINE_MARGIN;
    const [min, max] = timelineRange({ room, setpoint, anticipations });
    const geometry = { width, start, end, margin };
    const yOf = (v) => yOfValue(v, { height, margin, min, max });
    return {
      width,
      readout: (px) => {
        const moment = timeAtX(px, geometry);
        const r = timelineReadout({ t: moment, now, room, setpoint, cycles, anticipations });
        const lines = [`<strong>${esc(fmtDateTime(moment, lang, tz))}</strong>`];
        const dots = [];
        if (r.room !== null) {
          lines.push(this._readoutLine("line", `${t("legend.room")} ${fmtTemp(r.room, lang)}`));
          dots.push({ cls: "room", y: yOf(r.room) });
        }
        if (r.setpoint !== null) {
          lines.push(this._readoutLine("dash", `${t("legend.setpoint")} ${fmtTemp(r.setpoint, lang)}`));
          dots.push({ cls: "setpoint", y: yOf(r.setpoint) });
        }
        if (r.cycle) lines.push(this._readoutLine(r.cycle.used ? "used" : "unused", r.cycle.title));
        if (r.anticipation) lines.push(this._readoutLine("anticipation", r.anticipation.title));
        return { x: xOfTime(moment, geometry), top: margin.top, bottom: height - margin.bottom, dots, lines };
      },
    };
  }

  _readoutLine(key, text) {
    return `<i class="key ${key}"></i>${esc(text)}`;
  }

  _renderTimeline() {
    const t = this._t;
    const period = this._period();
    const header = `<h2><span class="grow">${esc(t("section.timeline"))}</span>${this._zoomButton("timeline")}</h2>`;
    const chart = this._timelineChart("timeline", period, { width: this._chartWidth(), height: TIMELINE_HEIGHT });
    return `<section>${header}${this._renderPeriodNav(period)}${chart}${this._timelineLegend()}</section>`;
  }

  _timelineLegend() {
    return this._legend([
      ["line", "legend.room"],
      ["dash", "legend.setpoint"],
      ["slot", "legend.slot"],
      ["anticipation", "legend.anticipation"],
      ["used", "legend.cycle_used"],
      ["unused", "legend.cycle_unused"],
      ["now", "legend.now"],
    ]);
  }

  _legend(items) {
    return `<div class="legend">${items
      .map(([key, label]) => `<span><i class="key ${key}"></i>${esc(this._t(label))}</span>`)
      .join("")}</div>`;
  }

  _cycleTitle(cycle) {
    const { _lang: lang, _tz: tz } = this;
    return `${fmtDateTime(cycle.start_time, lang, tz)} · ${fmtTemp(cycle.start_temp, lang)} → ${fmtTemp(cycle.end_temp, lang)} · ${fmtSlope(cycle.heating_slope, lang)} · ${this._t(`reason.${cycle.learning.reason}`)}`;
  }

  /** The slopes chart and its hover model; a click on an hour lists its cycles. */
  _slopesChart(key, { width, height }) {
    const t = this._t;
    const slopes = this._data.slopes;
    const lang = this._lang;
    const next = toDate(this._state("next_schedule_time")?.state);
    const scope = this._cycleScope;
    const tooltip = (h) =>
      t("slopes.tooltip", {
        hour: fmtHour(h.hour, lang),
        slope: Number.isFinite(h.learned_lhs) ? fmtSlope(h.learned_lhs, lang) : t("legend.global"),
        used: h.learnable_cycles,
        cycles: h.cycles,
      });
    const chart = hourlySvg({
      width,
      height,
      hours: slopes.hours,
      globalLhs: slopes.global_lhs,
      highlightHour: next ? contextualHour(next, this._tz) : null,
      selectedHour: scope.kind === "hour" ? scope.hour : null,
      lang,
      idPrefix: `ihp-${key}`,
      tooltip,
    });
    const margin = HOURLY_MARGIN;
    const slot = (width - margin.left - margin.right) / 24;
    this._charts.set(key, {
      width,
      readout: (px) => {
        const hour = hourAtX(px, width);
        const h = slopes.hours.find((item) => item.hour === hour);
        if (!h) return null;
        return {
          x: margin.left + (hour + 0.5) * slot,
          top: margin.top,
          bottom: height - margin.bottom,
          dots: [],
          lines: [esc(tooltip(h)), `<span class="muted">${esc(t("slopes.click_hint"))}</span>`],
        };
      },
    });
    return this._chartBox(key, chart, "pick-hour");
  }

  _renderSlopes() {
    const t = this._t;
    const slopes = this._data.slopes;
    if (!slopes) return "";
    const header = `<h2><span class="grow">${esc(t("section.slopes"))}</span>${this._zoomButton("slopes")}</h2>`;
    const chart = this._slopesChart("slopes", { width: this._chartWidth(), height: HOURLY_HEIGHT });
    return `<section>${header}${chart}${this._slopesNotes()}</section>`;
  }

  _slopesNotes() {
    const t = this._t;
    const slopes = this._data.slopes;
    const none = slopes.hours.some((h) => Number.isFinite(h.learned_lhs))
      ? ""
      : `<p class="muted small">${esc(t("slopes.none", { slope: fmtSlope(slopes.global_lhs, this._lang) }))}</p>`;
    const legend = this._legend([
      ["bar", "legend.learned"],
      ["rejected", "legend.rejected"],
      ["global", "legend.global"],
      ["next", "legend.next_hour"],
    ]);
    return `${none}${legend}<p class="muted small">${esc(t("slopes.click_hint"))}</p>`;
  }

  /** The full-screen view of a chart, sized to the window. */
  _renderZoom() {
    if (!this._zoom || !this._zoomDialog) return;
    const t = this._t;
    const size = this._zoomSize();
    let title;
    let body;
    if (this._zoom === "timeline") {
      const period = this._period();
      title = t("section.timeline");
      body = `${this._renderPeriodNav(period)}${this._timelineChart("timeline-zoom", period, size)}${this._timelineLegend()}`;
    } else {
      if (!this._data.slopes) return;
      title = t("section.slopes");
      body = `${this._slopesChart("slopes-zoom", size)}${this._slopesNotes()}`;
    }
    const close = esc(t("action.close"));
    this._zoomDialog.innerHTML = `<div class="zoom-head"><h3>${esc(this._instance?.name || "")} · ${esc(title)}</h3>
      <button class="icon-button" data-action="close-dialog" title="${close}" aria-label="${close}">${icon("close")}</button></div>
      <div class="zoom-body">${body}</div>`;
  }

  _renderCycles() {
    const t = this._t;
    if (!this._data.cycles) return "";
    const live = this._source !== "stored";
    const data = this._cyclesOf(this._source);
    const summary = data ? `<span class="muted small">${esc(t("cycles.summary", data.summary))}</span>` : "";
    const header = `<h2><span class="grow">${esc(t("section.cycles"))}</span>${summary}</h2>${this._renderSources()}`;
    if (live) {
      const detection = this._data.detection;
      if (detection?.error) {
        return `<section id="cycles">${header}<p>${esc(t("detect.error", { error: detection.error }))}</p></section>`;
      }
      if (!data) return `<section id="cycles">${header}<p class="muted">${esc(t("detect.loading"))}</p></section>`;
    }
    const comparison = live ? this._renderComparison(data) : "";
    if (!data.cycles.length) {
      const empty = live ? t("detect.empty", { period: this._periodLabel(this._period()) }) : t("cycles.empty");
      const reread = live ? "" : this._renderReread();
      return `<section id="cycles">${header}${comparison}<p class="muted">${esc(empty)}</p>${reread}</section>`;
    }
    const scope = live && this._cycleScope.kind === "all" ? { kind: "period" } : this._cycleScope;
    const scoped = cyclesInScope(data.cycles, scope, this._period());
    const regulation = filterCycles(scoped, "regulation").length;
    const filters = ["all", "unused", "outdated", "regulation"]
      .filter((f) => f !== "outdated" || data.summary.outdated > 0)
      .filter((f) => f !== "regulation" || regulation > 0 || this._filter === "regulation")
      .map(
        (f) =>
          `<button data-action="filter" data-filter="${f}" aria-pressed="${f === this._filter}">${esc(t(`filter.${f}`, { count: regulation }))}</button>`,
      )
      .join("");
    const cycles = newestFirst(filterCycles(scoped, this._filter));
    const page = cycles.slice(0, this._shown);
    const list = !page.length
      ? `<p class="muted">${esc(t("cycles.none_in_scope"))}</p>`
      : this._narrow
        ? this._renderCycleList(page)
        : this._renderCycleTable(page);
    const more =
      cycles.length > page.length
        ? `<div class="more"><button class="link" data-action="more">+ ${cycles.length - page.length}</button></div>`
        : "";
    const banner = live ? "" : this._renderOutdatedBanner(data.cycles);
    const footnote = live ? t("detect.note") : t("cycles.retention", { days: data.retention_days });
    return `<section id="cycles">${header}${comparison}${banner}
      ${this._renderScope(scope, cycles.length, live)}
      <div class="segmented" style="margin-bottom:8px">${filters}</div>${list}${more}
      ${live || scope.kind !== "period" ? "" : this._renderReread()}
      <p class="muted small">${esc(footnote)}</p></section>`;
  }

  /**
   * Which cycles the list shows: those IHP stored and learns from, or those a detection mode
   * finds live on the period shown (#351). Hidden when the device offers no mode to compare.
   */
  _renderSources() {
    const t = this._t;
    const detection = this._instance?.detection;
    if (!detection?.modes?.length) return "";
    const buttons = cycleSources(detection)
      .map((source) => {
        const label =
          source === "stored"
            ? t("source.stored_mode", { mode: t(`mode.${detection.learning_mode}`) })
            : t(`mode.${source}`);
        const title = source === "stored" ? t("source.stored_title") : t(`mode.${source}_title`);
        return `<button data-action="source" data-source="${esc(source)}" aria-pressed="${source === this._source}" title="${esc(title)}">${esc(label)}</button>`;
      })
      .join("");
    return `<div class="sources"><span class="muted small">${esc(t("source.label"))}</span><span class="segmented">${buttons}</span></div>`;
  }

  /** What each detection mode finds on the period shown, side by side (#351). */
  _renderComparison(data) {
    const t = this._t;
    const lang = this._lang;
    const rows = comparisonRows(data.summaries, data.learning_mode, this._data.confidenceByMode);
    if (!rows.length) return "";
    const admin = this._isAdmin;
    const columns = ["compare.mode", "compare.detected", "compare.used", "compare.slope", "compare.dead_time", "compare.arrivals", "compare.arrival_error"];
    const head = [...columns, ...(admin ? [""] : [])]
      .map((key, index) => `<th class="${index ? "num" : ""}">${key ? esc(t(key)) : ""}</th>`)
      .join("");
    const disabled = this._busy ? " disabled" : "";
    const body = rows
      .map((row) => {
        const learning = row.learning ? ` <span class="badge">${esc(t("compare.learning"))}</span>` : "";
        const reasons = Object.entries(row.reasons || {})
          .filter(([reason]) => reason !== "used")
          .map(([reason, count]) => `${t(`reason.${reason}`)} (${count})`)
          .join(" · ");
        return `<tr class="${row.mode === this._source ? "current" : ""}" title="${esc(reasons)}">
          <td>${esc(t(`mode.${row.mode}`))}${learning}</td>
          <td class="num">${row.total}</td>
          <td class="num">${row.used}</td>
          <td class="num">${esc(fmtSlope(row.median_slope, lang))}</td>
          <td class="num">${esc(fmtDuration(row.median_dead_time_minutes))}</td>
          <td class="num" title="${esc(t("compare.arrivals_title"))}">${row.arrivals ? esc(t("compare.arrivals_value", { count: row.arrivals.preheats_count, confidence: fmtPercent(row.arrivals.confidence === null ? null : row.arrivals.confidence * 100, lang) })) : "–"}</td>
          <td class="num" title="${esc(t("compare.arrival_error_title"))}">${esc(fmtDuration(row.arrivals?.median_error_minutes))}</td>
          ${admin ? `<td class="num">${row.learning ? "" : `<button class="link" data-action="learn-mode" data-mode="${esc(row.mode)}"${disabled}>${esc(t("compare.learn"))}</button>`}</td>` : ""}</tr>`;
      })
      .join("");
    return `<div class="comparison"><div class="muted small">${esc(t("compare.title", { period: this._periodLabel(this._period()) }))}</div>
      <table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
  }

  /** What the cycle list covers (period shown, an hour of day, everything) and how to change it. */
  _renderScope(scope, count, live = false) {
    const t = this._t;
    const timeline = this._config.show_timeline;
    let text;
    const actions = [];
    if (live && scope.kind === "period") {
      text = t("scope.detected", { period: this._periodLabel(this._period()), count });
    } else if (scope.kind === "hour") {
      text = t("scope.hour", { hour: fmtHour(scope.hour, this._lang), count });
      actions.push(timeline ? ["period", "scope.clear_hour"] : ["all", "scope.show_all"]);
    } else if (scope.kind === "period") {
      text = t("scope.period", { period: this._periodLabel(this._period()), count });
      actions.push(["all", "scope.show_all"]);
    } else {
      text = t("scope.all", { count });
      if (timeline) actions.push(["period", "scope.show_period"]);
    }
    const buttons = actions
      .map(([kind, label]) => `<button class="link" data-action="scope" data-scope="${kind}">${esc(t(label))}</button>`)
      .join("");
    return `<div class="scope${scope.kind === "hour" ? " hour" : ""}"><span>${esc(text)}</span>${buttons}</div>`;
  }

  /** Days as dates of Home Assistant: one, or the first and the last. */
  _daysLabel(start, end) {
    const zone = this._hass?.config?.time_zone;
    const label = (day) => fmtDate(dayStart(day, zone), this._lang, zone);
    return start === end ? label(start) : `${label(start)} → ${label(end)}`;
  }

  /**
   * Read the days of the period again (#352), for administrators: it brings back cycles a
   * failed extraction lost. Then what the last reading of this period found.
   */
  _renderReread() {
    if (!this._isAdmin || !this._config.show_timeline) return "";
    const range = rereadRange({
      period: this._period(),
      now: Date.now(),
      retentionDays: this._data.cycles?.retention_days || 30,
      timeZone: this._hass?.config?.time_zone,
    });
    if (!range) return "";
    const t = this._t;
    const label = t(this._rereading ? "reread.busy" : "reread.button");
    const disabled = this._busy ? " disabled" : "";
    return `<div class="reread"><button class="action" data-action="reread" data-start="${range.start}" data-end="${range.end}" title="${esc(t("reread.title"))}"${disabled}>${esc(label)}</button>
      <span class="muted small">${esc(this._daysLabel(range.start, range.end))}</span>${this._renderRereadReport()}</div>`;
  }

  _renderRereadReport() {
    const reread = this._data.reread;
    if (reread?.key !== this._periodKey()) return "";
    const t = this._t;
    const { found, added, failed_days: failed } = reread.report;
    const days = failed.map((day) => this._daysLabel(day, day)).join(", ");
    const failure = failed.length ? `<div class="failed">${esc(t("reread.failed", { days }))}</div>` : "";
    return `<div class="report small">${esc(t("reread.result", { found, added }))}${failure}</div>`;
  }

  _missingText(fields) {
    return fields.map((f) => this._t(`missing.${f}`)).join(", ");
  }

  _renderOutdatedBanner(cycles) {
    const t = this._t;
    const summary = outdatedSummary(cycles);
    const disabled = this._busy ? " disabled" : "";
    const parts = [];
    if (summary.pending.length) {
      const count = summary.pending.length;
      const button = this._isAdmin
        ? `<button class="action primary" data-action="exclude-outdated"${disabled}>${esc(t("outdated.exclude", { count }))}</button>`
        : `<span class="muted small">${esc(t("msg.admin_only"))}</span>`;
      parts.push(`<div class="banner"><strong>${esc(t("outdated.title", { count }))}</strong>
        <p>${esc(t("outdated.text", { fields: this._missingText(summary.missing) }))}</p>${button}</div>`);
    }
    if (summary.excludedForFormat.length) {
      const button = this._isAdmin
        ? `<button class="link" data-action="include-outdated"${disabled}>${esc(t("outdated.include"))}</button>`
        : "";
      parts.push(`<div class="banner info"><p>${esc(t("outdated.excluded", { count: summary.excludedForFormat.length }))}</p>${button}</div>`);
    }
    return parts.join("");
  }

  _statusCell(cycle) {
    const t = this._t;
    const badge = cycle.outdated_format
      ? `<span class="badge" title="${esc(t("badge.outdated_title", { fields: this._missingText(cycle.missing_information) }))}">${esc(t("badge.outdated"))}</span>`
      : "";
    return `<span class="status"><i class="dot${cycle.learning.used ? " used" : ""}"></i>${esc(t(`reason.${cycle.learning.reason}`))}</span>${badge}`;
  }

  _renderCycleTable(cycles) {
    const t = this._t;
    const { _lang: lang, _tz: tz } = this;
    const head = [
      ["col.start", ""],
      ["col.duration", "num"],
      ["col.temps", "num"],
      ["col.target", "num"],
      ["col.slope", "num"],
      ["col.dead_time", "num"],
      ["col.outdoor", "num"],
      ["col.learning", ""],
    ]
      .map(([key, cls]) => `<th class="${cls}">${esc(t(key))}</th>`)
      .join("");
    const rows = cycles
      .map(
        (c) => `<tr class="row${c.learning.used ? "" : " not-used"}" data-action="open" data-source="${esc(this._source)}" data-id="${esc(c.id)}">
          <td>${esc(fmtDateTime(c.start_time, lang, tz))}</td>
          <td class="num">${esc(fmtDuration(c.duration_minutes))}</td>
          <td class="num">${esc(fmtNumber(c.start_temp, 1, lang))} → ${esc(fmtTemp(c.end_temp, lang))}</td>
          <td class="num">${esc(fmtTemp(c.target_temp, lang))}</td>
          <td class="num">${esc(fmtSlope(c.heating_slope, lang))}</td>
          <td class="num">${esc(fmtDuration(c.dead_time_minutes))}</td>
          <td class="num">${esc(fmtTemp(c.avg_outdoor_temp, lang))}</td>
          <td>${this._statusCell(c)}</td></tr>`,
      )
      .join("");
    return `<table><thead><tr>${head}</tr></thead><tbody>${rows}</tbody></table>`;
  }

  _renderCycleList(cycles) {
    const { _lang: lang, _tz: tz } = this;
    const items = cycles
      .map(
        (c) => `<li class="row" data-action="open" data-source="${esc(this._source)}" data-id="${esc(c.id)}">
          <div class="line1"><span>${esc(fmtDateTime(c.start_time, lang, tz))}</span>
            <strong>${esc(fmtSlope(c.heating_slope, lang))}</strong></div>
          <div class="line2">${esc(fmtNumber(c.start_temp, 1, lang))} → ${esc(fmtTemp(c.end_temp, lang))} · ${esc(fmtDuration(c.duration_minutes))}</div>
          <div class="line2">${this._statusCell(c)}</div></li>`,
      )
      .join("");
    return `<ul class="cycles">${items}</ul>`;
  }

  _renderFooter() {
    const t = this._t;
    const reset = this._isAdmin
      ? `<button class="action danger" data-action="reset">${esc(t("action.reset"))}</button>`
      : "";
    return `<div class="footer"><span class="muted small">${esc(t("msg.config_hint"))}</span>${reset}</div>`;
  }

  _yesNo(value) {
    if (value === true) return this._t("value.yes");
    if (value === false) return this._t("value.no");
    return this._t("value.not_recorded");
  }

  _renderDetails() {
    if (!this._dialog) return;
    const t = this._t;
    const { _lang: lang, _tz: tz } = this;
    const cycle = this._cycleById(this._dialog.id);
    if (!cycle) {
      this._details.innerHTML = `<div class="content"><p>${esc(t("msg.loading"))}</p></div>`;
      return;
    }
    const hour = this._data.slopes?.hours?.[cycle.contextual_hour];
    const outdated = cycle.outdated_format;
    const notRecorded = (value, text) => (value === null && outdated ? t("value.not_recorded") : text);
    const values = [
      ["field.start", fmtDateTime(cycle.start_time, lang, tz)],
      ["field.end", fmtDateTime(cycle.end_time, lang, tz)],
      ["field.duration", fmtDuration(cycle.duration_minutes)],
      ["field.start_temp", fmtTemp(cycle.start_temp, lang)],
      ["field.end_temp", fmtTemp(cycle.end_temp, lang)],
      ["field.target", fmtTemp(cycle.target_temp, lang)],
      ["field.delta", fmtTemp(cycle.temp_delta, lang, 2)],
      ["field.slope", fmtSlope(cycle.heating_slope, lang)],
      ["field.dead_time", fmtDuration(cycle.dead_time_minutes)],
      ["field.dead_time_end_temp", notRecorded(cycle.dead_time_end_temp, fmtTemp(cycle.dead_time_end_temp, lang, 2))],
      ["field.outdoor", fmtTemp(cycle.avg_outdoor_temp, lang)],
      ["field.disturbed", this._yesNo(cycle.disturbed)],
      ["field.heating_phase", this._yesNo(cycle.heating_phase_observed)],
      ["field.slot", notRecorded(cycle.scheduled_slot_time, cycle.scheduled_slot_time ? fmtTime(cycle.scheduled_slot_time, lang, tz) : t("value.none"))],
      ["field.plateau", notRecorded(cycle.plateau_start_time, cycle.plateau_start_time ? `${fmtTime(cycle.plateau_start_time, lang, tz)} · ${fmtTemp(cycle.plateau_start_temp, lang)}` : t("value.none"))],
      ["field.hour", fmtHour(cycle.contextual_hour, lang)],
      ["field.hour_slope", hour && Number.isFinite(hour.learned_lhs) ? fmtSlope(hour.learned_lhs, lang) : `${t("legend.global")} (${fmtSlope(this._data.slopes?.global_lhs, lang)})`],
      ["field.learning", t(`reason.${cycle.learning.reason}`)],
      ...this._fitValues(cycle.fit),
    ]
      .map(([key, value]) => `<div><dt>${esc(t(key))}</dt><dd>${esc(value)}</dd></div>`)
      .join("");
    const { points, loading } = this._dialog;
    const width = Math.min(680, (window.innerWidth || 720) - 60);
    const curve = cycleCurveSvg({ width, cycle, points: points || [], lang, timeZone: tz });
    this._charts.set("curve", this._curveModel(cycle, points || [], width));
    const curveNote = loading
      ? t("details.curve_loading")
      : points?.length
        ? ""
        : t("details.no_curve");
    const notes = [t(`details.explain.${cycle.learning.reason}`, { hour: fmtHour(cycle.contextual_hour, lang) })];
    if (outdated) notes.push(t("details.outdated", { fields: this._missingText(cycle.missing_information) }));
    if (cycle.exclusion_reason === "outdated_format") notes.push(t("details.excluded_outdated"));
    const live = this._dialog.source && this._dialog.source !== "stored";
    if (live) notes.push(t("details.detected_live", { mode: t(`mode.${this._dialog.source}`) }));
    const toggle = live
      ? ""
      : !this._isAdmin
      ? `<span class="muted small">${esc(t("msg.admin_only"))}</span>`
      : cycle.excluded
        ? `<button class="action" data-action="include" data-id="${esc(cycle.id)}"${this._busy ? " disabled" : ""}>${esc(t("action.include"))}</button>`
        : `<button class="action danger" data-action="exclude" data-id="${esc(cycle.id)}"${this._busy ? " disabled" : ""}>${esc(t("action.exclude"))}</button>`;
    this._details.innerHTML = `<div class="content">
        <h3>${esc(t("details.title", { date: fmtDateTime(cycle.start_time, lang, tz) }))}</h3>
        ${this._chartBox("curve", curve)}
        ${curveNote ? `<p class="muted small">${esc(curveNote)}</p>` : ""}
        ${this._legend([["line", "legend.room"], ["deadtime", "legend.dead_time"], ["fitted", "legend.fitted"], ["dash", "legend.target"]])}
        ${notes.map((n) => `<p class="explain">${esc(n)}</p>`).join("")}
        <dl class="values">${values}</dl></div>
      <div class="actions">${toggle}
        <button class="action" data-action="close-dialog">${esc(t("action.close"))}</button></div>`;
  }

  /** Quality of the model fitted on the rise of a cycle detected from it (#351). */
  _fitValues(fit) {
    if (!fit) return [];
    const lang = this._lang;
    return [
      ["field.fit_rmse", fmtTemp(fit.rmse, lang, 3)],
      ["field.fit_r_squared", fmtNumber(fit.r_squared, 3, lang)],
      ["field.fit_pre_slope", fmtSlope(fit.pre_slope, lang)],
      ["field.fit_points", String(fit.points)],
    ];
  }

  /** What a cycle curve reads under the pointer: time, room temperature and target. */
  _curveModel(cycle, points, width) {
    const t = this._t;
    const { _lang: lang, _tz: tz } = this;
    const height = CURVE_HEIGHT;
    const margin = CURVE_MARGIN;
    const span = curveSpan(cycle);
    const curve = curveSeries(cycle, points);
    const [min, max] = curveRange(cycle, curve);
    const geometry = { width, start: span.start, end: span.end, margin };
    return {
      width,
      readout: (px) => {
        const moment = timeAtX(px, geometry);
        const temp = valueAt(curve, moment, { step: points.length > 0 });
        const lines = [`<strong>${esc(fmtTime(moment, lang, tz))}</strong>`];
        const dots = [];
        if (temp !== null) {
          lines.push(this._readoutLine("line", `${t("legend.room")} ${fmtTemp(temp, lang, 2)}`));
          dots.push({ cls: "room", y: yOfValue(temp, { height, margin, min, max }) });
        }
        lines.push(this._readoutLine("dash", `${t("legend.target")} ${fmtTemp(cycle.target_temp, lang)}`));
        return { x: xOfTime(moment, geometry), top: margin.top, bottom: height - margin.bottom, dots, lines };
      },
    };
  }

  // ---------------------------------------------------------------- hover

  /** Pointer position over the chart of a box, in the chart's SVG units. */
  _chartPoint(box, model, clientX, clientY) {
    const svg = box.querySelector("svg.chart");
    const rect = svg?.getBoundingClientRect();
    if (!rect?.width) return null;
    const scale = rect.width / model.width;
    const boxRect = box.getBoundingClientRect();
    return {
      x: (clientX - rect.left) / scale,
      y: (clientY - rect.top) / scale,
      scale,
      offsetX: rect.left - boxRect.left,
      offsetY: rect.top - boxRect.top,
    };
  }

  _onPointer(event) {
    const box = event.target.closest?.(".chart-box[data-chart]");
    if (!box) return;
    const model = this._charts.get(box.dataset.chart);
    const point = model && this._chartPoint(box, model, event.clientX, event.clientY);
    if (point) this._drawReadout(box, model.readout(point.x), point);
  }

  /** Hide the readout when a mouse leaves a chart; a finger's stays until the next touch. */
  _onPointerLeave(event) {
    const box = event.target;
    if (!(box instanceof Element) || !box.matches(".chart-box[data-chart]")) return;
    if (event.pointerType === "touch") return;
    const overlay = box.querySelector(".overlay");
    if (overlay) overlay.innerHTML = "";
  }

  /** Draw a readout over a chart: a cursor line, a dot on each curve and their values. */
  _drawReadout(box, readout, { scale, offsetX, offsetY }) {
    const overlay = box.querySelector(".overlay");
    if (!overlay) return;
    if (!readout) {
      overlay.innerHTML = "";
      return;
    }
    const x = offsetX + readout.x * scale;
    const top = offsetY + readout.top * scale;
    const height = (readout.bottom - readout.top) * scale;
    const dots = readout.dots
      .map((d) => `<i class="mark ${d.cls}" style="left:${x.toFixed(1)}px;top:${(offsetY + d.y * scale).toFixed(1)}px"></i>`)
      .join("");
    const right = x > box.clientWidth / 2;
    const place = right ? `right:${(box.clientWidth - x + 10).toFixed(1)}px` : `left:${(x + 10).toFixed(1)}px`;
    overlay.innerHTML = `<i class="cursor" style="left:${x.toFixed(1)}px;top:${top.toFixed(1)}px;height:${height.toFixed(1)}px"></i>${dots}
      <div class="tip" style="${place};top:${top.toFixed(1)}px">${readout.lines.map((l) => `<div>${l}</div>`).join("")}</div>`;
  }
}

if (!customElements.get(CARD_TYPE)) {
  customElements.define(CARD_TYPE, IntelligentHeatingPilotCard);
  window.customCards = window.customCards || [];
  const t = translator(navigator.language);
  window.customCards.push({
    type: CARD_TYPE,
    name: t("card.name"),
    description: t("card.description"),
    preview: false,
    documentationURL:
      "https://github.com/RastaChaum/Intelligent-Heating-Pilot/blob/main/docs/users/CARD.md",
  });
}
