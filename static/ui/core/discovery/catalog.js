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

/** Compact foldable info disclosure so explanatory copy never consumes vertical space by default. */
export function foldableInfo(label, content, options = {}) {
  const nodes = (Array.isArray(content) ? content : [content])
    .filter(Boolean)
    .map((entry) => (typeof entry === "string" ? el("p", { text: entry }) : entry));
  if (!nodes.length) return null;
  const alignClass = options.align === "start" ? " tmh-info-fold--start" : "";
  const summary = el("summary", { class: "tmh-info-fold__trigger", "aria-expanded": String(Boolean(options.open)) },
    el("span", { class: "tmh-info-fold__icon", "aria-hidden": "true", text: "i" }),
    el("span", { text: label || "Info" }),
    el("span", { class: "tmh-info-fold__chev", "aria-hidden": "true", text: "\u25BE" })
  );
  const details = el("details", {
    class: `tmh-info-fold${alignClass}`,
    open: Boolean(options.open),
    ontoggle: () => {
      summary.setAttribute("aria-expanded", String(details.open));
      if (!details.open) return;
      const scope = details.closest(".v6-tool, .v6-modal, .tmh-discover-metabar");
      if (!scope) return;
      scope.querySelectorAll("details.tmh-info-fold[open]").forEach((other) => {
        if (other !== details) other.open = false;
      });
    },
  },
    summary,
    el("div", { class: "tmh-info-fold__body" }, ...nodes)
  );
  return details;
}

/** "N source(s) failed" foldable note shared by every catalog. */
export function providerNote(providers) {
  const failed = (providers || []).filter((row) => row && row.status && row.status !== "ok");
  if (!failed.length) return null;
  const text = `Some sources failed to load: ${failed
    .map((row) => `${row.label || row.id || "source"} (${row.status})`)
    .join(", ")}.`;
  return foldableInfo(`Source notes (${failed.length})`, [text], { align: "start" });
}

function moreBlock(spec) {
  const button = el("button", {
    class: "v6-btn", type: "button",
    text: spec.moreLoading ? (spec.moreLoadingText || "Loading...") : spec.moreLabel,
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
    host.append(emptyState(s.errorTitle || "Failed to load", s.error, s.errorActions || []));
    return false;
  }
  if (s.loading && !items.length) {
    const skeletons = Array.from({ length: 6 }, () => el("div", { class: "tmh-discover-skeleton__card", "aria-hidden": "true" },
      el("div", { class: "tmh-discover-skeleton__poster" }),
      el("div", { class: "tmh-discover-skeleton__line" }),
      el("div", { class: "tmh-discover-skeleton__line tmh-discover-skeleton__line--short" })
    ));
    host.append(el("div", { class: "tmh-discover-loading", role: "status", "aria-live": "polite" },
      el("p", { class: "tmh-discover-loading__status" },
        el("span", { class: "v6-spinner", "aria-hidden": "true" }),
        el("span", { text: s.loadingText || "Loading..." })
      ),
      el("div", { class: "tmh-discover-skeleton", "aria-hidden": "true" }, ...skeletons)
    ));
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
