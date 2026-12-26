// Calls of the IHP card to Home Assistant (#329): the IHP WebSocket API and
// the recorder history.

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

/** Learn from cycles that are left out, by the user or by IHP (#310; administrators). */
export const includeCycles = (hass, entryId, startTimes) =>
  hass.callWS({ type: `${PREFIX}/cycles/include`, entry_id: entryId, start_times: startTimes });

export const excludeOutdatedCycles = (hass, entryId) =>
  hass.callWS({ type: `${PREFIX}/cycles/exclude_outdated`, entry_id: entryId });

/**
 * Learn again from the recorder history (#352; administrators). The cycles older than that
 * history are kept, unless `forget` drops everything learned first.
 */
export const relearn = (hass, entryId, forget) =>
  hass.callWS({ type: `${PREFIX}/cycles/relearn`, entry_id: entryId, forget });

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
