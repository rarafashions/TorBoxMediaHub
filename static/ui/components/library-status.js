/* One library-state vocabulary for every video card surface. */
import { el } from "../core/dom.js";

export const LIBRARY_STATES = Object.freeze({
  IN: "in_library",
  WAS: "was_in_library",
  NOT: "not_in_library",
});

export function libraryState(item) {
  const row = item || {};
  if (row.library_state === LIBRARY_STATES.IN || row.in_library === true) return LIBRARY_STATES.IN;
  if (row.library_state === LIBRARY_STATES.WAS || row.was_in_library === true) return LIBRARY_STATES.WAS;
  return LIBRARY_STATES.NOT;
}

export function libraryStatusLabel(item, { count = 0, date = "" } = {}) {
  const state = libraryState(item);
  const suffix = count > 1 ? ` (${count})` : "";
  const dateSuffix = state === LIBRARY_STATES.WAS && date ? ` · ${date}` : "";
  return state === LIBRARY_STATES.IN
    ? `IN LIBRARY${suffix}`
    : state === LIBRARY_STATES.WAS
      ? `WAS IN LIBRARY${suffix}${dateSuffix}`
      : "NOT IN LIBRARY";
}

export function libraryStatusNode(item, options = {}) {
  const state = libraryState(item);
  const date = options.date || item?.was_library_match?.deleted_at || "";
  const count = Number(options.count || item?.library_count || 0);
  const base = options.baseClass || (options.tag ? "tag tag--lib" : "library-status");
  const node = el("span", {
    class: `${base} library-status--${state.replace("_library", "")}${options.className ? ` ${options.className}` : ""}`,
    text: libraryStatusLabel(item, { count, date }),
    title: state === LIBRARY_STATES.IN
      ? "Video ini sudah ada di Library"
      : state === LIBRARY_STATES.WAS
        ? "Video ini pernah ada di Library, tetapi sudah dihapus"
        : "Video ini belum ada di Library",
  });
  node.dataset.libraryState = state;
  return node;
}

export function withLibraryState(item, state, extra = {}) {
  return { ...(item || {}), ...extra, library_state: state, in_library: state === LIBRARY_STATES.IN, was_in_library: state === LIBRARY_STATES.WAS };
}
