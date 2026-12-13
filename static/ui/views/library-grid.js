/* Library card, grid, and pagination renderers.
 *
 * The controller still owns catalog state, filtering, bulk action handlers,
 * and subtitle audit fetches, while this module owns the DOM contract for
 * Library media cards, grid composition, and pagination controls.
 */
import { renderLibraryFilters } from "./home-library-components.js";

export function renderLibraryCard(ctx, item, selectable) {
  const {
    state, el, posterUrl, initials, api, CAT_LABELS,
    AUDIT_BADGE_TEXT, AUDIT_STATUS_LABEL, pct, render,
    openMediaDetail, HOVER_REVEAL_CATEGORIES,
  } = ctx;

  const pUrl = posterUrl(item);
  const media = el("div", { class: "v6-card__media" });
  if (pUrl) {
    const img = el("img", { src: pUrl, alt: "", loading: "lazy", decoding: "async" });
    img.addEventListener("error", () => {
      img.remove();
      media.append(el("div", { class: "v6-card__fallback", text: initials(item.title || item.file_name) }));
      if (!img.dataset.posterReported && item.id) {
        img.dataset.posterReported = "1";
        api(`/api/media/${item.id}/poster/load-error`, { method: "POST" }).catch(() => {});
      }
    });
    media.append(img);
  } else {
    media.append(el("div", { class: "v6-card__fallback", text: initials(item.title || item.file_name) }));
  }
  const badges = el("div", { class: "v6-card__badges" },
    el("span", { class: "v6-badge", text: CAT_LABELS[item.content_category] || "Media" })
  );
  if (item.has_subtitle) badges.append(el("span", { class: "v6-badge v6-badge--ok", text: "SUB" }));
  const audit = state.library.audit.byId[Number(item.id)];
  if (audit) {
    const tone = audit.status === "healthy" ? "v6-badge--ok"
      : audit.status === "invalid" ? "v6-badge--danger" : "v6-badge--warn";
    badges.append(el("span", {
      class: `v6-badge ${tone}`,
      text: AUDIT_BADGE_TEXT[audit.status] || "SUBQ",
      title: AUDIT_STATUS_LABEL[audit.status] || audit.status || "",
    }));
  }
  media.append(badges);
  const pos = Number(item.watch_position_sec || 0);
  const dur = Number(item.watch_duration_sec || 0);
  if (pos > 0 && dur > 0) {
    media.append(el("div", { class: "v6-card__progress" }, el("span", { style: `width:${pct(pos, dur)}%` })));
  }

  // Bulk selection lives on the card media; the card body still opens the
  // detail modal unless select mode is active.
  const idNum = Number(item.id);
  let toggleSelection = null;
  if (selectable) {
    media.classList.add("is-selectable");
    const box = el("input", {
      type: "checkbox", class: "v6-card__select",
      checked: state.library.selection.has(idNum),
      "aria-label": `Pilih ${item.title || item.file_name || "media"}`,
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
    media.append(box);
  }

  const activateCard = () => {
    if (state.library.selectMode && selectable && toggleSelection) toggleSelection();
    else openMediaDetail(item);
  };
  const revealCover = HOVER_REVEAL_CATEGORIES.has(String(item.content_category || "").toLowerCase());
  const card = el(
    "article",
    {
      class: "v6-card"
        + (revealCover ? " v6-card--hover-cover" : "")
        + (selectable && state.library.selection.has(idNum) ? " is-selected" : ""),
      tabindex: "0",
      role: selectable ? null : "button",
      "aria-label": item.title || item.file_name || "Media",
      onclick: activateCard,
      onkeydown: (event) => {
        if (event.target !== card) return;
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        activateCard();
      },
    },
    media,
    el("div", { class: "v6-card__body" },
      el("h3", { class: "v6-card__title", text: item.title || item.file_name }),
      el("div", { class: "v6-card__sub" },
        el("span", { text: item.year ? String(item.year) : "" }),
        el("span", { text: item.source_type === "cloud" ? "TorBox" : "Lokal" })
      ),
      item.smart_reason
        ? el("span", { class: "v6-card__reason", text: item.smart_reason, title: item.smart_reason })
        : null
    )
  );
  return card;
}

export function renderLibraryPagination(ctx, host, totalItems) {
  const { state, el, PAGE_SIZE, hasActiveLibraryFilters, numberLabel, render } = ctx;
  const totalPages = Math.max(1, Math.ceil(totalItems / PAGE_SIZE));
  if (state.page > totalPages) state.page = totalPages;
  host.append(el("div", { class: "v6-pagination" },
    el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Sebelumnya",
      disabled: state.page <= 1,
      onclick: () => { state.page--; render(); window.scrollTo({ top: 0, behavior: "smooth" }); },
    }),
    el("span", {
      class: "v6-pagination__info",
      text: state.catalogHasMore && !hasActiveLibraryFilters()
        ? `Halaman ${state.page} dari ${totalPages} · ${numberLabel(totalItems)} dari ${numberLabel(state.catalogTotal)} item`
        : `Halaman ${state.page} dari ${totalPages} · ${numberLabel(totalItems)} item`,
    }),
    el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Berikutnya",
      disabled: state.page >= totalPages,
      onclick: () => { state.page++; render(); window.scrollTo({ top: 0, behavior: "smooth" }); },
    })
  ));
}

export function renderLibraryGrid(ctx, pageItems) {
  const { state, el, emptyState } = ctx;
  return pageItems.length
    ? el("div", { class: "v6-grid" }, ...pageItems.map((item) => renderLibraryCard(ctx, item, state.library.selectMode)))
    : emptyState("Tidak ada item yang cocok", "Ubah kata kunci atau kombinasi filter.");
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
      "Katalog gagal dimuat",
      state.bootError,
      [el("button", {
        class: "v6-btn v6-btn--primary", type: "button", text: "Coba lagi",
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
          }, { busyText: "Memuat..." });
        },
      })]
    ));
    return;
  }

  // Fresh install: no catalog, no error. Mirror the Home CTA so a brand-new
  // library shows a "sync or scan" action instead of a filter-mismatch message.
  if (!state.items.length) {
    host.append(emptyState(
      "Katalog masih kosong",
      "Sinkronkan TorBox Cloud atau pindai folder lokal untuk mulai membangun katalog.",
      [
        el("button", { class: "v6-btn v6-btn--primary", type: "button", text: "Sync Cloud", onclick: () => runTask("sync") }),
        el("button", { class: "v6-btn", type: "button", text: "Scan Lokal", onclick: () => runTask("scan") }),
      ]
    ));
    return;
  }

  const chips = el("div", { class: "v6-chips" });
  for (const [k, label] of Object.entries(CAT_LABELS)) {
    chips.append(el("button", {
      class: "v6-chip" + (state.cat === k ? " is-active" : ""),
      type: "button", text: label,
      onclick: () => { state.cat = k; state.page = 1; state.library.selection.clear(); render(); },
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
    statTile(numberLabel(total), "Total katalog", `${numberLabel(movieCount)} film · ${numberLabel(seriesCount)} serial`),
    statTile(numberLabel(withMeta), "Metadata lengkap", `${numberLabel(Math.max(0, total - withMeta))} belum`),
    statTile(numberLabel(withSub), "Subtitle siap", `${Math.round(pct(withSub, Math.max(1, total)))}% katalog`),
    statTile(numberLabel(adultCount), "JAV & Adult", `${numberLabel(indoCount)} Indonesia`),
    statTile(numberLabel(watchedCount), "Sudah ditonton", `${numberLabel(Math.max(0, total - watchedCount))} belum`),
    statTile(numberLabel(uncategorizedCount), "Belum terkategori", "Perlu klasifikasi ulang")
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
      el("h2", { class: "v6-section-title", text: `Katalog (${numberLabel(filteredHeaderCount)})` }),
      state.catalogHasMore
        ? el("span", {
            class: "v6-panel__note",
            text: `${numberLabel(state.items.length)} dari ${numberLabel(state.catalogTotal)} item dimuat`,
          })
        : null,
      state.catalogLoading && state.catalogHasMore && hasActiveLibraryFilters()
        ? el("span", { class: "v6-panel__note", text: "Memuat seluruh katalog untuk filter…" })
        : null,
      state.q ? el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Hapus pencarian", onclick: () => { state.q = ""; const input = document.getElementById("v6-search-input"); if (input) input.value = ""; state.page = 1; render(); } }) : null,
      el("button", {
        class: "v6-btn v6-btn--sm" + (state.library.selectMode ? " v6-btn--primary" : ""),
        type: "button",
        text: state.library.selectMode ? "Selesai pilih" : "Pilih item",
        onclick: () => {
          state.library.selectMode = !state.library.selectMode;
          if (!state.library.selectMode) state.library.selection.clear();
          render();
        },
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button",
        text: state.library.audit.busy ? "Mengaudit..." : "Audit subtitle",
        disabled: state.library.audit.busy,
        onclick: (e) => {
          const btn = e.currentTarget;
          return typeof runAsyncAction === "function"
            ? runAsyncAction(btn, () => startSubtitleAudit(), { busyText: "Mengaudit..." })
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
        text: state.catalogLoading ? "Memuat..." : `Muat lebih banyak (${numberLabel(state.catalogTotal - state.items.length)} item)`,
        disabled: state.catalogLoading,
        onclick: (e) => {
          const btn = e.currentTarget;
          return typeof runAsyncAction === "function"
            ? runAsyncAction(btn, () => loadMoreCatalog(), { busyText: "Memuat..." })
            : loadMoreCatalog();
        },
      })
    ));
  }
}
