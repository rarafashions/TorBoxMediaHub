/* TorBox Media Hub - module: views/intelligence.js (dipisah dari home.js) */
import { api, toast } from "../core/api.js";
import { $, ICON, el } from "../core/dom.js";
import { catLabel, numberLabel } from "../core/format.js";
import { render, setView, viewHead } from "../core/router.js";
import { state } from "../core/state.js";
import { openDetail } from "./detail.js";
function loadLibraryIntelligence(force) {
    const intel = state.intelligence;
    if (intel.loading || (!force && intel.data && Date.now() - intel.loadedAt < 30000)) return;
    intel.loading = true;
    intel.error = "";
    api("/api/library-intelligence")
      .then((data) => {
        intel.data = data;
        intel.loadedAt = Date.now();
      })
      .catch((err) => {
        intel.error = err.message || "Gagal memuat Library Intelligence.";
      })
      .finally(() => {
        intel.loading = false;
        if (state.view === "intelligence") render();
      });
  }

function openLibrarySearch(keyword) {
    const query = String(keyword || "").trim();
    state.q = query.toLowerCase();
    state.filters.cat = "all";
    const input = $("#v2-search");
    if (input) input.value = query;
    setView("library");
  }

function renderLibraryIntelligence() {
    const intel = state.intelligence;
    loadLibraryIntelligence(false);
    const data = intel.data || {};
    const actions = [
      el("button", {
        class: "btn btn--ghost btn--sm", type: "button",
        html: `${ICON.refresh}<span>Segarkan</span>`,
        disabled: intel.loading,
        onclick: () => loadLibraryIntelligence(true),
      }),
      el("button", {
        class: "btn btn--ghost btn--sm", type: "button", text: "Hapus riwayat",
        disabled: !(data.searches || []).length,
        onclick: async () => {
          if (!window.confirm("Hapus seluruh riwayat pencarian?")) return;
          try {
            await api("/api/library-intelligence/searches", { method: "DELETE" });
            await loadLibraryIntelligence(true);
            toast("Riwayat pencarian dihapus", "ok");
          } catch (err) { toast(err.message, "error"); }
        },
      }),
    ];
    const status = intel.loading && !intel.data
      ? el("p", { class: "panel__empty", text: "Memuat data Library Intelligence…" })
      : intel.error
        ? el("p", { class: "panel__empty", text: intel.error })
        : null;

    const tags = (data.tags || []).length
      ? el("div", { class: "toolbar", style: "padding:0;max-height:280px;overflow:auto" },
          ...(data.tags || []).map((entry) => el("button", {
            class: "chip", type: "button", title: `Tampilkan ${entry.count} video dengan tag ${entry.tag}`,
            onclick: () => openLibrarySearch(entry.tag),
          }, entry.tag, el("span", { class: "chip__count", text: String(entry.count) }))))
      : el("p", { class: "panel__empty", text: "Belum ada tag genre pada metadata library." });

    const searches = (data.searches || []).length
      ? el("div", { class: "rowlist" }, ...(data.searches || []).map((entry, index) =>
          el("button", {
            class: "row", type: "button", style: "width:100%;text-align:left;cursor:pointer",
            title: `Dicari ${entry.search_count || 1} kali · sumber ${entry.last_source || "library"}`,
            onclick: () => openLibrarySearch(entry.keyword),
          },
            el("span", { class: "row__main" }, el("span", { class: "row__title", text: `${index + 1}. ${entry.keyword}` }),
              el("span", { class: "row__sub", text: `${numberLabel(entry.search_count || 1)} pencarian · terakhir dari ${entry.last_source || "library"}` })),
            el("span", { class: "pill pill--idle", text: numberLabel(entry.search_count || 1) })
          )))
      : el("p", { class: "panel__empty", text: "Riwayat akan terisi saat Anda mencari dari Library, Discovery, atau Roxxy." });

    const related = (data.related || []).length
      ? el("div", { class: "rowlist" }, ...(data.related || []).map((entry) =>
          el("button", {
            class: "row", type: "button", style: "width:100%;text-align:left;cursor:pointer",
            title: `Buka ${entry.title}`,
            onclick: () => { setView("library"); openDetail(entry.id); },
          },
            el("span", { class: "row__main" },
              el("span", { class: "row__title", text: `${entry.title || entry.series_title || "Tanpa judul"}${entry.year ? ` (${entry.year})` : ""}` }),
              el("span", { class: "row__sub", text: `${entry.reason || "Video terkait"} · Mirip dengan ${entry.related_to || "koleksi Anda"}` })),
            el("span", { class: "pill pill--completed", text: catLabel(entry.content_category) })
          )))
      : el("p", { class: "panel__empty", text: "Belum cukup metadata untuk membuat rekomendasi terkait." });

    const panel = (title, body, note) => el("div", { class: "panel" },
      el("div", { class: "panel__head" }, el("h2", { class: "panel__title", text: title })),
      el("div", { class: "panel__body" }, body, note ? el("p", { class: "panel__note", text: note }) : null));
    return el("section", { class: "view" },
      viewHead("Library Intelligence", `${numberLabel(data.total_items || state.items.length)} item · tag, riwayat pencarian, dan rekomendasi`, actions),
      status,
      el("div", { class: "stats-wrap" },
        panel("Daftar Tag", tags, "Pilih tag untuk menampilkan video terkait di Library."),
        panel("Riwayat Pencarian", searches, "50 kata kunci teratas, digabung berdasarkan kata yang sama."),
        panel("Related Videos / Movies", related, "Rekomendasi berdasarkan kesamaan genre, pemeran, studio, kategori, dan tahun.")));
  }
export { loadLibraryIntelligence, openLibrarySearch, renderLibraryIntelligence };