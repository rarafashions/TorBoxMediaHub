/* TorBox Media Hub - view registry (memutus siklus router <-> views). */
export const VIEWS = {};

export function registerViews(map) {
  Object.assign(VIEWS, map);
}