/* Library card, grid, and pagination renderers.
 *
 * The controller still owns catalog state, filtering, bulk action handlers,
 * and subtitle audit fetches, while this module owns the DOM contract for
 * Library media cards, grid composition, and pagination controls.
 */
import { renderLibraryFilters } from "./home-library-components.js";
import { subRow, videoCard } from "../core/video-card.js";
import { collapseSeriesRows } from "../core/series-groups.js";

export function durationText(value) {
  const minutes = Math.floor(Number(value));
  if (!Number.isFinite(minutes) || minutes <= 0) return "";
  return [minutes >= 60 && Math.floor(minutes / 60) + "h", minutes % 60 && minutes % 60 + "m"].filter(Boolean).join(" ");
}

export function renderLibraryCard(ctx, item, selectable, catalog = false) {
  const {
    state, el, posterUrl, initials, api, CAT_LABELS,
    AUDIT_BADGE_TEXT, AUDIT_STATUS_LABEL, pct, render,
    openMediaDetail, HOVER_REVEAL_CATEGORIES,
  } = ctx;

  const group = !selectable ? (item._seriesGroup || null) : null;
  const pUrl = posterUrl(item);
  const title = group ? group.title : (item.title || item.file_name);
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
  if (group && group.total > 0) {
    mediaNodes.push(el("div", { class: "v6-card__progress" }, el("span", { style: `width:${pct(group.watched, group.total)}%` })));
  } else if (pos > 0 && dur > 0) {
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
    else if (group && typeof ctx.openSeriesDetail === "function") ctx.openSeriesDetail(group);
    else openMediaDetail(item);
  };
  const revealCover = HOVER_REVEAL_CATEGORIES.has(String(item.content_category || "").toLowerCase());
  let caption = null;
  if (catalog) {
    const score = Number(item.rating);
    const quality = group
      ? (group.seasonCount > 1 ? `${group.seasonCount}S · ${group.total} EP` : `${group.total} EP`)
      : (item.quality || ctx.qualityLabel(item));
    const source = item.source_type === "cloud" ? "TorBox" : item.source_type === "local" ? "Local" : "";
    const watched = group ? (group.total > 0 && group.watched >= group.total) : ctx.truthyFlag(item.is_watched);
    const inProgress = !watched && pos > 5 && dur > pos;
    const category = CAT_LABELS[item.content_category] || "Media";
    badges.shift(); // Category sits beneath the title so the cover stays visible.
    if (quality) badges.unshift(el("span", {class:"v6-badge", text:quality, title:group ? "Series episodes" : (item.quality ? "Quality" : "Quality from release name")}));
    if (!selectable && Number.isFinite(score) && score > 0) {
      mediaNodes.push(el("span", {class:"film-score", title:"Metadata rating"}, el("b",{text:"★"}), score.toFixed(1)));
    }
    const status = group
      ? `${group.watched}/${group.total} watched`
      : (watched ? "Watched" : inProgress ? Math.ceil((dur-pos)/60) + " min left" : "");
    mediaNodes.push(el("div", {class:"film-strip"},
      source ? el("span", {class:"film-source", text:source}) : null,
      status ? el("span", {class:watched ? "film-watched" : "",text:status}) : null
    ));
    const facts = group
      ? [item.year, group.seasonCount > 1 ? `${group.seasonCount} seasons` : "", `${group.episodeCount || group.total} episodes`, category].filter(Boolean)
      : [item.year, durationText(item.runtime), category].filter(Boolean);
    caption = el("div", {class:"film-caption"},
      el("div", {class:"film-facts"}, ...facts.map(t=>el("span",{text:t})))
    );
  }
  return videoCard(item, {
    title,
    variant: "poster",
    fallbackText: title || "Media",
    fallback:catalog && !pUrl ? el("div",{class:"v6-card__fallback film-no-art","aria-hidden":"true"},
      el("strong",{text:item.code_id || item.jav_code || item.movie_code || initials(title || "Media")}),
      el("span",{text:"No cover"})) : null,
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
    cardClass: "v6-card" + (catalog ? " film-card" : "")
      + (revealCover ? " v6-card--hover-cover" : "")
      + (selectable && state.library.selection.has(idNum) ? " is-selected" : ""),
    role: selectable ? null : "button",
    ariaLabel: title || "Media",
    onOpen: activateCard,
    guardTarget: true,
    bodyNodes: [
      caption || subRow([item.year ? String(item.year) : "", item.source_type === "cloud" ? "TorBox" : "Local"]),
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
    ? el("div", { class: "v6-grid film-grid" }, ...pageItems.map((item) => renderLibraryCard(ctx, item, state.library.selectMode, true)))
    : emptyState("No matching items", "Change the keyword or filter combination.");
}

// Suggestions use only standard, non-sensitive titles in the current results.
function catalogPick(ctx,list) {
  const {state,el,posterUrl,openMediaDetail,truthyFlag} = ctx;
  const lib=state.library;
  const titles=list.filter(x=>["general_movie","tv_show","anime","donghua"].includes(x.content_category)
    && !truthyFlag(x.is_adult) && !truthyFlag(x.is_watched) && !ctx.HOVER_REVEAL_CATEGORIES.has(x.content_category));
  if(!titles.length || lib.selectMode || state.page!==1) return null;
  const minutes=x=>Number(x.watch_position_sec)>5 && Number(x.watch_duration_sec)>Number(x.watch_position_sec)+10
    ? Math.ceil((x.watch_duration_sec-x.watch_position_sec)/60) : Number(x.runtime);
  const panel=el("section",{class:"cinema-pick","aria-label":"Viewing suggestion"});
  const stage=el("div",{class:"pick-stage","aria-live":"polite"});
  const limit=el("select",{class:"v6-input","aria-label":"Time available for a suggestion"});
  for(const n of [0,30,60,90,120,180]) limit.append(el("option",{value:String(n),text:n ? "Up to "+n+" min" : "Any length"}));
  limit.value=String(lib.pickLimit || 0);
  const next=el("button",{class:"v6-btn",type:"button",text:"Next pick",onclick:()=>paint(true)});
  function paint(advance){
    const options=titles.filter(x=>!lib.pickLimit || (minutes(x)>0 && minutes(x)<=lib.pickLimit));
    let index=options.findIndex(x=>x.id===lib.pickId);
    if(index<0) index=0;
    else if(advance) index=(index+1)%options.length;
    const item=options[index];
    next.disabled=options.length<2;
    if(!item){
      stage.replaceChildren(el("div",{class:"pick-copy"},
        el("strong",{text:"No known running time fits this limit."}),
        el("p",{text:"Choose a longer time or Any length. Your catalog below is unchanged."})));
      return;
    }
    lib.pickId=item.id;
    const url=posterUrl(item);
    const remaining=Number(item.watch_position_sec)>5 && Number(item.watch_duration_sec)>Number(item.watch_position_sec)+10;
    const info=[ctx.CAT_LABELS[item.content_category],item.year,remaining ? minutes(item)+" min left" : durationText(item.runtime),
      Number(item.rating)>0 ? "★ "+Number(item.rating).toFixed(1) : "",item.source_type==="cloud" ? "TorBox" : item.source_type==="local" ? "Local" : ""];
    const title=item.title || item.file_name || "Untitled";
    stage.replaceChildren(el("div",{class:"pick-copy"},
      el("div",{class:"film-kicker",text:(remaining ? "Continue watching" : "From your results")+"  /  "+(index+1)+" of "+options.length}),
      el("h3",{title,text:title}),el("p",{text:info.filter(Boolean).join("  ·  ")}),
      el("button",{type:"button",class:"v6-btn v6-btn--primary",text:"View details",onclick:()=>openMediaDetail(item)})));
    if(url){
      const img=el("img",{src:url,alt:""});
      img.addEventListener("error",()=>img.remove(),{once:true});
      stage.append(img);
    }
  }
  limit.addEventListener("change",()=>{lib.pickLimit=Number(limit.value);paint(false);});
  panel.append(stage,el("div",{class:"pick-side"},el("strong",{text:"How much time do you have?"}),
    el("p",{text:"Find an unwatched title by runtime or time left. This only changes the suggestion."}),
    el("div",{},limit,next)));
  paint(false);
  return panel;
}

export function renderLibraryContent(host, ctx) {
  const {
    state, el, appendAll, render, skeletonGrid, emptyState,
    bulkBar, subtitleAuditPanel, startSubtitleAudit,
    filteredItems, hasActiveLibraryFilters, catalogTotals, numberLabel, pct,
    statTile, CAT_LABELS, PAGE_SIZE, runAsyncAction, refreshBootstrap, loadMoreCatalog,
    ensureFullCatalog, runTask, openClassificationTools,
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
      "Configure local folders or a TorBox API key in Settings, then sync or scan to build your catalog.",
      [
        el("button", {
          class: "v6-btn v6-btn--primary", type: "button", text: "Open settings",
          onclick: () => (typeof ctx.openSettingsSection === "function" ? ctx.openSettingsSection("connections") : ctx.showView("settings")),
        }),
        el("button", { class: "v6-btn", type: "button", text: "Sync Cloud", onclick: () => runTask("sync") }),
        el("button", { class: "v6-btn", type: "button", text: "Scan local", onclick: () => runTask("scan") }),
        el("button", { class: "v6-btn", type: "button", text: "Classification & learned rules", onclick: () => openClassificationTools() }),
      ]
    ));
    return;
  }

  const chips = el("div", { class: "v6-chips" });
  const activeGenre = String(state.library.filters.genre || "").trim();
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
    if (!state.catalogHasMore && !knownIds.has(id)) state.library.selection.delete(id);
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
  const needsReclassify = Number((state.stats || {}).needs_reclassify_count) || 0;
  const overview = el("div", { class: "v6-stat-grid film-stats", id:"film-stats", hidden:!state.library.statsOpen },
    statTile(numberLabel(total), "Total catalog", `${numberLabel(movieCount)} movies · ${numberLabel(seriesCount)} series`),
    statTile(numberLabel(withMeta), "Complete metadata", `${numberLabel(Math.max(0, total - withMeta))} missing`),
    statTile(numberLabel(withSub), "Subtitles ready", `${Math.round(pct(withSub, Math.max(1, total)))}% of catalog`),
    statTile(numberLabel(adultCount), "JAV & Adult", `${numberLabel(indoCount)} Indonesia`),
    statTile(numberLabel(watchedCount), "Watched", `${numberLabel(Math.max(0, total - watchedCount))} unwatched`),
    statTile(numberLabel(uncategorizedCount), "Uncategorized", "Needs reclassification")
  );

  const rawList = filteredItems();
  const list = state.library.selectMode ? rawList : collapseSeriesRows(rawList, state.items, ctx.posterUrl);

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

  state.page = Math.min(state.page, Math.max(1, Math.ceil(list.length / PAGE_SIZE)));
  const start = (state.page - 1) * PAGE_SIZE;
  const pageItems = list.slice(start, start + PAGE_SIZE);
  state.library.pageIds = pageItems.map((item) => Number(item.id));

  // Header count: when filters narrow the loaded rows, show that count (it is
  // an exact client-side filter). With no extra filters active and only part
  // of the catalog loaded, show the server total so the header never reads
  // smaller than the library actually is.
  function libSummary(){
    return list.length ? "Showing "+(start+1)+"–"+(start+pageItems.length)+" of "+numberLabel(filteredHeaderCount) : "No results";
  }
  const filteredHeaderCount = state.catalogHasMore && !hasActiveLibraryFilters()
    ? state.catalogTotal
    : list.length;

  appendAll(host,
    el("div", { class: "v6-section-head v6-page-header film-header" },
      el("h1", {class:"v6-section-title"}, "Catalog", el("span",{text:numberLabel(filteredHeaderCount)})),
      el("button",{class:"v6-btn v6-btn--sm",type:"button",text:"Overview","aria-controls":"film-stats",
        "aria-expanded":String(!!state.library.statsOpen), onclick:e=>{
          state.library.statsOpen=!state.library.statsOpen;
          overview.hidden=!state.library.statsOpen;
          e.currentTarget.setAttribute("aria-expanded",String(state.library.statsOpen));
        }}),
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
        class: "v6-btn v6-btn--sm", type: "button", text: "Classification & learned rules",
        onclick: () => openClassificationTools(),
      }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Needs attention",
        onclick: () => {
          state.cat = "all";
          state.library.filters.review = "attention";
          state.library.selection.clear();
          state.page = 1;
          render();
        },
      }),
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
    overview,
    needsReclassify > 0
      ? el("div", { class: "v6-inline tmh-reclassify-banner", role: "status" },
        el("span", {
          text: `${numberLabel(needsReclassify)} item${needsReclassify === 1 ? "" : "s"} need reclassification with the active classifier.`,
        }),
        el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reclassify pending",
          onclick: () => runTask("classify"),
        })
      )
      : null,
    el("h2", { class: "v6-sr-only", text: "Catalog items" }),
    catalogPick(ctx,list),
    renderLibraryFilters(ctx),
    chips.childElementCount ? chips : null,
    el("div",{class:"film-results"},
      el("strong",{text:libSummary()}),
      el("span",{text:state.library.selectMode ? "Select videos below, then choose an action above the grid." :
        "Open a title for playback, subtitles and playlists."})),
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
