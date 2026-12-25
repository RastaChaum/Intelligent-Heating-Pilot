// Calls of the IHP card to Home Assistant (#329): the IHP WebSocket API, the recorder
// history and the reset learning service.

const PREFIX = "intelligent_heating_pilot";

export const listInstances = (hass) => hass.callWS({ type: `${PREFIX}/instances` });

export const getCycles = (hass, entryId) =>
  hass.callWS({ type: `${PREFIX}/cycles`, entry_id: entryId });

export const getSlopes = (hass, entryId) =>
  hass.callWS({ type: `${PREFIX}/slopes`, entry_id: entryId });

export const getPreheats = (hass, entryId) =>
  hass.callWS({ type: `${PREFIX}/preheats`, entry_id: entryId });

export const setCyclesExcluded = (hass, entryId, startTimes, excluded) =>
  hass.callWS({
    type: `${PREFIX}/cycles/set_excluded`,
    entry_id: entryId,
    start_times: startTimes,
    excluded,
  });

export const excludeOutdatedCycles = (hass, entryId) =>
  hass.callWS({ type: `${PREFIX}/cycles/exclude_outdated`, entry_id: entryId });

/**
 * Read finished days again from the recorder and store the cycles that were missing (#352;
 * administrators). Days are "YYYY-MM-DD", both included.
 */
export const reextractCycles = (hass, entryId, startDate, endDate) =>
  hass.callWS({
    type: `${PREFIX}/cycles/reextract`,
    entry_id: entryId,
    start_date: startDate,
    end_date: endDate,
  });

/**
 * Cycles one detection mode finds on a period, read live from the recorder, and what every
 * mode finds there (#351). Nothing is stored and learning is not changed.
 */
export const detectCycles = (hass, entryId, start, end, mode) =>
  hass.callWS({
    type: `${PREFIX}/cycles/detect`,
    entry_id: entryId,
    start_time: new Date(start).toISOString(),
    end_time: new Date(end).toISOString(),
    mode,
  });

/** Learn from another cycle detection mode, from the recorder history (#351; administrators). */
export const setLearningMode = (hass, entryId, mode) =>
  hass.callWS({ type: `${PREFIX}/cycles/set_learning_mode`, entry_id: entryId, mode });

export const resetLearning = (hass, entityId) =>
  hass.callService(PREFIX, "reset_learning", { entity_id: entityId });

/** States of some entities between two moments, attributes included. */
export const fetchHistory = (hass, entityIds, start, end) =>
  hass.callWS({
    type: "history/history_during_period",
    start_time: new Date(start).toISOString(),
    end_time: new Date(end).toISOString(),
    entity_ids: entityIds,
    minimal_response: false,
    no_attributes: false,
    significant_changes_only: false,
  });
