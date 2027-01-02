/* Stats view module (migrated from gui-v6.js with full parity). */
import {
  libraryGapProvenance,
  libraryGapProvenanceText,
  libraryMissingCount,
} from "./library-gap-provenance.js";

export const STATS_VIEW = Object.freeze({
  name: "stats",
  fallback: "gui-v6.js",
  status: "migrated",
});

export function renderStatsView(host, ctx) {
  const {
    state, el, row, panel, pill, progressBar,
    api, jsonBody, toast, render, refreshBootstrap, runTask, runAsyncAction,
    numberLabel, pct, CAT_LABELS, formatBytes,
    catalogTotals, catalogCategoryCounts, openLibraryGap,
  } = ctx;

  const running = Boolean(state.task && state.task.running);
  const stats = state.stats || {};
  const totals = catalogTotals();
  const total = totals.total;
  const cloud = totals.cloud;
  const local = totals.local;
  const watched = totals.watched;
  const poster = totals.hasPoster;
  const seriesRows = totals.series;
  const metadata = Number(stats.has_metadata_count || 0);
  const subtitles = Number(stats.has_subtitle_count || 0);

  const share = (value) => Math.round(pct(value, Math.max(1, total)));
  const cloudShare = share(cloud);
  const localShare = share(local);
  const watchedShare = share(watched);
  const coverShare = share(poster);
  const metadataShare = share(metadata);
  const subtitleShare = share(subtitles);
  const missingMetadata = libraryMissingCount(stats, "missing_metadata_count", total, metadata);
  const missingPoster = libraryMissingCount(stats, "missing_poster_count", total, poster);
  const provenanceNote = (kind, aggregate) => {
    const split = libraryGapProvenance(stats, kind, aggregate);
    const filterKey = kind === "metadata" ? "metadata" : "poster";
    const label = kind === "metadata" ? "metadata" : "cover";
    return el("p", {
      class: "v6-panel__note tmh-gap-provenance",
      "data-gap-provenance": kind,
      title: "Actionable means a confirmed non-Indo gap; it does not guarantee a provider match. Source-only rows come from category sources.",
    },
      libraryGapProvenanceText(split, numberLabel),
      split && split.actionable > 0 && typeof openLibraryGap === "function"
        ? el("span", { class: "tmh-gap-provenance__action" },
          el("button", {
            class: "v6-btn v6-btn--sm", type: "button",
            text: `Review all ${numberLabel(aggregate)} missing ${label} items in Library`,
            "aria-label": `Review all ${numberLabel(aggregate)} missing ${label} items in Library; includes source-only and unclassified items`,
            onclick: () => openLibraryGap(filterKey),
          }),
          el("span", { class: "v6-panel__note", text: "Opens the full missing list; source-only or unclassified items may be included." })
        )
        : null
    );
  };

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

  const coverageRow = (label, missing, ratio) => el("div", { class: "v6-bar" },
    el("div", { class: "v6-bar__head" },
      el("span", { text: label }),
      el("span", { class: "v6-bar__value", text: `${ratio}% · ${numberLabel(missing)} missing` })
    ),
    progressBar(ratio)
  );

  const primaryStat = (value, label, note, visual) => el("div", { class: "v6-stat v6-stat--primary" },
    el("span", { class: "v6-stat__value", text: String(value) }),
    el("span", { class: "v6-stat__label", text: label }),
    el("span", { class: "v6-stat__note", text: note }),
    visual || null
  );

  const mixBar = el("span", { class: "v6-stat__mix", "aria-hidden": "true" },
    el("span", { class: "v6-stat__mix-part", style: `width:${cloudShare}%` }),
    el("span", { class: "v6-stat__mix-part v6-stat__mix-part--alt", style: `width:${localShare}%` })
  );

  const classification = [
    ["Auto-classified", stats.classification_classified_count || 0, "ok"],
    ["Classified manually", stats.classification_manual_count || 0, "accent"],
    ["Needs review", stats.classification_needs_review_count || 0, "warn"],
    ["Pending", stats.classification_pending_count || 0, "muted"],
  ];

  host.append(
    el("div", { class: "tmh-stats-shell" },
      el("div", { class: "v6-section-head v6-page-header" },
        el("div", { class: "tmh-stats-head__copy" },
          el("h1", { class: "v6-section-title", text: "Statistics" }),
          el("p", { class: "v6-dash__sub", text: "Inventory totals, metadata readiness, and classification breakdown." })
        ),
        // #25: `space-between` spread the three actions across the full header,
        // leaving ~300px of empty gaps. They belong in one group on the right.
        el("div", { class: "v6-page-header__actions" },
          el("button", { class: "v6-btn v6-btn--sm tmh-action-secondary", type: "button", text: "Refresh", onclick: async (e) => {
            await runAsyncAction(e.currentTarget, async () => {
              await refreshBootstrap(true);
              render();
            }, { busyText: "Loading..." });
          } }),
          el("button", {
            class: "v6-btn v6-btn--sm tmh-action-primary", type: "button", text: "Backup database",
            disabled: running, title: running ? "Wait for the current task to finish" : null,
            onclick: async (e) => {
              const btn = e.currentTarget;
               try {
                 await runAsyncAction(btn, async () => {
                   const data = await api("/api/db/backup", jsonBody({}));
                   toast(`Backup created: ${data.backup_file || "ok"}`);
                 }, { busyText: "Creating..." });
               } catch (err) { toast(err.message); }
            },
          }),
          el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Reclassify pending", disabled: running, title: running ? "Wait for the current task to finish" : null, onclick: () => runTask("classify") })
        )
      ),
      // F22: four primary metrics with a visual share bar, not six equal tiles.
      el("div", { class: "v6-stat-grid v6-stat-grid--primary" },
        primaryStat(numberLabel(total), "Total items", `${numberLabel(seriesRows)} series rows`, mixBar),
        primaryStat(numberLabel(cloud), "TorBox Cloud", `${cloudShare}% of catalog`, progressBar(cloudShare)),
        primaryStat(numberLabel(local), "Local Disk", `${localShare}% of catalog`, progressBar(localShare)),
        primaryStat(numberLabel(watched), "Watched", `${watchedShare}% of catalog`, progressBar(watchedShare))
      ),
      el("div", { class: "v6-stat-facts" },
        el("span", { class: "v6-stat-fact" },
          el("strong", { text: numberLabel(stats.available_for_playlist_count || 0) }),
          el("span", { text: "items ready for playlists" })
        ),
        el("span", { class: "v6-stat-fact" },
          el("strong", { text: numberLabel(state.playlists.length) }),
          el("span", { text: `playlists · ${numberLabel(stats.assigned_to_playlist_count || 0)} items assigned` })
        ),
        // #26: `11832 KB` left the size unformatted although `formatBytes` is the
        // shared formatter everywhere else.
        el("span", { class: "v6-stat-fact" },
          el("strong", { text: formatBytes(Number(stats.db_size_kb || 0) * 1024) || "0 B" }),
          el("span", { text: "database · SQLite + WAL" })
        )
      ),
      el("div", { class: "v6-stats-wrap" },
        // Coverage used to mix a cover percentage with playlist readiness in
        // one row; each bar now measures one readiness signal.
        panel("Library coverage", [], el("div", { class: "v6-bar-list tmh-coverage-list" },
          el("p", { class: "v6-panel__note", text: "Details available across your videos" }),
          coverageRow("Metadata", missingMetadata, metadataShare),
          provenanceNote("metadata", missingMetadata),
          coverageRow("Cover artwork", missingPoster, coverShare),
          provenanceNote("poster", missingPoster),
          coverageRow("Subtitles", stats.missing_subtitle_count ?? (total - subtitles), subtitleShare),
          el("p", { class: "tmh-coverage-note", text: "A failed check is different from a missing detail. Review unavailable items before trying again." })
        )),
        panel("Library composition", [], el("div", { class: "tmh-composition-body" },
          el("p", { class: "v6-panel__note", text: "Videos by source and type" }),
          bars.childElementCount ? bars : el("p", { class: "v6-panel__empty", text: "No category data yet." }),
          el("div", { class: "tmh-sources-block" },
            el("h3", { text: "Sources" }),
            el("div", { class: "tmh-source-summary" },
              el("div", { class: "tmh-source-tile tmh-source-tile--cloud" },
                el("span", { class: "tmh-source-tile__label", text: "TorBox cloud" }),
                el("strong", { text: numberLabel(cloud) }),
                el("small", { text: `${cloudShare}% of library` })
              ),
              el("div", { class: "tmh-source-tile tmh-source-tile--local" },
                el("span", { class: "tmh-source-tile__label", text: "Local folders" }),
                el("strong", { text: numberLabel(local) }),
                el("small", { text: `${localShare}% of library` })
              )
            )
          )
        )),
        panel("Classification status", [], el("div", { class: "v6-rowlist tmh-classification-grid" },
          ...classification.map(([label, value, tone]) => {
            const node = row(label, "", el("span", { class: `v6-pill v6-pill--idle tmh-class-pill--${tone}`, text: numberLabel(value) }));
            node.classList.add("tmh-classification-item", `tmh-classification-item--${tone}`);
            return node;
          })
        ))
      )
    )
  );
}
