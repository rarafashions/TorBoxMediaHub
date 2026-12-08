/* TorBox Media Hub - module: views/series.js (dipisah dari home.js) */
import { cardButton } from "../components/card.js";
import { chipRow, filterField, selectNode, sortOptionsFor } from "../components/controls.js";
import { seriesEntries } from "../core/catalog.js";
import { ICON, el } from "../core/dom.js";
import { numberLabel } from "../core/format.js";
import { render, renderWithHead, viewHead } from "../core/router.js";
import { state } from "../core/state.js";
import { loadAll } from "../core/store.js";
/* ------------------------------- Series ------------------------------- */

  function renderSeriesView() {
    const entries = seriesEntries();
    const chips = chipRow({
      label: "Kategori serial",
      items: [
        { value: "all", label: "Semua serial" },
        { value: "tv_show", label: "Serial TV" },
        { value: "anime", label: "Anime" },
        { value: "donghua", label: "Donghua" },
      ].map((c) => ({
        label: c.label,
        active: state.seriesCat === c.value,
        onclick: () => {
          state.seriesCat = c.value;
          render();
        },
      })),
    });

    const filters = el(
      "div",
      { class: "filters" },
      filterField(
        "Urutkan",
        selectNode(sortOptionsFor("series"), state.seriesSort, (v) => {
          state.seriesSort = v;
          render();
        })
      ),
      el("button", {
        class: "toggle" + (state.seriesSort === "progress" ? " is-on" : ""),
        type: "button",
        text: "Fokus progres terendah",
        onclick: () => {
          state.seriesSort = state.seriesSort === "progress" ? "newest" : "progress";
          render();
        },
      })
    );

    const grid = el("div", { class: "lib-grid" });
    if (!entries.length) {
      grid.append(
        el(
          "div",
          { class: "empty", style: "grid-column:1/-1" },
          el("p", { class: "empty__title", text: "Belum ada serial" }),
          el("p", { text: "Serial TV, anime, dan donghua yang punya nomor episode atau judul seri muncul di sini." })
        )
      );
    } else {
      for (const entry of entries) {
        const card = cardButton(entry);
        if (card) grid.append(card);
      }
    }

    const head = viewHead(
      "Serial",
      `${numberLabel(entries.length)} judul serial · progres episode per judul`,
      [
        el("button", {
          class: "btn btn--ghost btn--sm",
          type: "button",
          html: `${ICON.refresh}<span>Segarkan</span>`,
          onclick: () => loadAll(),
        }),
      ]
    );
    return document.body.classList.contains("v3-app")
      ? el("section", { class: "view" },
          el("div", { class: "v3-sticky-controls" }, head, chips, filters),
          grid)
      : renderWithHead("series", head, [chips, filters, grid]);
  }
export { renderSeriesView };