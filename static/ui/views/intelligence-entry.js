/* Intelligence view module (migrated from gui-v6.js with full parity). */
import {
  tasteActionButton, tasteBarsNode, tasteChipsNode, tasteFactsNode, tasteLibraryLink,
} from "./taste-panel.js";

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
    intel.error = (main.reason && main.reason.message) || "Failed to load Library Intelligence.";
  }
  if (deletions.status === "fulfilled") {
    intel.deletions = deletions.value;
    intel.deletionsError = "";
  } else {
    intel.deletionsError = (deletions.reason && deletions.reason.message) || "Failed to load the deletion report.";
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
    loadTasteProfile, goLibrary,
    dashWrap, dashHead, dashGrid, dashCol, miniStats, miniStat,
  } = ctx;
  const intel = state.intelligence;
  if (!intel.data && !intel.loading) { loadIntelligenceView(ctx, false); return; }
  const data = intel.data || {};

  // The taste profile is independent of Library Intelligence; share the Home
  // cache and only fetch when this is the first panel visit.
  const taste = state.taste || {};
  if (!taste.loaded && !taste.loading && typeof loadTasteProfile === "function") {
    loadTasteProfile();
  }

  if (intel.loading && !intel.data) {
    host.append(el("p", { class: "v6-panel__empty", text: "Loading Library Intelligence..." }));
    return;
  }
  if (intel.error) {
    host.append(emptyState("Library Intelligence could not load", intel.error));
    return;
  }

  const tags = (data.tags || []).slice(0, 80);
  const clampTags = tags.length > 12;
  const tagChips = el("div", {
    class: clampTags ? "v6-chips v6-chips--clamp" : "v6-chips",
    id: "intel-tag-chips",
  });
  tags.forEach((entry) => tagChips.append(el("button", {
    class: "v6-chip", type: "button", title: `Show ${numberLabel(entry.count)} videos tagged ${entry.tag}`,
    onclick: () => openLibrarySearch(ctx, entry.tag),
  }, `${entry.tag} (${numberLabel(entry.count)})`)));

  // The tag wall is the densest block on Intelligence. It stays clamped on
  // every viewport so the deletion report leads the page, and an explicit
  // expand control keeps every tag one tap away instead of hiding them behind
  // a silent sideways scroll.
  const tagPanelBody = el("div", { class: "v6-chips-wrap" }, tagChips);
  if (clampTags) {
    const expandLabel = `Show all tags (${numberLabel(tags.length)})`;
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
      tagExpand.textContent = expanded ? "Show fewer tags" : expandLabel;
      if (!expanded) tagExpand.scrollIntoView({ block: "nearest" });
    });
    tagPanelBody.append(tagExpand);
  }

  const searches = (data.searches || []).slice(0, 25);
  const searchRows = searches.map((entry, index) => {
    const node = row(
      `${index + 1}. ${entry.keyword}`,
      `${numberLabel(entry.search_count || 1)} searches · last from ${entry.last_source || "library"}`,
      pill(entry.search_count || 1)
    );
    node.tabIndex = 0;
    node.setAttribute("role", "button");
    node.setAttribute("aria-label", `Repeat search ${entry.keyword}`);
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
    `${entry.title || entry.series_title || "Untitled"}${entry.year ? ` (${entry.year})` : ""}`,
    entry.shared_tag ? `Shared tag: ${entry.shared_tag}` : (entry.genres || []).slice(0, 3).join(" · "),
    el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Open",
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
  const storageLabel = (value) => (value === "local" ? "Local Disk" : value === "cloud" ? "TorBox Cloud" : "Unknown source");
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
    `${numberLabel(entry.deleted)} deleted · ${numberLabel(entry.skipped)} skipped · ${numberLabel(entry.failed)} failed`,
    el("span", { class: "v6-row__sub", text: numberLabel(entry.total) })
  ));
  const failureRows = tombstoneFailures.map((entry) => row(
    entry.title || entry.file_name || `Media #${entry.media_id || "?"}`,
    `${discoveryDateLabel(entry.created_at)} · ${entry.error || "Tombstone not saved"}`,
    el("span", { class: "v6-pill v6-pill--failed", text: "TOMBSTONE" })
  ));
  const tombstoneRecent = (deletionData.tombstone_recent || []).slice(0, 10);
  const tombstoneRows = tombstoneRecent.map((entry) => row(
    entry.title || entry.file_name || "Untitled",
    [
      storageLabel(entry.source_type),
      discoveryRemovalReason(entry.delete_reason),
      discoveryDateLabel(entry.deleted_at),
    ].filter(Boolean).join(" · "),
    el("span", { class: "v6-pill v6-pill--deleted", text: "HISTORY" })
  ));

  const deletionPanel = panel("Deletion report", [], el("div", null,
    miniStats(
      miniStat(numberLabel(deleteTotals.deleted), "Files deleted", "this period"),
      miniStat(numberLabel(deleteTotals.skipped), "Skipped", "storage not selected"),
      miniStat(numberLabel(deleteTotals.failed), "Failed", "delete incomplete")
    ),
    el("p", { class: "v6-panel__note", style: "margin:10px 0 0", text: `${numberLabel(deleteTotals.tombstone_failed)} tombstones failed · ${numberLabel(tombstoneStats.total)} tombstones stored` }),
    sourceRows.length
      ? el("div", { class: "v6-rowlist", style: "margin-top:8px" }, ...sourceRows)
      : el("p", { class: "v6-panel__empty", text: intel.deletionsError || "No media deletion activity in this period." })
  ), `${numberLabel(deleteTotals.total)} actions`);

  // Full taste profile: the Home strip keeps five entries per group, this
  // panel shows the whole top ten with proportional bars and the rating mix.
  const tasteProfile = taste.profile || null;
  const showGenre = (entry) => tasteLibraryLink(goLibrary, "genre", entry);
  const showCategory = (entry) => tasteLibraryLink(goLibrary, "category", entry);
  const showDirector = (entry) => tasteLibraryLink(goLibrary, "director", entry);
  const showCast = (entry) => tasteLibraryLink(goLibrary, "cast", entry);
  const tasteBasis = (tasteProfile && tasteProfile.basis) || {};
  const tasteHasBasis = Number(tasteBasis.titles || 0) > 0;
  const tasteGroups = tasteProfile ? [
    tasteBarsNode(ctx, "Rating mix", tasteProfile.rating_bands, {
      getName: (entry) => entry.label,
    }),
    tasteBarsNode(ctx, "Top genres", tasteProfile.top_genres, {
      getName: (entry) => entry.name,
      onSelect: showGenre,
    }),
    tasteBarsNode(ctx, "Top directors", tasteProfile.top_directors, {
      getName: (entry) => entry.name,
      onSelect: showDirector,
    }),
    tasteChipsNode(ctx, "Top cast", tasteProfile.top_cast, {
      getName: (entry) => entry.name,
      onSelect: showCast,
      limit: 10,
    }),
    tasteChipsNode(ctx, "Favorite categories", tasteProfile.favorite_categories, {
      getName: (entry) => entry.label || entry.id,
      onSelect: showCategory,
      limit: 10,
    }),
  ].filter(Boolean) : [];
  const tasteBody = taste.error
    ? el("p", { class: "v6-panel__note", text: `Taste profile could not load: ${taste.error}` })
    : !tasteProfile
      ? el("p", { class: "v6-panel__empty", text: "Loading taste profile..." })
      : el("div", { class: "v6-taste__body" },
          String(tasteProfile.summary || "").trim()
            ? el("p", { class: "v6-taste__summary", text: String(tasteProfile.summary).trim() })
            : null,
          tasteHasBasis ? tasteFactsNode(ctx, tasteProfile) : null,
          tasteGroups.length ? el("div", { class: "v6-taste__groups" }, ...tasteGroups) : null
        );
  const tasteActions = taste.error
    ? [tasteActionButton(ctx, "Try again", "Loading...")]
    : tasteHasBasis
      ? [tasteActionButton(ctx, "Refresh", "Refreshing...")]
      : [];
  const tastePanel = panel(
    "Your taste",
    tasteActions,
    tasteBody,
    tasteHasBasis ? `${numberLabel(tasteBasis.titles)} titles` : ""
  );

  host.append(dashWrap(
    dashHead(
      "Library Intelligence",
      `Tags, top searches, and the deletion report for the last ${numberLabel(periodDays)} days.`,
      [
        el("button", { class: "v6-btn v6-btn--sm", type: "button", text: "Refresh", disabled: intel.loading, onclick: async (e) => {
          await runAsyncAction(e.currentTarget, () => loadIntelligenceView(ctx, true), { busyText: "Loading..." });
        } }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Clear history",
          disabled: !(data.searches || []).length,
           onclick: async (e) => {
            if (!await confirmDialog({
              title: "Clear search history",
              message: "Clear all search history?",
              confirmLabel: "Clear history",
            })) return;
             try {
               await runAsyncAction(e.currentTarget, async () => {
                 await api("/api/library-intelligence/searches", { method: "DELETE" });
                 await loadIntelligenceView(ctx, true);
                 toast("Search history cleared");
               }, { busyText: "Deleting..." });
             } catch (err) { toast(err.message); }
          },
        }),
      ]
    ),
    miniStats(
      miniStat(numberLabel(tags.length), "Genre tags", "from metadata"),
      miniStat(numberLabel(searches.length), "Keywords", "search history"),
      miniStat(numberLabel(related.length), "Related", "recommendations"),
      miniStat(numberLabel(deleteTotals.total), "Files deleted", `${numberLabel(periodDays)} days`)
    ),
    dashGrid(
      dashCol(
        deletionPanel,
        panel("Recent deletions", [], recentDeletions.length
          ? el("div", { class: "v6-rowlist" }, ...deletionRows)
          : el("p", { class: "v6-panel__empty", text: intel.deletionsError || "History fills in after you delete files." }), `${numberLabel(recentDeletions.length)} recent`),
        tastePanel
      ),
      dashCol(
        panel("Tombstone failures", [], tombstoneFailures.length
          ? el("div", { class: "v6-rowlist" }, ...failureRows)
          : el("p", { class: "v6-panel__empty", text: intel.deletionsError || "No tombstone failures." }), `${numberLabel(tombstoneFailures.length)} recent`),
        panel("Recent tombstone history", [], tombstoneRows.length
          ? el("div", { class: "v6-rowlist" }, ...tombstoneRows)
          : el("p", { class: "v6-panel__empty", text: "No tombstone history yet." }), `${numberLabel(tombstoneStats.total)} stored`),
        panel("Related in Library", [], relatedRows.length
          ? el("div", { class: "v6-rowlist" }, ...relatedRows)
          : el("p", { class: "v6-panel__empty", text: "No related recommendations yet." }), `${numberLabel(related.length)} items`)
      ),
      dashCol(
        panel("Top searches", [], searchRows.length
          ? el("div", { class: "v6-rowlist" }, ...searchRows)
          : el("p", { class: "v6-panel__empty", text: "History fills in as you search from Library, Discovery, or Roxxy." }), `${numberLabel(searches.length)} keywords`),
        panel("Genre tags", [], tagChips.childElementCount
          ? tagPanelBody
          : el("p", { class: "v6-panel__empty", text: "No genre tags in the library metadata yet." }), `${numberLabel(tags.length)} tags`)
      )
    )
  ));
}
