// Styles of the IHP card (#329). Colors come from the Home Assistant theme variables, so the
// card follows light and dark themes.

export const CARD_STYLES = `
:host {
  --ihp-room: var(--primary-color, #03a9f4);
  --ihp-setpoint: var(--state-climate-heat-color, #ff8100);
  --ihp-used: var(--success-color, #43a047);
  --ihp-unused: var(--warning-color, #ffa600);
  --ihp-anticipation: var(--state-climate-heat-color, #ff8100);
  --ihp-now: var(--error-color, #db4437);
  --ihp-muted: var(--secondary-text-color, #727272);
  --ihp-divider: var(--divider-color, rgba(127, 127, 127, 0.25));
  --ihp-surface: var(--secondary-background-color, rgba(127, 127, 127, 0.08));
  display: block;
}
ha-card { padding: 16px; overflow: hidden; }
.header { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 12px; }
.header h1 { font-size: 1.25em; font-weight: 500; margin: 0; flex: 1; min-width: 0; }
.chip { border-radius: 999px; padding: 2px 10px; font-size: 0.85em; font-weight: 500;
  background: var(--ihp-surface); color: var(--primary-text-color); white-space: nowrap; }
.chip.preheating { background: color-mix(in srgb, var(--ihp-anticipation) 22%, transparent); }
.chip.disabled { color: var(--ihp-muted); }
section { margin-top: 18px; }
section > h2 { font-size: 1em; font-weight: 500; margin: 0 0 8px; display: flex;
  align-items: center; gap: 8px; flex-wrap: wrap; }
section > h2 .grow { flex: 1; }
.muted { color: var(--ihp-muted); }
.small { font-size: 0.85em; }
.tiles { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; }
.tile { background: var(--ihp-surface); border-radius: 10px; padding: 8px 10px; min-width: 0; }
.tile .label { font-size: 0.8em; color: var(--ihp-muted); }
.tile .value { font-size: 1.15em; font-weight: 500; margin-top: 2px; overflow-wrap: anywhere; }
.tile .sub { font-size: 0.8em; color: var(--ihp-muted); margin-top: 2px; }
.notice { margin-top: 8px; font-size: 0.9em; }
.option { display: flex; align-items: flex-start; gap: 8px; cursor: pointer; }
.option .small { display: block; margin-top: 4px; }
button.tile { font: inherit; color: inherit; text-align: left; border: 0; cursor: pointer;
  position: relative; width: 100%; }
button.tile:hover { background: color-mix(in srgb, var(--primary-color) 10%, var(--ihp-surface)); }
button.tile:focus-visible, .icon-button:focus-visible, .date:focus-within {
  outline: 2px solid var(--primary-color); outline-offset: 1px; }
button.tile .icon { position: absolute; top: 6px; right: 6px; width: 14px; height: 14px;
  fill: var(--ihp-muted); opacity: 0.6; }
.icon { width: 20px; height: 20px; fill: currentColor; flex: none; }
.icon-button { display: inline-flex; align-items: center; justify-content: center; border: 0;
  background: none; color: var(--primary-text-color); border-radius: 50%; width: 32px;
  height: 32px; padding: 0; cursor: pointer; }
.icon-button:hover { background: var(--ihp-surface); }
.icon-button:disabled { opacity: 0.35; cursor: default; background: none; }
.nav { display: flex; align-items: center; gap: 4px 6px; flex-wrap: wrap; margin-bottom: 6px; }
.nav .grow { flex: 1; }
.nav .date { position: relative; display: inline-flex; align-items: center; gap: 6px;
  border: 1px solid var(--ihp-divider); border-radius: 8px; padding: 3px 10px; cursor: pointer;
  font-size: 0.9em; white-space: nowrap; }
.nav .date .icon { width: 16px; height: 16px; fill: var(--ihp-muted); }
.nav .date input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0;
  cursor: pointer; border: 0; padding: 0; margin: 0; }
.nav .live { font-size: 0.85em; color: var(--ihp-used); display: inline-flex; align-items: center;
  gap: 5px; }
.nav .live::before { content: ""; width: 7px; height: 7px; border-radius: 50%;
  background: var(--ihp-used); }
.chart-box { width: 100%; position: relative; }
.chart-box[data-chart] svg { touch-action: pan-y; }
.chart-box[data-action] { cursor: pointer; }
.overlay { position: absolute; inset: 0; pointer-events: none; }
.overlay .cursor { position: absolute; width: 0; border-left: 1px solid var(--primary-text-color);
  opacity: 0.55; }
.overlay .mark { position: absolute; width: 8px; height: 8px; margin: -5px 0 0 -5px;
  border-radius: 50%; border: 1px solid var(--card-background-color, #fff); background: var(--ihp-room); }
.overlay .mark.setpoint { background: var(--ihp-setpoint); }
.overlay .tip { position: absolute; max-width: min(280px, 70%); padding: 6px 8px; border-radius: 8px;
  font-size: 0.8em; line-height: 1.45; background: var(--card-background-color, #fff);
  color: var(--primary-text-color); border: 1px solid var(--ihp-divider);
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.18); }
.overlay .tip div { display: flex; align-items: center; gap: 6px; }
.overlay .tip .key { flex: none; }
.scope { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; font-size: 0.9em;
  margin-bottom: 8px; }
.scope.hour { border-left: 3px solid var(--ihp-anticipation); padding-left: 8px; }
.sources { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 10px; margin-bottom: 10px; }
.comparison { background: var(--ihp-surface); border-radius: 8px; padding: 8px 10px;
  margin-bottom: 10px; }
.comparison { overflow-x: auto; }
.comparison table { margin-top: 4px; }
.comparison td, .comparison th { border-bottom: 0; padding: 3px 6px; }
.comparison tr.current td { font-weight: 600; }
svg.chart { display: block; overflow: visible; }
svg .grid { stroke: var(--ihp-divider); stroke-width: 1; }
svg .axis { fill: var(--ihp-muted); font-size: 10px; }
svg .room { fill: none; stroke: var(--ihp-room); stroke-width: 2; stroke-linejoin: round; }
svg .room.stored { stroke-dasharray: 2 3; }
svg .setpoint { fill: none; stroke: var(--ihp-setpoint); stroke-width: 1.5; stroke-dasharray: 5 3; }
svg .band.used { fill: var(--ihp-used); opacity: 0.16; }
svg .band.unused { fill: var(--ihp-unused); opacity: 0.22; }
svg .anticipation { fill: var(--ihp-anticipation); opacity: 0.85; }
svg .anticipation.planned { opacity: 0.4; }
svg .slot { fill: var(--primary-text-color); }
svg .slot.planned { fill: none; stroke: var(--primary-text-color); stroke-width: 1.2; }
svg .now { stroke: var(--ihp-now); stroke-width: 1.2; stroke-dasharray: 3 3; }
svg .bar { fill: var(--ihp-room); }
svg .bar.next { fill: var(--ihp-anticipation); }
svg .bar.rejected { stroke: var(--ihp-unused); stroke-width: 1; }
svg .bar.empty { fill: var(--ihp-divider); }
svg .bar.selected { stroke: var(--primary-text-color); stroke-width: 1.5; }
svg .column.selected { fill: var(--ihp-anticipation); opacity: 0.14; }
svg .hatch { stroke: var(--ihp-unused); stroke-width: 2; }
svg .global { stroke: var(--primary-text-color); stroke-width: 1.2; stroke-dasharray: 6 4; }
svg .target { stroke: var(--ihp-setpoint); stroke-width: 1.2; stroke-dasharray: 5 3; }
svg .fitted { stroke: var(--primary-text-color); stroke-width: 1.5; stroke-dasharray: 1 3;
  stroke-linecap: round; }
svg .deadtime { fill: var(--ihp-muted); opacity: 0.15; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 14px; font-size: 0.8em;
  color: var(--ihp-muted); margin-top: 6px; }
.legend span { display: inline-flex; align-items: center; gap: 5px; }
.key { display: inline-block; width: 14px; height: 10px; border-radius: 2px; }
.key.line { height: 0; border-top: 2px solid var(--ihp-room); border-radius: 0; }
.key.dash { height: 0; border-top: 2px dashed var(--ihp-setpoint); border-radius: 0; }
.key.global { height: 0; border-top: 2px dashed var(--primary-text-color); border-radius: 0; }
.key.used { background: var(--ihp-used); opacity: 0.5; }
.key.unused { background: var(--ihp-unused); opacity: 0.6; }
.key.anticipation { background: var(--ihp-anticipation); }
.key.slot { width: 8px; height: 8px; transform: rotate(45deg); background: var(--primary-text-color); }
.key.bar { background: var(--ihp-room); }
.key.next { background: var(--ihp-anticipation); }
.key.rejected { background: repeating-linear-gradient(45deg, var(--ihp-unused) 0 2px,
  transparent 2px 5px); border: 1px solid var(--ihp-unused); }
.key.now { height: 10px; width: 0; border-left: 2px dashed var(--ihp-now); border-radius: 0; }
.key.deadtime { background: var(--ihp-muted); opacity: 0.3; }
.key.fitted { height: 0; border-top: 2px dotted var(--primary-text-color); border-radius: 0; }
.segmented { display: inline-flex; border: 1px solid var(--ihp-divider); border-radius: 8px;
  overflow: hidden; }
.segmented button { border: 0; background: transparent; color: var(--primary-text-color);
  padding: 3px 10px; font: inherit; font-size: 0.85em; cursor: pointer; }
.segmented button[aria-pressed="true"] { background: var(--ihp-surface); font-weight: 600; }
button.action, button.link { font: inherit; cursor: pointer; border-radius: 8px; }
button.action { border: 1px solid var(--primary-color); background: transparent;
  color: var(--primary-color); padding: 6px 12px; }
button.action.primary { background: var(--primary-color);
  color: var(--text-primary-color, #fff); }
button.action.danger { border-color: var(--error-color); color: var(--error-color); }
button.action.danger.primary { background: var(--error-color); color: #fff; }
button.action:disabled { opacity: 0.5; cursor: default; }
button.link { border: 0; background: none; color: var(--primary-color); padding: 0; }
.banner { border-left: 4px solid var(--ihp-unused); background: color-mix(in srgb,
  var(--ihp-unused) 12%, transparent); border-radius: 6px; padding: 10px 12px; margin-bottom: 10px; }
.banner.info { border-left-color: var(--ihp-muted); background: var(--ihp-surface); }
.banner p { margin: 4px 0 8px; font-size: 0.9em; }
.banner strong { display: block; }
table { width: 100%; border-collapse: collapse; font-size: 0.88em; }
th { text-align: left; font-weight: 500; color: var(--ihp-muted);
  border-bottom: 1px solid var(--ihp-divider); padding: 4px 6px; white-space: nowrap; }
td { border-bottom: 1px solid var(--ihp-divider); padding: 6px; vertical-align: middle; }
td.num, th.num { text-align: right; white-space: nowrap; }
tr.row { cursor: pointer; }
tr.row:hover, li.row:hover { background: var(--ihp-surface); }
tr.row.not-used td { color: var(--ihp-muted); }
ul.cycles { list-style: none; padding: 0; margin: 0; }
li.row { border-bottom: 1px solid var(--ihp-divider); padding: 8px 4px; cursor: pointer; }
li.row .line1 { display: flex; justify-content: space-between; gap: 8px; }
li.row .line2 { font-size: 0.85em; color: var(--ihp-muted); margin-top: 2px; }
.status { display: inline-flex; align-items: center; gap: 6px; }
.dot { width: 8px; height: 8px; border-radius: 50%; flex: none; background: var(--ihp-unused); }
.dot.used { background: var(--ihp-used); }
.badge { font-size: 0.75em; border: 1px solid var(--ihp-unused); color: var(--primary-text-color);
  border-radius: 6px; padding: 0 5px; margin-left: 4px; white-space: nowrap; }
.footer { display: flex; justify-content: space-between; align-items: center; gap: 8px;
  flex-wrap: wrap; margin-top: 18px; padding-top: 10px; border-top: 1px solid var(--ihp-divider); }
.more { margin-top: 8px; text-align: center; }
dialog { border: 0; border-radius: var(--ha-dialog-border-radius, 16px); padding: 0;
  /* Space the system bars take: Home Assistant passes it to its app through a variable */
  --ihp-bar-top: var(--safe-area-inset-top, env(safe-area-inset-top, 0px));
  --ihp-bar-bottom: var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px));
  inset: var(--ihp-bar-top) 0 var(--ihp-bar-bottom); margin: auto; box-sizing: border-box;
  width: min(720px, calc(100vw - 24px));
  max-height: calc(100vh - 32px - var(--ihp-bar-top) - var(--ihp-bar-bottom));
  max-height: calc(100dvh - 32px - var(--ihp-bar-top) - var(--ihp-bar-bottom));
  background: var(--card-background-color, var(--ha-card-background, #fff));
  color: var(--primary-text-color); }
/* Only the content scrolls, so the buttons below it are always visible */
dialog[open] { display: flex; flex-direction: column; overflow: hidden; }
/* An app that draws under the navigation bar without giving its height: 48px, Android's bar */
@media (pointer: coarse) {
  dialog { --ihp-bar-bottom: max(48px, var(--safe-area-inset-bottom, env(safe-area-inset-bottom, 0px))); }
}
dialog.zoom { width: 100vw; max-width: 100vw; height: 100vh; height: 100dvh; max-height: none;
  inset: 0; margin: 0; border-radius: 0;
  padding: var(--ihp-bar-top) 0 var(--ihp-bar-bottom); }
dialog.zoom .zoom-head { display: flex; align-items: center; gap: 8px; padding: 10px 12px 4px 18px; }
dialog.zoom .zoom-head h3 { flex: 1; margin: 0; }
dialog.zoom .zoom-body { padding: 4px 18px 16px; }
dialog::backdrop { background: rgba(0, 0, 0, 0.45); }
dialog .content { flex: 1 1 auto; min-height: 0; padding: 16px 18px; overflow: auto; }
dialog h3 { margin: 0 0 8px; font-size: 1.15em; font-weight: 500; }
dialog .actions { flex: none; display: flex; justify-content: flex-end; gap: 8px; flex-wrap: wrap;
  padding: 10px 18px 14px; border-top: 1px solid var(--ihp-divider); }
dl.values { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
  gap: 6px 16px; margin: 12px 0 0; }
dl.values div { display: flex; justify-content: space-between; gap: 8px;
  border-bottom: 1px dotted var(--ihp-divider); padding-bottom: 3px; }
dl.values dt { color: var(--ihp-muted); font-size: 0.88em; }
dl.values dd { margin: 0; text-align: right; font-weight: 500; font-size: 0.9em; white-space: nowrap; }
.explain { margin: 10px 0 0; font-size: 0.9em; }
`;
