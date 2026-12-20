// Visual editor of the IHP card (#329): which device, which timeline period, which sections.
// No IHP setting here: they stay in the integration options.

import { listInstances } from "./ihp-api.js";
import { esc, languageOf } from "./ihp-format.js";
import { translator } from "./ihp-i18n.js";

const CARD_TYPE = "intelligent-heating-pilot-card";
const SECTIONS = ["status", "timeline", "slopes", "cycles"];
const PERIODS = [1, 3, 7];
const DEFAULT_DAYS = 3;
const DEFAULT_DAYS_NARROW = 1;
const SECTION_TITLES = {
  status: "section.status",
  timeline: "section.timeline",
  slopes: "section.slopes",
  cycles: "section.cycles",
};

const EDITOR_STYLES = `
:host { display: block; }
label { display: block; font-size: 0.9em; color: var(--secondary-text-color); margin: 12px 0 4px; }
select { width: 100%; padding: 8px; border-radius: 6px; font: inherit;
  border: 1px solid var(--divider-color, #ccc); background: var(--card-background-color, #fff);
  color: var(--primary-text-color); }
.checks { display: grid; grid-template-columns: repeat(auto-fill, minmax(160px, 1fr)); gap: 6px; }
.checks label { display: flex; align-items: center; gap: 6px; margin: 0;
  color: var(--primary-text-color); }
p.hint { font-size: 0.85em; color: var(--secondary-text-color); margin-top: 16px; }
`;

class IntelligentHeatingPilotCardEditor extends HTMLElement {
  constructor() {
    super();
    this._config = {};
    this._instances = null;
    this.attachShadow({ mode: "open" });
    this.shadowRoot.addEventListener("change", (event) => this._onChange(event));
  }

  setConfig(config) {
    this._config = { ...config };
    this._render();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._loadInstances();
  }

  async _loadInstances() {
    try {
      this._instances = (await listInstances(this._hass)).instances;
    } catch (_err) {
      this._instances = [];
    }
    this._render();
  }

  _onChange(event) {
    const { name, value, checked, type } = event.target;
    if (!name) return;
    const config = { ...this._config, type: `custom:${CARD_TYPE}` };
    if (type === "checkbox") config[name] = checked;
    else if (name === "days" || name === "days_narrow") config[name] = Number(value);
    else if (value) config[name] = value;
    else delete config[name];
    this._config = config;
    this.dispatchEvent(
      new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }),
    );
  }

  _render() {
    const t = translator(languageOf(this._hass));
    const instances = this._instances || [];
    const current = this._config.entry_id || instances[0]?.entry_id || "";
    const options = instances
      .map(
        (i) =>
          `<option value="${esc(i.entry_id)}"${i.entry_id === current ? " selected" : ""}>${esc(i.name)}${i.climate_entity ? ` (${esc(i.climate_entity)})` : ""}</option>`,
      )
      .join("");
    const periods = (selected) =>
      PERIODS.map(
        (d) => `<option value="${d}"${d === selected ? " selected" : ""}>${esc(t(`period.${d}`))}</option>`,
      ).join("");
    const checks = SECTIONS.map((section) => {
      const name = `show_${section}`;
      const checked = this._config[name] !== false ? " checked" : "";
      return `<label><input type="checkbox" name="${name}"${checked}>${esc(t(SECTION_TITLES[section]))}</label>`;
    }).join("");
    this.shadowRoot.innerHTML = `<style>${EDITOR_STYLES}</style>
      <label for="entry">${esc(t("editor.instance"))}</label>
      <select id="entry" name="entry_id">${options || `<option value="">${esc(t("msg.no_instance"))}</option>`}</select>
      <label for="days">${esc(t("editor.days"))}</label>
      <select id="days" name="days">${periods(this._config.days ?? DEFAULT_DAYS)}</select>
      <label for="days_narrow">${esc(t("editor.days_narrow"))}</label>
      <select id="days_narrow" name="days_narrow">${periods(this._config.days_narrow ?? DEFAULT_DAYS_NARROW)}</select>
      <label>${esc(t("editor.sections"))}</label>
      <div class="checks">${checks}</div>
      <p class="hint">${esc(t("editor.hint"))}</p>`;
  }
}

if (!customElements.get(`${CARD_TYPE}-editor`)) {
  customElements.define(`${CARD_TYPE}-editor`, IntelligentHeatingPilotCardEditor);
}
