/* Library card, grid, and pagination renderers.
 *
 * The controller still owns catalog state, filtering, bulk action handlers,
 * and subtitle audit fetches, while this module owns the DOM contract for
 * Library media cards, grid composition, and pagination controls.
 */
import { renderLibraryFilters } from "./home-library-components.js";
import { subRow, videoCard } from "../core/video-card.js";

export function renderLibraryCard(ctx, item, selectable) {
  const {
    state, el, posterUrl, initials, api, CAT_LABELS,
    AUDIT_BADGE_TEXT, AUDIT_STATUS_LABEL, pct, render,
    openMediaDetail, HOVER_REVEAL_CATEGORIES,
  } = ctx;

  const pUrl = posterUrl(item);
  const title = item.title || item.file_name;
  const badges = [
    el("span", { class: "v6-badge", text: CAT_LABELS[item.content_category] || "Media" }),
  ];
  if (item.has_subtitle) badges.push(el("span", { class: "v6-badge v6-badge--ok", text: "SUB" }));
  const audit = state.library.audit.byId[Number(item.id)];
  if (audit) {
    const tone = audit.status === "healthy" ? "v6-badge--ok"
      : audit.status === "invalid" ? "v6-badge--danger" : "v6-badge--warn";
    badges.push(el("span", {
      class: `v6-badge ${tone}`,
      text: AUDIT_BADGE_TEXT[audit.status] || "SUBQ",
      title: AUDIT_STATUS_LABEL[audit.status] || audit.status || "",
    }));
  }

  const mediaNodes = [];
  const pos = Number(item.watch_position_sec || 0);
  const dur = Number(item.watch_duration_sec || 0);
  if (pos > 0 && dur > 0) {
    mediaNodes.push(el("div", { class: "v6-card__progress" }, el("span", { style: `width:${pct(pos, dur)}%` })));
  }

  // Bulk selection lives on the card media; the card body still opens the
  // detail modal unless select mode is active.
  const idNum = Number(item.id);
  let toggleSelection = null;
  if (selectable) {
    const box = el("input", {
      type: "checkbox", class: "v6-card__select",
      checked: state.library.selection.has(idNum),
      "aria-label": `Select ${item.title || item.file_name || "media"}`,
    });
    toggleSelection = () => {
      box.checked = !box.checked;
      box.dispatchEvent(new Event("change"));
    };
    box.addEventListener("click", (e) => e.stopPropagation());
    box.addEventListener("change", () => {
      if (box.checked) state.library.selection.add(idNum);
      else state.library.selection.delete(idNum);
      // Re-render so the bulk action buttons enable as soon as one card is picked.
      render();
    });
    mediaNodes.push(box);
  }

  const activateCard = () => {
    if (state.library.selectMode && selectable && toggleSelection) toggleSelection();
    else openMediaDetail(item);
  };
  const revealCover = HOVER_REVEAL_CATEGORIES.has(String(item.content_category || "").toLowerCase());
  return videoCard(item, {
    title,
    variant: "poster",
    fallbackText: title || "Media",
    initials,
    cover: pUrl ? { src: pUrl } : null,
    onCoverError: (img) => {
      if (img.dataset.posterReported || !item.id) return;
      img.dataset.posterReported = "1";
      api(`/api/media/${item.id}/poster/load-error`, { method: "POST" }).catch(() => {});
    },
    mediaClass: "v6-card__media" + (selectable ? " is-selectable" : ""),
    badges,
    mediaNodes,
    cardClass: "v6-card"
      + (revealCover ? " v6-card--hover-cover" : "")
      + (selectable && state.library.selection.has(idNum) ? " is-selected" : ""),
    role: selectable ? null : "button",
    ariaLabel: title || "Media",
    onOpen: activateCard,
    guardTarget: true,
    bodyNodes: [
      subRow([item.year ? String(item.year) : "", item.source_type === "cloud" ? "TorBox" : "Local"]),
      item.smart_reason
        ? el("span", { class: "v6-card__reason", text: item.smart_reason, title: item.smart_reason })
        : null,
    ],
  });
}

export function renderLibraryPagination(ctx, host, totalItems) {
  const { state, el, PAGE_SIZE, hasActiveLibraryFilters, numberLabel, render } = ctx;
  const totalPages = Math.max(1, Math.ceil(totalItems / PAGE_SIZE));
  if (state.page > totalPages) state.page = totalPages;
  host.append(el("div", { class: "v6-pagination" },
    el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Previous",
      disabled: state.page <= 1,
      onclick: () => { state.page--; render(); window.scrollTo({ top: 0, behavior: "smooth" }); },
    }),
    el("span", {
      class: "v6-pagination__info",
      text: state.catalogHasMore && !hasActiveLibraryFilters()
        ? `Page ${state.page} of ${totalPages} · ${numberLabel(totalItems)} of ${numberLabel(state.catalogTotal)} items`
        : `Page ${state.page} of ${totalPages} · ${numberLabel(totalItems)} items`,
    }),
    el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Next",
      disabled: state.page >= totalPages,
      onclick: () => { state.page++; render(); window.scrollTo({ top: 0, behavior: "smooth" }); },
    })
  ));
}

export function renderLibraryGrid(ctx, pageItems) {
  const { state, el, emptyState } = ctx;
  return pageItems.length
    ? el("div", { class: "v6-grid" }, ...pageItems.map((item) => renderLibraryCard(ctx, item, state.library.selectMode)))
    : emptyState("No matching items", "Change the keyword or filter combination.");
}

export function renderLibraryContent(host, ctx) {
  const {
    state, el, appendAll, render, skeletonGrid, emptyState,
    bulkBar, subtitleAuditPanel, startSubtitleAudit,
    filteredItems, hasActiveLibraryFilters, catalogTotals, numberLabel, pct,
    statTile, CAT_LABELS, PAGE_SIZE, runAsyncAction, refreshBootstrap, loadMoreCatalog,
    ensureFullCatalog, runTask,
  } = ctx;

  if (state.bootLoading && !state.items.length) {
    host.append(skeletonGrid(12, false));
    return;
  }
  if (!state.items.length && state.bootError) {
    host.append(emptyState(
      "Catalog failed to load",
      state.bootError,
      [el("button", {
        class: "v6-btn v6-btn--primary", type: "button", text: "Try again",
        onclick: async (e) => {
          const btn = e.currentTarget;
          await runAsyncAction(btn, async () => {
            state.bootLoading = true;
            render();
            try {
              await refreshBootstrap(true);
            } finally {
              state.bootLoading = false;
              render();
            }
          }, { busyText: "Loading..." });
        },
      })]
    ));
    return;
  }

  // Fresh install: no catalog, no error. Mirror the Home CTA so a brand-new
  // library shows a "sync or scan" action instead of a filter-mismatch message.
  if (!state.items.length) {
    host.append(emptyState(
      "The catalog is empty",
      "Sync TorBox Cloud or scan a local folder to start building your catalog.",
      [
        el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Sync Cloud", onclick: () => runTask("sync") }),
        el("button", { class: "v6-btn", type: "button", text: "Scan local", onclick: () => runTask("scan") }),
      ]
    ));
    return;
  }

  const chips = el("div", { class: "v6-chips" });
  const activeGenre = String(state.library.filters.genre || "").trim();
  for (const [k, label] of Object.entries(CAT_LABELS)) {
    chips.append(el("button", {
      class: "v6-chip" + (state.cat === k ? " is-active" : ""),
      type: "button", text: label,
      onclick: () => { state.cat = k; state.page = 1; state.library.selection.clear(); render(); },
    }));
  }
  if (activeGenre) {
    chips.append(el("button", {
      class: "v6-chip is-active",
      type: "button",
      text: `Genre: ${activeGenre} ×`,
      "aria-label": `Clear genre filter ${activeGenre}`,
      onclick: () => {
        state.library.filters.genre = "";
        state.page = 1;
        state.library.selection.clear();
        render();
      },
    }));
  }
  // Director and cast chips mirror the genre chip: one click removes the
  // filter, so a taste deep-link is always reversible from the grid.
  for (const [key, label] of [["director", "Director"], ["cast", "Cast"]]) {
    const activePerson = String(state.library.filters[key] || "").trim();
    if (!activePerson) continue;
    chips.append(el("button", {
      class: "v6-chip is-active",
      type: "button",
      text: `${label}: ${activePerson} ×`,
      "aria-label": `Clear ${label.toLowerCase()} filter ${activePerson}`,
      onclick: () => {
        state.library.filters[key] = "";
        state.page = 1;
        state.library.selection.clear();
        render();
      },
    }));
  }
  const knownIds = new Set(state.items.map((item) => Number(item.id)));
  for (const id of Array.from(state.library.selection)) {
    if (!knownIds.has(id)) state.library.selection.delete(id);
  }

  const t = catalogTotals();
  const total = t.total;
  const withMeta = t.hasMeta;
  const withSub = t.hasSub;
  const movieCount = t.movie;
  const seriesCount = t.series;
  const adultCount = t.adult;
  const indoCount = t.indo;
  const watchedCount = t.watched;
  const uncategorizedCount = t.uncategorized;
  host.append(el("div", { class: "v6-stat-grid" },
    statTile(numberLabel(total), "Total catalog", `${numberLabel(movieCount)} movies · ${numberLabel(seriesCount)} series`),
    statTile(numberLabel(withMeta), "Complete metadata", `${numberLabel(Math.max(0, total - withMeta))} missing`),
    statTile(numberLabel(withSub), "Subtitles ready", `${Math.round(pct(withSub, Math.max(1, total)))}% of catalog`),
    statTile(numberLabel(adultCount), "JAV & Adult", `${numberLabel(indoCount)} Indonesia`),
    statTile(numberLabel(watchedCount), "Watched", `${numberLabel(Math.max(0, total - watchedCount))} unwatched`),
    statTile(numberLabel(uncategorizedCount), "Uncategorized", "Needs reclassification")
  ));

  const list = filteredItems();

  // Client-side filters only see the rows already fetched (the first page is
  // 250 rows). A category with hundreds of server rows can therefore match a
  // handful of loaded rows and render a nearly empty first page until the user
  // clicks "Muat lebih banyak". When any filter is active and part of the
  // catalog is still unloaded, drain the remaining pages once, then repaint so
  // the first page is genuinely full. The guard on `catalogLoading` keeps this
  // to a single fetch chain; after it resolves `catalogHasMore` is false.
  const drainingForFilter = state.catalogHasMore && hasActiveLibraryFilters();
  if (drainingForFilter && !state.catalogLoading && typeof ensureFullCatalog === "function") {
    ensureFullCatalog().then(() => { if (state.view === "library") render(); });
  }

  const start = (state.page - 1) * PAGE_SIZE;
  const pageItems = list.slice(start, start + PAGE_SIZE);
  state.library.pageIds = pageItems.map((item) => Number(item.id));

  // Header count: when filters narrow the loaded rows, show that count (it is
  // an exact client-side filter). With no extra filters active and only part
  // of the catalog loaded, show the server total so the header never reads
  // smaller than the library actually is.
  const filteredHeaderCount = state.catalogHasMore && !hasActiveLibraryFilters()
    ? state.catalogTotal
    : list.length;

  appendAll(host,
    el("div", { class: "v6-section-head v6-page-header" },
      el("h2", { class: "v6-section-title", text: `Catalog (${numberLabel(filteredHeaderCount)})` }),
      state.catalogHasMore
        ? el("span", {
            class: "v6-panel__note",
            text: `${numberLabel(state.items.length)} of ${numberLabel(state.catalogTotal)} items loaded`,
          })
        : null,
      state.catalogLoading && state.catalogHasMore && hasActiveLibraryFilters()
        ? el("span", { class: "v6-panel__note", text: "Loading the full catalog for filters…" })
        : null,
      state.q ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Clear search", onclick: () => { state.q = ""; const input = document.getElementById("v6-search-input"); if (input) input.value = ""; state.page = 1; render(); } }) : null,
      el("button", {
        class: "v6-btn v6-btn--sm" + (state.library.selectMode ? " v6-btn--primary" : ""),
        type: "button",
        text: state.library.selectMode ? "Done selecting" : "Select items",
        onclick: () => {
          state.library.selectMode = !state.library.selectMode;
          if (!state.library.selectMode) state.library.selection.clear();
          render();
        },
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button",
        text: state.library.audit.busy ? "Auditing..." : "Audit subtitles",
        disabled: state.library.audit.busy,
        onclick: (e) => {
          const btn = e.currentTarget;
          return typeof runAsyncAction === "function"
            ? runAsyncAction(btn, () => startSubtitleAudit(), { busyText: "Auditing..." })
            : startSubtitleAudit();
        },
      })
    ),
    chips,
    renderLibraryFilters(ctx),
    subtitleAuditPanel(),
    state.library.selectMode ? bulkBar() : null,
    renderLibraryGrid(ctx, pageItems),
    list.length ? el("div") : null
  );
  if (list.length) renderLibraryPagination(ctx, host, list.length);
  if (state.catalogHasMore) {
    host.append(el("div", { class: "v6-load-more" },
      el("button", {
        class: "v6-btn", type: "button",
        text: state.catalogLoading ? "Loading..." : `Load more (${numberLabel(state.catalogTotal - state.items.length)} items)`,
        disabled: state.catalogLoading,
        onclick: (e) => {
          const btn = e.currentTarget;
          return typeof runAsyncAction === "function"
            ? runAsyncAction(btn, () => loadMoreCatalog(), { busyText: "Loading..." })
            : loadMoreCatalog();
        },
      })
    ));
  }
}
