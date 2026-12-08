/* TorBox Media Hub - module: views/library.js (dipisah dari home.js) */
import { cardButton, statTile } from "../components/card.js";
import { chipRow, filterField, selectNode, sortOptionsFor } from "../components/controls.js";
import { categoryCounts, computedCounts, isDefaultFilters, libraryEntries, scopeCounts } from "../core/catalog.js";
import { CATEGORY_ORDER } from "../core/constants.js";
import { $, ICON, el } from "../core/dom.js";
import { catLabel, numberLabel } from "../core/format.js";
import { goLibrary, render, resetFilters, updateFilters, viewHead } from "../core/router.js";
import { state } from "../core/state.js";
import { loadAll } from "../core/store.js";
import { runTask } from "../core/tasks.js";
import { renderBulkbar, toggleSelectMode } from "../selection.js";
import { dfSeriesCount } from "./home.js";
function renderLibrary() {
    const counts = categoryCounts();
    const entries = libraryEntries();
    const totalItems = state.items.length;
    const shownItems = entries.reduce((acc, e) => acc + (e.kind === "series" ? e.total : 1), 0);

    const actions = [
      el("button", {
        class: "btn btn--ghost btn--sm",
        type: "button",
        html: `${ICON.refresh}<span>Segarkan</span>`,
        onclick: () => loadAll(),
      }),
      el("button", {
        class: "toggle" + (state.selectMode ? " is-on" : ""),
        type: "button",
        "aria-pressed": state.selectMode ? "true" : "false",
        onclick: () => toggleSelectMode(),
      }, el("span", { class: "toggle__dot" }), el("span", { text: state.selectMode ? "Selesai pilih" : "Pilih" })),
    ];

    const chips = [{ value: "all", label: "Semua", count: Object.values(counts).reduce((a, b) => a + b, 0) }];
    for (const cat of CATEGORY_ORDER) {
      if (counts[cat]) chips.push({ value: cat, label: catLabel(cat), count: counts[cat] });
    }
    const chipRowNode = chipRow({
      label: "Filter kategori",
      items: chips.map((c) => ({
        label: c.label,
        count: c.count,
        active: state.filters.cat === c.value,
        onclick: () => updateFilters({ cat: c.value }),
      })),
    });

    const scopes = scopeCounts();
    const scopeChips = chipRow({
      label: "Filter playlist",
      items: [
        { value: "all", label: "Semua item", count: scopes.all },
        { value: "unassigned", label: "Belum di playlist", count: scopes.unassigned },
        { value: "assigned", label: "Sudah di playlist", count: scopes.assigned },
      ].map((s) => ({
        label: s.label,
        count: s.count,
        active: state.filters.scope === s.value,
        onclick: () => updateFilters({ scope: s.value }),
      })),
    });
    scopeChips.classList.add("chips--scope");

    const filters = el(
      "div",
      { class: "filters" },
      filterField(
        "Sumber",
        selectNode(
          [
            { value: "all", label: "Semua sumber" },
            { value: "cloud", label: "TorBox Cloud" },
            { value: "local", label: "Lokal" },
          ],
          state.filters.source,
          (v) => updateFilters({ source: v })
        )
      ),
      filterField(
        "Kualitas",
        selectNode(
          [
            { value: "all", label: "Semua kualitas" },
            { value: "2160", label: "4K / 2160p" },
            { value: "1440", label: "1440p" },
            { value: "1080", label: "1080p" },
            { value: "720", label: "720p" },
            { value: "sd", label: "SD (≤576p)" },
            { value: "unknown", label: "Tanpa info" },
          ],
          state.filters.quality,
          (v) => updateFilters({ quality: v })
        )
      ),
      filterField(
        "Status tonton",
        selectNode(
          [
            { value: "all", label: "Semua" },
            { value: "unwatched", label: "Belum ditonton" },
            { value: "watched", label: "Sudah ditonton" },
          ],
          state.filters.watched,
          (v) => updateFilters({ watched: v })
        )
      ),
      filterField(
        "Subtitle",
        selectNode(
          [
            { value: "all", label: "Semua" },
            { value: "has", label: "Ada subtitle" },
            { value: "none", label: "Tanpa subtitle" },
            { value: "missing_eligible", label: "Belum ada (dicari)" },
          ],
          state.filters.sub,
          (v) => updateFilters({ sub: v })
        )
      ),
      filterField(
        "Metadata",
        selectNode(
          [
            { value: "all", label: "Semua" },
            { value: "has", label: "Ada metadata" },
            { value: "none", label: "Metadata belum ada" },
          ],
          state.filters.meta,
          (v) => updateFilters({ meta: v })
        )
      ),
      filterField(
        "Cover",
        selectNode(
          [
            { value: "all", label: "Semua" },
            { value: "has", label: "Ada cover" },
            { value: "missing", label: "Cover belum ada" },
          ],
          state.filters.poster,
          (v) => updateFilters({ poster: v })
        )
      ),
      filterField(
        "Status klasifikasi",
        selectNode(
          [
            { value: "all", label: "Semua status" },
            { value: "needs_review", label: "Needs Review" },
            { value: "classified", label: "Terklasifikasi" },
            { value: "manual", label: "Manual" },
          ],
          state.filters.review,
          (v) => updateFilters({ review: v })
        )
      ),
      filterField(
        "Urutkan",
        selectNode(sortOptionsFor("library"), state.filters.sort, (v) => updateFilters({ sort: v }))
      ),
      el(
        "button",
        {
          class: "toggle" + (state.filters.grouped ? " is-on" : ""),
          type: "button",
          "aria-pressed": state.filters.grouped ? "true" : "false",
          onclick: () => updateFilters({ grouped: !state.filters.grouped }),
        },
        el("span", { class: "toggle__dot" }),
        el("span", { text: state.filters.grouped ? "Serial digabung" : "Episode terpisah" })
      ),
      !isDefaultFilters()
        ? el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Reset filter", onclick: resetFilters })
        : null
    );

    const resultbar = el(
      "div",
      { class: "resultbar" },
      el("span", { class: "resultbar__count", text: `${numberLabel(entries.length)} judul` }),
      el("span", { text: `· ${numberLabel(shownItems)} item ditampilkan dari ${numberLabel(totalItems)}` }),
      state.q ? el("span", { text: `· pencarian "${state.q}"` }) : null,
      el("span", { class: "resultbar__spacer" }),
      entries.length > state.limit
        ? el("span", { text: `Menampilkan ${numberLabel(Math.min(state.limit, entries.length))} teratas` })
        : null
    );

    const completeness = computedCounts();
    const completenessPanel = el(
      "div",
      { class: "panel", style: "margin:0 var(--gutter) 16px" },
      el("div", { class: "panel__head" },
        el("h2", { class: "panel__title", text: "Pusat Kelengkapan Library" }),
        el("span", { class: "panel__note", style: "margin:0", text: "Pilih angka untuk melihat item yang perlu ditangani." })
      ),
      el("div", { class: "panel__body" },
        el("div", { class: "stat-strip", style: "padding:0" },
          statTile(numberLabel(completeness.total - completeness.poster), "Tanpa cover", "Buka item dan coba cover ulang", () => {
            state.q = ""; if ($("#v2-search")) $("#v2-search").value = ""; goLibrary({ poster: "missing" });
          }),
          statTile(numberLabel(completeness.total - completeness.meta), "Tanpa metadata", "Buka item atau jalankan Enrich", () => {
            state.q = ""; if ($("#v2-search")) $("#v2-search").value = ""; goLibrary({ meta: "none" });
          }),
          statTile(numberLabel(completeness.subEligibleTotal - completeness.subEligible), "Tanpa subtitle yang dicari", "Konten Indo dan Adult yang dikecualikan tidak dihitung", () => {
            state.q = ""; if ($("#v2-search")) $("#v2-search").value = ""; goLibrary({ sub: "missing_eligible" });
          })
        ),
        el("div", { class: "detail__actions", style: "margin-top:12px" },
          el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Enrich metadata yang kurang", onclick: () => runTask("enrich", "Enrich metadata") }),
          el("button", { class: "btn btn--ghost btn--sm", type: "button", text: "Cari subtitle yang kurang", onclick: () => runTask("subtitle", "Fetch subtitles") })
        )
      )
    );

    const grid = el("div", { class: "lib-grid" });
    if (!entries.length) {
      grid.append(
        el(
          "div",
          { class: "empty", style: "grid-column:1/-1" },
          el("p", { class: "empty__title", text: "Tidak ada hasil" }),
          el("p", { text: "Coba longgarkan filter atau hapus kata pencarian." }),
          el("button", { class: "btn btn--ghost", style: "margin-top:14px", type: "button", text: "Reset filter", onclick: resetFilters })
        )
      );
    } else {
      const visible = entries.slice(0, state.limit);
      for (const entry of visible) {
        const card = cardButton(entry, { selectable: true });
        if (card) grid.append(card);
      }
      if (entries.length > state.limit) {
        grid.append(
          el(
            "div",
            { style: "grid-column:1/-1;display:flex;justify-content:center;padding:18px 0" },
            el("button", {
              class: "btn btn--ghost",
              type: "button",
              text: `Muat lebih banyak (${numberLabel(entries.length - state.limit)} tersisa)`,
              onclick: () => {
                state.limit += 60;
                render();
              },
            })
          )
        );
      }
    }

    const head = viewHead(
      "Library",
      `${numberLabel(totalItems)} item · ${numberLabel(counts.general_movie || 0)} film · ${numberLabel(dfSeriesCount())} serial`,
      actions
    );
    const v3 = document.body.classList.contains("v3-app");
    const wrap = v3
      ? el("section", { class: "view" },
          el("div", { class: "v3-sticky-controls v3-sticky-controls--library" }, head, chipRowNode, scopeChips, filters, resultbar),
          grid,
          completenessPanel)
      : el("section", { class: "view" }, head, completenessPanel, chipRowNode, scopeChips, filters, resultbar, grid);

    if (state.selectMode) {
      const bar = renderBulkbar(entries);
      if (bar) wrap.append(bar);
    }

    return wrap;
  }
export { renderLibrary };