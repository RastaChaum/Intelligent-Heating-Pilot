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
