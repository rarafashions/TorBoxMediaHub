/* Stats view module (migrated from gui-v6.js with full parity). */
export const STATS_VIEW = Object.freeze({
  name: "stats",
  fallback: "gui-v6.js",
  status: "migrated",
});

export function renderStatsView(host, ctx) {
  const {
    state, el, row, panel, pill, statTile, progressBar,
    api, jsonBody, toast, render, refreshBootstrap, runTask, runAsyncAction,
    numberLabel, pct, CAT_LABELS, formatBytes,
    catalogTotals, catalogCategoryCounts,
  } = ctx;

  const stats = state.stats || {};
  const totals = catalogTotals();
  const total = totals.total;
  const cloud = totals.cloud;
  const local = totals.local;
  const watched = totals.watched;
  const poster = totals.hasPoster;
  const seriesRows = totals.series;

  const catCounts = catalogCategoryCounts();
  const maxCat = Math.max(1, ...Object.values(catCounts));
  const bars = el("div", { class: "v6-bar-list" });
  Object.entries(catCounts).sort((a, b) => b[1] - a[1]).forEach(([cat, count]) => {
    bars.append(el("div", { class: "v6-bar" },
      el("div", { class: "v6-bar__head" },
        el("span", { text: CAT_LABELS[cat] || cat }),
        el("span", { class: "v6-bar__value", text: numberLabel(count) })
      ),
      progressBar(pct(count, maxCat))
    ));
  });

  const classification = [
    ["Terklasifikasi otomatis", stats.classification_classified_count || 0],
    ["Diklasifikasikan manual", stats.classification_manual_count || 0],
    ["Perlu tinjauan", stats.classification_needs_review_count || 0],
    ["Belum tercatat", stats.classification_pending_count || 0],
  ];

  host.append(
    el("div", { class: "v6-section-head v6-page-header" },
      el("h2", { class: "v6-section-title", text: "Statistik" }),
      // #25: `space-between` spread the three actions across the full header,
      // leaving ~300px of empty gaps. They belong in one group on the right.
      el("div", { class: "v6-page-header__actions" },
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Segarkan", onclick: async (e) => {
          await runAsyncAction(e.currentTarget, async () => {
            await refreshBootstrap(true);
            render();
          }, { busyText: "Memuat..." });
        } }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Backup database",
          onclick: async (e) => {
            const btn = e.currentTarget;
             try {
               await runAsyncAction(btn, async () => {
                 const data = await api("/api/db/backup", jsonBody({}));
                 toast(`Backup dibuat: ${data.backup_file || "ok"}`);
               }, { busyText: "Membuat..." });
             } catch (err) { toast(err.message); }
          },
        }),
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Klasifikasi ulang", onclick: () => runTask("classify") })
      )
    ),
    el("div", { class: "v6-stat-grid" },
      statTile(numberLabel(total), "Total item", `${numberLabel(seriesRows)} baris serial`),
      statTile(numberLabel(cloud), "TorBox Cloud", `${Math.round(pct(cloud, total))}% katalog`),
      statTile(numberLabel(local), "Lokal", `${Math.round(pct(local, total))}% katalog`),
      statTile(numberLabel(watched), "Ditonton", `${Math.round(pct(watched, total))}% katalog`),
      statTile(numberLabel(state.playlists.length), "Playlist", `${numberLabel(stats.assigned_to_playlist_count || 0)} item terdaftar`),
      // #26: `11832 KB` left the size unformatted although `formatBytes` is the
      // shared formatter everywhere else.
      statTile(formatBytes(Number(stats.db_size_kb || 0) * 1024) || "0 B", "Ukuran DB", "SQLite + WAL")
    ),
    el("div", { class: "v6-stats-wrap" },
      panel("Distribusi kategori", [], bars.childElementCount ? bars : el("p", { class: "v6-panel__empty", text: "Belum ada data kategori." })),
      // #26: 48%, 585, and 1.057 sat in one row, mixing coverage, a gap, and a
      // readiness count. Each tile now carries one meaning.
      panel("Kelengkapan data", [], el("div", { class: "v6-coverage" },
        el("span", { class: "v6-coverage__item" },
          el("strong", { text: `${Math.round(pct(poster, Math.max(1, total)))}%` }),
          el("span", { text: `Cover tersedia \u00B7 ${numberLabel(total - poster)} tanpa cover` })
        ),
        el("span", { class: "v6-coverage__item" },
          el("strong", { text: numberLabel(stats.available_for_playlist_count || 0) }),
          el("span", { text: "Item siap playlist" })
        )
      )),
      panel("Status klasifikasi", [], el("div", { class: "v6-rowlist" },
        ...classification.map(([label, value]) => row(label, "", pill(value)))
      ))
    )
  );
}
