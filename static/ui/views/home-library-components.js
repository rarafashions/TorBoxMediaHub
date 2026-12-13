/* Shared Home and Library view fragments.
 *
 * These fragments are intentionally dependency-injected. They can move out of
 * gui-v6.js without importing controller state or creating a second state
 * store.
 */

import { ICON } from "../core/dom.js";

export function renderHomeExplore(ctx) {
  const {
    state, el, catalogTotals, catalogCategoryCounts, CAT_LABELS,
    numberLabel, pct, goLibrary, showView,
  } = ctx;
  const totals = catalogTotals();
  const statChip = (value, label, note, onclick) => el("button", {
    class: "v6-chip v6-chip--stat", type: "button", onclick,
    "aria-label": `${label}: ${value}${note ? `, ${note}` : ""}`,
  },
    el("span", { class: "v6-chip__value", text: String(value) }),
    el("span", { class: "v6-chip__meta" },
      el("span", { class: "v6-chip__label", text: label }),
      note ? el("span", { class: "v6-chip__note", text: note }) : null
    )
  );
  const catOrder = ["general_movie", "tv_show", "anime", "donghua", "jav", "indo", "indo_movie", "english_adult", "uncategorized"];
  const catCounts = catalogCategoryCounts();
  const cats = catOrder.map((cat) => ({ cat, count: catCounts[cat] || 0 })).filter((c) => c.count > 0);
  const catTile = ({ cat, count }) => el("button", {
    class: "v6-cat-card", type: "button", onclick: () => goLibrary({ cat }),
    "aria-label": `${CAT_LABELS[cat] || cat}, ${numberLabel(count)} item`,
  },
    el("span", { class: "v6-cat-card__label", text: CAT_LABELS[cat] || cat }),
    el("span", { class: "v6-cat-card__right" },
      el("span", { class: "v6-cat-card__count", text: numberLabel(count) }),
      el("span", { class: "v6-cat-card__arrow", "aria-hidden": "true", text: "→" })
    )
  );
  return el("section", { class: "v6-home-explore" },
    el("div", { class: "v6-section-head" },
      el("h2", { class: "v6-section-title", text: "Jelajah Katalog" }),
      el("span", { class: "v6-panel__note", text: "Pilih kategori untuk membuka hasil yang sudah difilter." })
    ),
    el("div", { class: "v6-home-statstrip" },
      statChip(numberLabel(totals.total), "Total item", `${numberLabel(totals.cloud)} cloud · ${numberLabel(totals.local)} lokal`, () => showView("stats")),
      statChip(numberLabel(totals.watched), "Sudah ditonton", `${numberLabel(totals.total - totals.watched)} belum`, () => goLibrary({ filters: { watched: "watched" } })),
      statChip(numberLabel(totals.hasSub), "Punya subtitle", `${Math.round(pct(totals.hasSub, Math.max(1, totals.total)))}% katalog`, () => goLibrary({ filters: { sub: "has" } })),
      statChip(numberLabel(state.playlists.length), "Playlist", "Kelola & putar", () => showView("playlists"))
    ),
    cats.length ? el("div", { class: "v6-home-catgrid" }, ...cats.map(catTile)) : null
  );
}

export function renderLibraryFilters(ctx) {
  const { state, el, filterField, selectInput, render } = ctx;
  const f = state.library.filters;
  const update = (patch) => {
    Object.assign(f, patch);
    state.page = 1;
    state.library.selection.clear();
    render();
  };
  const panel = el("div", { class: "v6-filters", id: "v6-library-filters" },
    filterField("Urutkan", selectInput([
      ["newest", "Terbaru"], ["oldest", "Terlama"], ["title", "Judul A-Z"],
      ["rating", "Rating bintang"], ["rated", "Rating metadata"], ["runtime", "Durasi terpanjang"],
      ["year", "Tahun"], ["size", "Ukuran terbesar"], ["progress", "Progres menonton"],
    ], state.library.sort, (v) => { state.library.sort = v; state.page = 1; render(); }, "Urutkan katalog")),
    filterField("Sumber", selectInput([["all", "Semua sumber"], ["cloud", "TorBox Cloud"], ["local", "Lokal"]], f.source, (v) => update({ source: v }), "Filter sumber")),
    filterField("Kualitas", selectInput([["all", "Semua kualitas"], ["2160", "4K / 2160p"], ["1440", "1440p"], ["1080", "1080p"], ["720", "720p"], ["sd", "SD (≤576p)"], ["unknown", "Tanpa info"]], f.quality, (v) => update({ quality: v }), "Filter kualitas")),
    filterField("Status tonton", selectInput([["all", "Semua"], ["unwatched", "Belum ditonton"], ["watched", "Sudah ditonton"]], f.watched, (v) => update({ watched: v }), "Filter status tonton")),
    filterField("Subtitle", selectInput([["all", "Semua"], ["has", "Ada subtitle"], ["none", "Tanpa subtitle"]], f.sub, (v) => update({ sub: v }), "Filter subtitle")),
    filterField("Kualitas subtitle", selectInput([["all", "Semua"], ["healthy", "Sehat"], ["warning", "Perlu dicek"], ["invalid", "Bermasalah"], ["not_applicable", "Embedded"], ["not_available", "Belum diaudit"]], f.subq, (v) => update({ subq: v }), "Filter kualitas subtitle")),
    filterField("Metadata", selectInput([["all", "Semua"], ["has", "Sudah ada"], ["none", "Belum ada"]], f.meta, (v) => update({ meta: v }), "Filter metadata")),
    filterField("Cover", selectInput([["all", "Semua"], ["has", "Ada cover"], ["missing", "Tanpa cover"]], f.poster, (v) => update({ poster: v }), "Filter cover")),
    filterField("Klasifikasi", selectInput([["all", "Semua"], ["classified", "Terklasifikasi"], ["needs_review", "Perlu tinjauan"], ["manual", "Manual"], ["pending", "Belum tercatat"]], f.review, (v) => update({ review: v }), "Filter klasifikasi")),
    filterField("Playlist", selectInput([["all", "Semua item"], ["unassigned", "Belum di playlist"], ["assigned", "Sudah di playlist"]], f.scope, (v) => update({ scope: v }), "Filter playlist"))
  );

  // The fold matters on a phone only (CSS hides the toggle elsewhere). Start
  // closed there so ten selects do not fill the viewport, open on a desktop.
  if (typeof state.library.filtersOpen !== "boolean") {
    const narrow = typeof window !== "undefined" && window.matchMedia
      && window.matchMedia("(max-width: 899px)").matches;
    state.library.filtersOpen = !narrow;
  }
  const activeCount = Object.values(f).filter((v) => v && v !== "all").length;

  // Toggling in place keeps keyboard focus; the flag survives a re-render.
  const toggle = el("button", {
    class: "v6-btn v6-btn--sm v6-filters-toggle" + (state.library.filtersOpen ? " is-open" : ""),
    type: "button",
    "aria-expanded": state.library.filtersOpen ? "true" : "false",
    "aria-controls": "v6-library-filters",
    onclick: (event) => {
      const btn = event.currentTarget;
      const wrap = btn.closest(".v6-filters-wrap");
      if (!wrap) return;
      const open = wrap.classList.contains("is-collapsed");
      state.library.filtersOpen = open;
      wrap.classList.toggle("is-collapsed", !open);
      btn.classList.toggle("is-open", open);
      btn.setAttribute("aria-expanded", open ? "true" : "false");
    },
  },
    el("span", { class: "v6-filters-icon", html: ICON.filter }),
    el("span", { text: "Filter & urutan" }),
    activeCount
      ? el("span", {
        class: "v6-filters-count", text: String(activeCount),
        "aria-label": `${activeCount} filter aktif`,
      })
      : null,
    el("span", { class: "v6-filters-chevron", html: ICON.chevD })
  );

  return el("div", {
    class: "v6-filters-wrap" + (state.library.filtersOpen ? "" : " is-collapsed"),
  }, el("div", { class: "v6-filters-head" }, toggle), panel);
}
