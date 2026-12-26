// Simulated Home Assistant for the IHP card harness (#329): a bedroom heated by radiators over
// one week, with IHP preheating for 07:00 and 17:30. Used for screenshots and manual checks;
// not shipped with the integration.

const MIN = 60 * 1000;
const HOUR = 60 * MIN;
const STEP = 10 * MIN;
const ENTRY = "entry_bedroom";
const CLIMATE = "climate.bedroom";
const LEGACY_DAYS = 5;

function localMidnight(ms) {
  const d = new Date(ms);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

function outdoorAt(t) {
  const days = (Date.now() - t) / (24 * HOUR);
  const hour = new Date(t).getHours();
  return 6 + 3 * Math.sin(((hour - 9) / 24) * 2 * Math.PI) - (days < 1.5 ? 4 : 0);
}

/** Simulate one week of the room: setpoint, temperature and the cycles detected in it. */
function simulate(now) {
  const start = localMidnight(now - 7 * 24 * HOUR);
  const slots = [];
  for (let day = start; day < now + 24 * HOUR; day += 24 * HOUR) {
    slots.push({ slot: day + 7 * HOUR, target: 20, lead: 70 }, { slot: day + 17.5 * HOUR, target: 19.5, lead: 50 });
  }
  const setpointAt = (t) => {
    for (const s of slots) {
      const end = s.slot + (s.target === 20 ? 2 * HOUR : 5 * HOUR);
      if (t >= s.slot - s.lead * MIN && t < end) return s.target;
    }
    return 17;
  };
  const states = [];
  const cycles = [];
  let room = 17.2;
  let heatingSince = null;
  let cycle = null;
  let previousSp = 17;
  for (let t = start; t <= now; t += STEP) {
    const sp = setpointAt(t);
    const outdoor = outdoorAt(t);
    const heating = room < sp - 0.1;
    if (heating && heatingSince === null) heatingSince = t;
    if (!heating) heatingSince = null;
    const deadTimeDone = heatingSince !== null && t - heatingSince >= 20 * MIN;
    const gain = deadTimeDone ? (1.1 + (outdoor - 6) * 0.05) / 6 : 0;
    room += gain - (0.012 * (room - outdoor)) / 6;
    room = Math.round(room * 100) / 100;
    if (sp > previousSp && room < sp - 0.3) {
      cycle = { start: t, startTemp: room, target: sp, outdoor: [] };
    }
    previousSp = sp;
    if (cycle) cycle.outdoor.push(outdoor);
    if (cycle && (room >= sp - 0.2 || sp < cycle.target)) {
      cycles.push({ ...cycle, end: t, endTemp: room });
      cycle = null;
    }
    states.push({ t, room, sp });
  }
  return { states, cycles, slots };
}

function contextualHourOf(ms) {
  const d = new Date(ms);
  return d.getMinutes() > 30 ? (d.getHours() + 1) % 24 : d.getHours();
}

function buildCycles(raw, now, slots) {
  return raw.map((c, index) => {
    const late = slots.find((s) => !(now - c.start > LEGACY_DAYS * 24 * HOUR) && s.slot > c.start && s.slot < c.end);
    const deadTime = 20;
    const phaseStart = c.start + deadTime * MIN;
    const phaseStartTemp = c.startTemp + 0.2;
    const hours = (c.end - phaseStart) / HOUR;
    const slope = hours > 0.08 ? (c.endTemp - phaseStartTemp) / hours : 0;
    const legacy = now - c.start > LEGACY_DAYS * 24 * HOUR;
    const disturbed = !legacy && index === raw.length - 6;
    const outdoor = c.outdoor.reduce((a, b) => a + b, 0) / c.outdoor.length;
    let reason = "used";
    const shower = !legacy && index === raw.length - 2;
    if (disturbed) reason = "disturbed";
    else if (shower) reason = "abnormal_warming";
    else if (slope <= 0) reason = "no_heating_slope";
    return {
      id: new Date(c.start).toISOString(),
      start_time: new Date(c.start).toISOString(),
      end_time: new Date(c.end).toISOString(),
      duration_minutes: (c.end - c.start) / MIN,
      start_temp: c.startTemp,
      end_temp: c.endTemp,
      target_temp: c.target,
      temp_delta: Math.round((c.target - c.endTemp) * 100) / 100,
      heating_slope: Math.round(slope * 1000) / 1000,
      dead_time_minutes: deadTime,
      dead_time_end_temp: legacy ? null : phaseStartTemp,
      avg_outdoor_temp: legacy ? null : Math.round(outdoor * 10) / 10,
      disturbed: legacy ? null : disturbed,
      heating_phase_observed: legacy ? null : true,
      scheduled_slot_time: late ? new Date(late.slot).toISOString() : null,
      warming_peak: legacy ? null : shower ? 6.4 : 1.2,
      plateau_start_time: null,
      plateau_start_temp: null,
      heating_phase_start: new Date(phaseStart).toISOString(),
      heating_phase_start_temp: phaseStartTemp,
      heating_phase_end: new Date(c.end).toISOString(),
      heating_phase_end_temp: c.endTemp,
      contextual_hour: contextualHourOf(late ? late.slot : c.end),
      learning: { used: reason === "used", reason, can_be_included: reason !== "used" },
      kept_despite: null,
      excluded: false,
      exclusion_reason: null,
      outdated_format: legacy,
      missing_information: legacy
        ? ["disturbed", "heating_phase_observed", "dead_time_end_temp", "scheduled_slot_time", "plateau"]
        : [],
    };
  });
}

function slopesOf(cycles) {
  const used = cycles.filter((c) => c.learning.used);
  const avg = (list) => list.reduce((a, c) => a + c.heating_slope, 0) / list.length;
  const hours = [];
  for (let hour = 0; hour < 24; hour += 1) {
    const all = cycles.filter((c) => c.contextual_hour === hour);
    const learnable = all.filter((c) => c.learning.used);
    hours.push({
      hour,
      learned_lhs: learnable.length ? Math.round(avg(learnable) * 1000) / 1000 : null,
      cycles: all.length,
      learnable_cycles: learnable.length,
      rejected: all.length > 0 && learnable.length === 0,
    });
  }
  return { global_lhs: used.length ? Math.round(avg(used) * 1000) / 1000 : 2, default_lhs: 2, hours };
}

function relearn(model) {
  for (const c of model.cycles) {
    if (c.excluded) c.learning = { used: false, reason: "excluded" };
    else if (c.learning.reason === "excluded") {
      const disturbed = c.disturbed === true;
      c.learning = { used: !disturbed, reason: disturbed ? "disturbed" : "used" };
    }
  }
  model.slopes = slopesOf(model.cycles);
}

const median = (values) => {
  if (!values.length) return null;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
};

/** What a detection mode would find on a period (#351): the rise fit sees a longer dead time. */
function detectedCycles(cycles, mode, from, to) {
  const within = cycles.filter((c) => Date.parse(c.start_time) < to && Date.parse(c.end_time) > from);
  return within.map((c, index) => {
    const base = { ...c, excluded: false, exclusion_reason: null, outdated_format: false, missing_information: [] };
    if (mode === "thresholds") {
      const reason = c.learning.reason === "excluded" ? "excluded" : c.disturbed ? "disturbed" : c.learning.reason;
      return { ...base, excluded: reason === "excluded", learning: { used: reason === "used", reason } };
    }
    const deadTime = 38 + (index % 3) * 6;
    const phaseStart = Date.parse(c.start_time) + deadTime * MIN;
    const reason = c.disturbed ? "disturbed" : index % 5 === 4 ? "not_identifiable" : "used";
    return {
      ...base,
      dead_time_minutes: deadTime,
      heating_phase_start: new Date(phaseStart).toISOString(),
      heating_slope: Math.round(c.heating_slope * 1.18 * 1000) / 1000,
      fit: { pre_slope: -0.05, rmse: reason === "used" ? 0.028 : 0.19, r_squared: reason === "used" ? 0.987 : 0.42, points: Math.round(c.duration_minutes) + 1 },
      learning: { used: reason === "used", reason },
    };
  });
}

function detectionSummary(mode, cycles) {
  const used = cycles.filter((c) => c.learning.used);
  const reasons = {};
  for (const c of cycles) reasons[c.learning.reason] = (reasons[c.learning.reason] || 0) + 1;
  return {
    mode,
    total: cycles.length,
    used: used.length,
    median_slope: median(used.map((c) => c.heating_slope)),
    median_dead_time_minutes: median(used.map((c) => c.dead_time_minutes)),
    reasons,
  };
}

export function createMockHass({ language = "en", admin = true } = {}) {
  const now = Date.now();
  const sim = simulate(now);
  const model = { cycles: buildCycles(sim.cycles, now, sim.slots) };
  // One evening cycle disturbed by an open window, excluded by the user
  const excluded = model.cycles.filter((c) => !c.outdated_format && c.contextual_hour >= 17).at(-3);
  if (excluded) {
    excluded.excluded = true;
    excluded.exclusion_reason = "user";
  }
  relearn(model);
  const next = sim.slots.find((s) => s.slot > now);
  const anticipatedStart = next.slot - 68 * MIN;
  const climateHistory = sim.states.map((s) => ({
    s: "heat",
    a: { current_temperature: s.room, temperature: s.sp, hvac_action: s.room < s.sp ? "heating" : "idle" },
    lu: s.t / 1000,
  }));
  const anticipationHistory = sim.slots
    .filter((s) => s.slot - s.lead * MIN < now)
    .map((s) => ({
      s: new Date(s.slot - s.lead * MIN).toISOString(),
      a: { next_schedule_time: new Date(s.slot).toISOString(), next_target_temperature: s.target },
      lu: (s.slot - s.lead * MIN - 3 * HOUR) / 1000,
    }));
  const last = sim.states.at(-1);
  const states = {
    [CLIMATE]: { state: "heat", attributes: { current_temperature: last.room, temperature: last.sp } },
    "sensor.bedroom_anticipated_start_time": {
      state: new Date(anticipatedStart).toISOString(),
      attributes: {
        next_schedule_time: new Date(next.slot).toISOString(),
        next_target_temperature: next.target,
        anticipation_minutes: 68,
        scheduler_blocked: false,
      },
    },
    "sensor.bedroom_next_schedule_time": { state: new Date(next.slot).toISOString(), attributes: {} },
    "sensor.bedroom_global_learned_heating_slope": { state: String(model.slopes.global_lhs), attributes: {} },
    "sensor.bedroom_contextual_learned_heating_slope": {
      state: String(model.slopes.hours[contextualHourOf(next.slot)].learned_lhs ?? "unknown"),
      attributes: { scheduled_hour: `${String(contextualHourOf(next.slot)).padStart(2, "0")}:00` },
    },
    "sensor.bedroom_prediction_confidence": {
      state: "72.4",
      attributes: {
        preheats_count: 9,
        within_tolerance_count: 7,
        median_error_minutes: 6.5,
        mean_error_minutes: 9.8,
        mean_absolute_error_minutes: 12.1,
        last_error_minutes: 12.0,
        tolerance_minutes: 15,
      },
    },
    "sensor.bedroom_dead_time": { state: "20", attributes: {} },
    "switch.bedroom_ihp_preheating": { state: "on", attributes: {} },
  };
  const instance = {
    entry_id: ENTRY,
    name: "Bedroom",
    loaded: true,
    climate_entity: CLIMATE,
    scheduler_entities: ["switch.schedule_bedroom"],
    enabled: true,
    entities: {
      anticipated_start_time: "sensor.bedroom_anticipated_start_time",
      next_schedule_time: "sensor.bedroom_next_schedule_time",
      global_slope: "sensor.bedroom_global_learned_heating_slope",
      contextual_slope: "sensor.bedroom_contextual_learned_heating_slope",
      confidence: "sensor.bedroom_prediction_confidence",
      dead_time: "sensor.bedroom_dead_time",
      enabled_switch: "switch.bedroom_ihp_preheating",
    },
    detection: { modes: ["thresholds", "rise_fit"], learning_mode: "thresholds" },
  };
  const summary = () => ({
    total: model.cycles.length,
    used: model.cycles.filter((c) => c.learning.used).length,
    excluded: model.cycles.filter((c) => c.excluded).length,
    outdated: model.cycles.filter((c) => c.outdated_format).length,
  });
  const handlers = {
    "intelligent_heating_pilot/instances": () => ({ instances: [instance] }),
    "intelligent_heating_pilot/cycles": () => ({
      retention_days: 30,
      warming_limit: 2.4,
      cycles: model.cycles,
      summary: summary(),
      history_start: new Date(Date.now() - 2 * 86400000).toISOString(),
    }),
    "intelligent_heating_pilot/slopes": () => model.slopes,
    "intelligent_heating_pilot/cycles/relearn": (msg) => {
      window.ihpRelearn = msg;
      return { forgotten: msg.forget };
    },
    "intelligent_heating_pilot/cycles/detect": (msg) => {
      const from = Date.parse(msg.start_time);
      const to = Date.parse(msg.end_time);
      const byMode = Object.fromEntries(
        instance.detection.modes.map((mode) => [mode, detectedCycles(model.cycles, mode, from, to)]),
      );
      const cycles = byMode[msg.mode];
      return {
        mode: msg.mode,
        learning_mode: instance.detection.learning_mode,
        start_time: msg.start_time,
        end_time: msg.end_time,
        cycles,
        summary: {
          total: cycles.length,
          used: cycles.filter((c) => c.learning.used).length,
          excluded: cycles.filter((c) => c.excluded).length,
          regulation: 0,
          outdated: 0,
        },
        summaries: instance.detection.modes.map((mode) => detectionSummary(mode, byMode[mode])),
      };
    },
    "intelligent_heating_pilot/preheats": () => ({
      preheats: [],
      outcomes: [
        {
          slot_time: new Date(Date.now() - 5 * 3600e3).toISOString(),
          error_minutes: 12.0,
          reached: true,
          within_tolerance: true,
          counts: true,
          exclusion_reason: null,
        },
      ],
      confidence: null,
      confidence_by_mode: {
        thresholds: { confidence: 0.62, preheats_count: 9, within_tolerance_count: 6, median_error_minutes: 11.5 },
        rise_fit: { confidence: 0.81, preheats_count: 4, within_tolerance_count: 4, median_error_minutes: -2.0 },
      },
    }),
    "intelligent_heating_pilot/cycles/set_learning_mode": (msg) => {
      const changed = instance.detection.learning_mode !== msg.mode;
      instance.detection.learning_mode = msg.mode;
      return { changed, learning_mode: msg.mode };
    },
    "intelligent_heating_pilot/cycles/set_excluded": (msg) => {
      let changed = 0;
      for (const c of model.cycles) {
        if (msg.start_times.includes(c.id) && c.excluded !== msg.excluded) {
          c.excluded = msg.excluded;
          c.exclusion_reason = msg.excluded ? "user" : null;
          changed += 1;
        }
      }
      relearn(model);
      return { changed };
    },
    "intelligent_heating_pilot/cycles/include": (msg) => {
      const included = model.cycles.filter((c) => msg.start_times.includes(c.id) && c.learning.can_be_included);
      for (const c of included) {
        c.kept_despite = c.excluded ? null : c.learning.reason;
        c.excluded = false;
        c.exclusion_reason = null;
        c.learning = { used: true, reason: "used", can_be_included: false };
      }
      return { changed: included.length };
    },
    "intelligent_heating_pilot/cycles/exclude_outdated": () => {
      let excludedCount = 0;
      for (const c of model.cycles) {
        if (c.outdated_format && !c.excluded) {
          c.excluded = true;
          c.exclusion_reason = "outdated_format";
          excludedCount += 1;
        }
      }
      relearn(model);
      return { excluded: excludedCount };
    },
    "history/history_during_period": (msg) => {
      const from = Date.parse(msg.start_time) / 1000;
      const to = Date.parse(msg.end_time) / 1000;
      const within = (list) => list.filter((e) => e.lu >= from && e.lu <= to);
      return {
        [CLIMATE]: within(climateHistory),
        "sensor.bedroom_anticipated_start_time": within(anticipationHistory),
      };
    },
  };
  return {
    states,
    language,
    locale: { language, time_zone: "local" },
    config: { time_zone: Intl.DateTimeFormat().resolvedOptions().timeZone },
    user: { is_admin: admin },
    callWS: async (msg) => {
      const handler = handlers[msg.type];
      if (!handler) throw new Error(`Unknown command ${msg.type}`);
      return JSON.parse(JSON.stringify(handler(msg)));
    },
    callService: async () => ({}),
  };
}
