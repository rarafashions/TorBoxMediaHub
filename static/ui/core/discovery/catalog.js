/* Shared Discovery catalog renderer (Fase 12.3 / D2).
 *
 * Three Discovery tabs (Film & Serial, Film Kurasi, Discovery Feeds) ended with
 * the same hand-written tail: error panel → loading panel → optional filter
 * panel → empty state → message → card grid → count note → "load more" →
 * provider-status note. This module owns that tail so the order, empty states,
 * and paging affordances cannot drift between tabs.
 *
 * Callers keep their own header, chips, search form, state, and fetch (D2 is a
 * behaviour-preserving refactor); they hand the current snapshot to
 * `renderCatalog`. Returns `true` when a grid was rendered.
 */

import { el } from "../dom.js";

function note(text, options = {}) {
  if (!text) return null;
  return el("p", { class: "v6-panel__note", style: options.style, text });
}

/** "N source(s) failed" line shared by every catalog. */
export function providerNote(providers) {
  const failed = (providers || []).filter((row) => row && row.status && row.status !== "ok");
  if (!failed.length) return null;
  return el("p", {
    class: "v6-panel__note",
    text: `Sebagian sumber tidak dapat dimuat: ${failed
      .map((row) => `${row.label || row.id || "sumber"} (${row.status})`)
      .join(", ")}.`,
  });
}

function moreBlock(spec) {
  const button = el("button", {
    class: "v6-btn", type: "button",
    text: spec.moreLoading ? (spec.moreLoadingText || "Memuat...") : spec.moreLabel,
    disabled: Boolean(spec.moreDisabled || spec.moreLoading),
    onclick: spec.onMore,
  });
  if (spec.moreVariant === "pagination") {
    return el("div", { class: "v6-pagination" }, button);
  }
  return el("div", { class: "v6-panel__empty", style: "text-align:center" },
    button,
    spec.moreNote
      ? el("p", { class: "v6-panel__note", style: "margin-top:6px", text: spec.moreNote })
      : null
  );
}

/**
 * Append the shared catalog body to `host`.
 *
 * spec:
 *  error, errorTitle, errorActions        error panel (short-circuits)
 *  intro                                  node appended before any state check
 *  loading, loadingText, items            loading panel while the first page is empty
 *  emptyState                             the caller's emptyState(title, body, actions) builder
 *  filters                                node inserted after the loading check
 *  countBeforeText                        note before the grid
 *  empty {title, body, actions}           shown when `items` is empty
 *  message                                note above the grid
 *  renderItem(item)                       card builder (must return a node)
 *  countAfterText                         note after the grid
 *  hasMore, moreVariant, moreLabel, moreLoading, moreLoadingText,
 *  moreDisabled, moreNote, onMore, moreWhenEmpty   paging block
 *  providers                              provider-status note
 */
export function renderCatalog(host, spec) {
  const s = spec || {};
  const items = Array.isArray(s.items) ? s.items : [];
  const emptyState = s.emptyState;

  if (s.intro) host.append(s.intro);
  if (s.error) {
    host.append(emptyState(s.errorTitle || "Gagal memuat", s.error, s.errorActions || []));
    return false;
  }
  if (s.loading && !items.length) {
    host.append(el("p", { class: "v6-panel__empty", text: s.loadingText || "Memuat..." }));
    return false;
  }
  if (s.filters) host.append(s.filters);
  const before = note(s.countBeforeText);
  if (before) host.append(before);
  if (!items.length) {
    if (s.empty) host.append(emptyState(s.empty.title, s.empty.body, s.empty.actions || []));
    if (s.moreWhenEmpty && s.hasMore) host.append(moreBlock(s));
    return false;
  }
  const message = note(s.message);
  if (message) host.append(message);

  const grid = el("div", { class: "v6-grid v6-grid--discovery" });
  items.forEach((item) => grid.append(s.renderItem(item)));
  host.append(grid);

  const after = note(s.countAfterText);
  if (after) host.append(after);

  if (s.hasMore) host.append(moreBlock(s));

  const providers = providerNote(s.providers);
  if (providers) host.append(providers);
  return true;
}
