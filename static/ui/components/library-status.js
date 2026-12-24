/* Library-state node builder. Labels, tones, hints, and aria text live in
 * core/status.js so discovery badges, Roxxy history, and Finder cards cannot
 * drift apart again. */
import { ICON, el } from "../core/dom.js";
import { LIBRARY_STATES, normalizeLibraryState } from "../core/media-contract.js";
import { libraryStatusMeta, statusToneClass } from "../core/status.js";
export { LIBRARY_STATES };

export function libraryState(item) {
  return normalizeLibraryState(item);
}

export function libraryStatusLabel(item, { count = 0, date = "" } = {}) {
  return libraryStatusMeta(libraryState(item)).label({ count, date });
}

export function libraryStatusTone(item) {
  return libraryStatusMeta(libraryState(item)).tone;
}

export function libraryStatusNode(item, options = {}) {
  const state = libraryState(item);
  const meta = libraryStatusMeta(state);
  const date = options.date || item?.was_library_match?.deleted_at || "";
  const count = Number(options.count || item?.library_count || 0);
  const title = options.title || item?.library_match?.title || "";
  const base = options.baseClass || (options.tag ? "tag tag--lib" : "library-status");
  const family = base.split(/\s+/)[0];
  const toneClass = statusToneClass(family, meta.tone);
  const label = meta.label({ count, date });
  const hint = options.hint || meta.hint({ count, date, reason: options.reason, title });
  const aria = meta.aria({ count, date });

  // D-21a: on a poster, "not in library" is the default and stays silent. The
  // positive states become one icon badge instead of a sentence that used to
  // clip against the 160px card edge. The full label survives in the tooltip
  // and in the screen-reader text, so nothing is lost.
  const stateIcon = state === LIBRARY_STATES.IN ? ICON.bookmarkCheck
    : state === LIBRARY_STATES.WAS ? ICON.history
      : ICON.bookmark;

  if (options.iconOnly) {
    if (options.hideNot && !meta.tone) return null;
    const icon = state === LIBRARY_STATES.IN ? ICON.bookmarkCheck
      : state === LIBRARY_STATES.WAS ? ICON.history
        : (!options.hideNot ? ICON.bookmark : "");
    if (icon) {
      const node = el("span", {
        class: `${base} ${family}--icon${toneClass ? ` ${toneClass}` : ""}${options.className ? ` ${options.className}` : ""}`,
        title: hint,
        "aria-label": aria,
        role: "img",
        html: icon,
      });
      node.dataset.libraryState = state;
      return node;
    }
  }

  const node = options.showIcon && stateIcon
    ? el("span", {
      class: `${base} ${family}--with-icon${toneClass ? ` ${toneClass}` : ""}${options.className ? ` ${options.className}` : ""}`,
      title: hint,
      "aria-label": aria,
    }, el("span", { class: "v6-badge__ico", "aria-hidden": "true", html: stateIcon }), el("span", { text: label }))
    : el("span", {
      class: `${base}${toneClass ? ` ${toneClass}` : ""}${options.className ? ` ${options.className}` : ""}`,
      text: label,
      title: hint,
      "aria-label": aria,
    });
  node.dataset.libraryState = state;
  return node;
}

export function withLibraryState(item, state, extra = {}) {
  return { ...(item || {}), ...extra, library_state: state, in_library: state === LIBRARY_STATES.IN, was_in_library: state === LIBRARY_STATES.WAS };
}
