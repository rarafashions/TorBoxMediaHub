/* Intelligence view module (migrated from gui-v6.js with full parity). */
export const INTELLIGENCE_VIEW = Object.freeze({
  name: "intelligence",
  fallback: "gui-v6.js",
  status: "migrated",
});

export async function loadIntelligenceView(ctx, force) {
  const { state, api, render } = ctx;
  const intel = state.intelligence;
  if (intel.loading || (!force && intel.data && Date.now() - intel.loadedAt < 30000)) return;
  intel.loading = true;
  intel.error = "";
  render();
  const [main, deletions] = await Promise.allSettled([
    api("/api/library-intelligence"),
    api("/api/library-intelligence/deletions?days=7&limit=30"),
  ]);
  if (main.status === "fulfilled") {
    intel.data = main.value;
  } else {
    intel.error = (main.reason && main.reason.message) || "Gagal memuat Library Intelligence.";
  }
  if (deletions.status === "fulfilled") {
    intel.deletions = deletions.value;
    intel.deletionsError = "";
  } else {
    intel.deletionsError = (deletions.reason && deletions.reason.message) || "Gagal memuat laporan penghapusan.";
  }
  intel.loadedAt = Date.now();
  intel.loading = false;
  render();
}

function openLibrarySearch(ctx, keyword) {
  const { state, recordSearch, showView } = ctx;
  state.q = String(keyword || "").trim();
  state.cat = "all";
  recordSearch(state.q, "library");
  const input = document.getElementById("v6-search-input");
  if (input) input.value = state.q;
  showView("library");
}

export function renderIntelligenceView(host, ctx) {
  const {
    state, el, row, panel, pill, emptyState, api, confirmDialog, toast,
    numberLabel, openMediaDetail, discoveryDateLabel, discoveryRemovalReason, runAsyncAction,
    dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat,
  } = ctx;
  const intel = state.intelligence;
  if (!intel.data && !intel.loading) { loadIntelligenceView(ctx, false); return; }
  const data = intel.data || {};

  if (intel.loading && !intel.data) {
    host.append(el("p", { class: "v6-panel__empty", text: "Memuat data Library Intelligence..." }));
    return;
  }
  if (intel.error) {
    host.append(emptyState("Library Intelligence tidak dapat dimuat", intel.error));
    return;
  }

  const tags = (data.tags || []).slice(0, 80);
  const clampTags = tags.length > 12;
  const tagChips = el("div", {
    class: clampTags ? "v6-chips v6-chips--clamp" : "v6-chips",
    id: "intel-tag-chips",
  });
  tags.forEach((entry) => tagChips.append(el("button", {
    class: "v6-chip", type: "button", title: `Tampilkan ${entry.count} video dengan tag ${entry.tag}`,
    onclick: () => openLibrarySearch(ctx, entry.tag),
  }, `${entry.tag} (${numberLabel(entry.count)})`)));

  // On a phone the chip wall is taller than the panel it lives in, and a
  // sideways scroll with a hidden scrollbar hides 76 of 80 tags. Two rows plus
  // an explicit "Lihat semua" keeps every tag one tap away.
  const tagPanelBody = el("div", { class: "v6-chips-wrap" }, tagChips);
  if (clampTags) {
    const expandLabel = `Lihat semua (${numberLabel(tags.length)})`;
    const tagExpand = el("button", {
      class: "v6-chip v6-chip--more",
      type: "button",
      "aria-controls": "intel-tag-chips",
      "aria-expanded": "false",
      text: expandLabel,
    });
    tagExpand.addEventListener("click", () => {
      const expanded = tagChips.classList.toggle("is-expanded");
      tagExpand.setAttribute("aria-expanded", String(expanded));
      tagExpand.textContent = expanded ? "Lebih sedikit" : expandLabel;
      if (!expanded) tagExpand.scrollIntoView({ block: "nearest" });
    });
    tagPanelBody.append(tagExpand);
  }

  const searches = (data.searches || []).slice(0, 25);
  const searchRows = searches.map((entry, index) => {
    const node = row(
      `${index + 1}. ${entry.keyword}`,
      `${numberLabel(entry.search_count || 1)} pencarian · terakhir dari ${entry.last_source || "library"}`,
      pill(entry.search_count || 1)
    );
    node.tabIndex = 0;
    node.setAttribute("role", "button");
    node.setAttribute("aria-label", `Ulangi pencarian ${entry.keyword}`);
    node.style.cursor = "pointer";
    node.addEventListener("click", () => openLibrarySearch(ctx, entry.keyword));
    node.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      openLibrarySearch(ctx, entry.keyword);
    });
    return node;
  });

  const related = (data.related || []).slice(0, 20);
  const relatedRows = related.map((entry) => row(
    `${entry.title || entry.series_title || "Tanpa judul"}${entry.year ? ` (${entry.year})` : ""}`,
    entry.shared_tag ? `Kemiripan: ${entry.shared_tag}` : (entry.genres || []).slice(0, 3).join(" · "),
    el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Buka",
      onclick: () => {
        const item = state.items.find((x) => Number(x.id) === Number(entry.id));
        if (item) openMediaDetail(item);
        else openLibrarySearch(ctx, entry.title || "");
      },
    })
  ));

  const deletionData = intel.deletions || {};
  const deleteTotals = deletionData.totals || {};
  const tombstoneStats = deletionData.tombstones || {};
  const periodDays = deletionData.window_days || 7;
  const recentDeletions = (deletionData.recent || []).slice(0, 20);
  const tombstoneFailures = (deletionData.tombstone_failures || []).slice(0, 10);
  const storageLabel = (value) => (value === "local" ? "Local Disk" : value === "cloud" ? "TorBox Cloud" : "Sumber tidak dikenal");
  const deletionRows = recentDeletions.map((entry) => {
    const status = ["deleted", "skipped", "failed"].includes(entry.status) ? entry.status : "failed";
    const detail = [
      storageLabel(entry.source_type),
      discoveryDateLabel(entry.created_at),
      entry.playlist_id ? `Playlist #${entry.playlist_id}` : "",
      entry.error || "",
    ].filter(Boolean).join(" · ");
    return row(
      entry.title || entry.file_name || `Media #${entry.media_id || "?"}`,
      detail,
      pill(status)
    );
  });
  const sourceRows = (deletionData.by_source || []).map((entry) => row(
    storageLabel(entry.source),
    `${numberLabel(entry.deleted)} dihapus · ${numberLabel(entry.skipped)} dilewati · ${numberLabel(entry.failed)} gagal`,
    el("span", { class: "v6-row__sub", text: numberLabel(entry.total) })
  ));
  const failureRows = tombstoneFailures.map((entry) => row(
    entry.title || entry.file_name || `Media #${entry.media_id || "?"}`,
    `${discoveryDateLabel(entry.created_at)} · ${entry.error || "Tombstone tidak tersimpan"}`,
    el("span", { class: "v6-pill v6-pill--failed", text: "TOMBSTONE" })
  ));
  const tombstoneRecent = (deletionData.tombstone_recent || []).slice(0, 10);
  const tombstoneRows = tombstoneRecent.map((entry) => row(
    entry.title || entry.file_name || "Tanpa judul",
    [
      storageLabel(entry.source_type),
      discoveryRemovalReason(entry.delete_reason),
      discoveryDateLabel(entry.deleted_at),
    ].filter(Boolean).join(" · "),
    el("span", { class: "v6-pill v6-pill--deleted", text: "RIWAYAT" })
  ));

  host.append(dashWrap(
    dashHead(
      "Library Intelligence",
      `Tag, pencarian teratas, dan laporan penghapusan ${numberLabel(periodDays)} hari terakhir.`,
      [
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Segarkan", disabled: intel.loading, onclick: async (e) => {
          await runAsyncAction(e.currentTarget, () => loadIntelligenceView(ctx, true), { busyText: "Memuat..." });
        } }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Hapus riwayat",
          disabled: !(data.searches || []).length,
           onclick: async (e) => {
            if (!await confirmDialog({
              title: "Hapus riwayat pencarian",
              message: "Hapus seluruh riwayat pencarian?",
              confirmLabel: "Hapus riwayat",
            })) return;
             try {
               await runAsyncAction(e.currentTarget, async () => {
                 await api("/api/library-intelligence/searches", { method: "DELETE" });
                 await loadIntelligenceView(ctx, true);
                 toast("Riwayat pencarian dihapus");
               }, { busyText: "Menghapus..." });
             } catch (err) { toast(err.message); }
          },
        }),
      ]
    ),
    miniStats(
      miniStat(numberLabel(tags.length), "Tag genre", "dari metadata"),
      miniStat(numberLabel(searches.length), "Kata kunci", "riwayat pencarian"),
      miniStat(numberLabel(related.length), "Terkait", "rekomendasi"),
      miniStat(numberLabel(deleteTotals.total), "File dihapus", `${numberLabel(periodDays)} hari`)
    ),
    dashGrid(
      dashCol(
        panel("Tag genre", [], tagChips.childElementCount
          ? tagPanelBody
          : el("p", { class: "v6-panel__empty", text: "Belum ada tag genre pada metadata library." }), `${numberLabel(tags.length)} tag`),
        panel("Terkait di Library", [], relatedRows.length
          ? el("div", { class: "v6-rowlist" }, ...relatedRows)
          : el("p", { class: "v6-panel__empty", text: "Belum ada rekomendasi terkait." }), `${numberLabel(related.length)} item`)
      ),
      dashCol(
        panel("Pencarian teratas", [], searchRows.length
          ? el("div", { class: "v6-rowlist" }, ...searchRows)
          : el("p", { class: "v6-panel__empty", text: "Riwayat akan terisi saat Anda mencari dari Library, Discovery, atau Roxxy." }), `${numberLabel(searches.length)} kata kunci`),
        panel("Laporan penghapusan media", [], el("div", null,
          miniStats(
            miniStat(numberLabel(deleteTotals.deleted), "File dihapus", "periode ini"),
            miniStat(numberLabel(deleteTotals.skipped), "Dilewati", "storage tidak dipilih"),
            miniStat(numberLabel(deleteTotals.failed), "Gagal", "hapus tidak tuntas")
          ),
          el("p", { class: "v6-panel__note", style: "margin:10px 0 0", text: `${numberLabel(deleteTotals.tombstone_failed)} tombstone gagal · ${numberLabel(tombstoneStats.total)} tombstone tersimpan` }),
          sourceRows.length
            ? el("div", { class: "v6-rowlist", style: "margin-top:8px" }, ...sourceRows)
            : el("p", { class: "v6-panel__empty", text: intel.deletionsError || "Belum ada aktivitas hapus media pada periode ini." })
        ), `${numberLabel(deleteTotals.total)} aktivitas`)
      ),
      dashCol(
        panel("Penghapusan terbaru", [], recentDeletions.length
          ? el("div", { class: "v6-rowlist" }, ...deletionRows)
          : el("p", { class: "v6-panel__empty", text: intel.deletionsError || "Riwayat terisi setelah Anda menghapus file." }), `${numberLabel(recentDeletions.length)} terbaru`),
        panel("Riwayat tombstone terbaru", [], tombstoneRows.length
          ? el("div", { class: "v6-rowlist" }, ...tombstoneRows)
          : el("p", { class: "v6-panel__empty", text: "Belum ada riwayat tombstone." }), `${numberLabel(tombstoneStats.total)} tersimpan`),
        panel("Kegagalan tombstone", [], tombstoneFailures.length
          ? el("div", { class: "v6-rowlist" }, ...failureRows)
          : el("p", { class: "v6-panel__empty", text: intel.deletionsError || "Tidak ada kegagalan tombstone." }), `${numberLabel(tombstoneFailures.length)} terbaru`)
      )
    )
  ));
}
