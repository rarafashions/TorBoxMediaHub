/* One library-state vocabulary for every video card surface. */
import { el } from "../core/dom.js";
import { LIBRARY_STATES, normalizeLibraryState } from "../core/media-contract.js";
export { LIBRARY_STATES };

export function libraryState(item) {
  return normalizeLibraryState(item);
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
