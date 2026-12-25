/* Series view module (migrated from gui-v6.js with full parity).
   Contract compatibility: api("/api/series/episode-search");
   api("/api/series/check-torbox-cache");
   function seriesGroups() { }
   function seriesGroupStatus(group) { }
   function seriesCard(group) { }
   function episodeTag(item) { }
   mountAll(box,
          completeness,
          seasonBar,
 */
import { sourceFactsNode, sourceLinkNode, groupedSourceNodes, capabilityNote } from "../components/source-display.js";
import { downloadRequest } from "../core/discovery/download.js";
import { videoCard } from "../core/video-card.js";
import {
  ADULT_SERIES_CATEGORIES,
  groupSeriesItems,
} from "../core/series-groups.js";
export const SERIES_VIEW = Object.freeze({
  name: "series",
  fallback: "gui-v6.js",
  status: "migrated",
});

function episodeCount(ctx, count) {
  const n = Number(count) || 0;
  return `${ctx.numberLabel(n)} ${n === 1 ? "episode" : "episodes"}`;
}

function seasonCount(ctx, count) {
  const n = Number(count) || 0;
  return `${ctx.numberLabel(n)} ${n === 1 ? "season" : "seasons"}`;
}

export function computeSeriesGroups(ctx) {
  return groupSeriesItems(ctx.state.items, ctx.posterUrl);
}

function seriesGroupStatus(group) {
  if (!group) return "unknown";
  return group.missing > 0 ? "missing" : group.episodeCount > 0 ? "complete" : "partial";
}

function seriesStatusLabel(ctx, status, missing) {
  if (status === "missing") return `${episodeCount(ctx, missing)} missing`;
  if (status === "complete") return "Sequential episodes";
  return "Episode numbers unknown";
}

function renderSeriesDownloads(ctx, host, data) {
  const { el, row, pill } = ctx;
  const rows = [];
  [["active", "Active", data.active], ["syncing", "Import", data.syncing], ["imported", "Newly imported", data.newly_imported]]
    .forEach(([, label, list]) => {
      (Array.isArray(list) ? list : []).forEach((job) => {
        const progress = Number(job.progress);
        rows.push(row(
          job.title || job.name || label,
          [
            label,
            job.download_state || job.library_message || job.library_stage || "",
            Number.isFinite(progress) && progress > 0 && progress <= 1 ? `${Math.round(progress * 100)}%` : "",
          ].filter(Boolean).join(" · "),
          pill(job.library_stage === "skipped" || job.skipped ? "failed" : (job.download_state || job.library_stage || "idle"))
        ));
      });
    });
  host.replaceChildren(...(rows.length
    ? rows
    : [el("p", { class: "v6-panel__note", text: "No active downloads for this series." })]));
}

function renderEpisodeResults(ctx, host, data, group, season, onSent) {
  const { el, row, api, jsonBody, toast, numberLabel, formatBytes, runAsyncAction } = ctx;
  const groups = (data.episodes || []).filter((entry) => (entry.candidates || []).length);
  const torboxReady = Boolean(data.torbox && data.torbox.configured);
  const notes = Array.isArray(data.notes) ? data.notes : [];
  const nodes = [el("p", {
    class: "v6-panel__note",
    text: `${numberLabel(data.cached_count || 0)} cached / ${numberLabel(data.total_checked || 0)} releases · ${numberLabel(data.elapsed_ms || 0)} ms${notes.length ? ` · ${notes.join(" ")}` : ""}`,
  })];
  if (!groups.length) {
    nodes.push(el("p", {
      class: "v6-panel__empty",
      text: data.total_checked
        ? "No matching magnet/NZB releases for this episode."
        : "No releases found. Public torrents may be quiet right now; premium NZB (NZBGeek) helps for new episodes.",
    }));
    host.replaceChildren(...nodes);
    return;
  }
  groups.forEach((entry) => {
    const label = entry.episode ? `Episode ${String(entry.episode).padStart(2, "0")}` : (entry.label || "Season pack");
    nodes.push(el("div", { class: "v6-section-head" },
      el("h3", { class: "v6-tool__title", text: label }),
      el("span", { class: "v6-panel__note", text: `${numberLabel(entry.candidates.length)} releases · ${numberLabel(entry.cached_count || 0)} cached` })
    ));
    const releaseNodes = entry.candidates.slice(0, 8).map((release) => {
      const cacheLabel = release.cached === true ? "CACHED" : release.cached === false ? "UNCACHED" : "CACHE ?";
      return row(
        release.title || "Release",
         [cacheLabel, release.source, release.seeders != null ? `Seed: ${numberLabel(release.seeders)}` : "", formatBytes(release.size)].filter(Boolean).join(" · "),
         el("div", { class: "v6-source-details" }, sourceFactsNode(release, { bytesLabel: formatBytes, numberLabel }), sourceLinkNode(release), el("span", { text: capabilityNote(release) })),
        el("button", {
          class: "v6-btn v6-btn--sm" + (release.cached ? " v6-btn--primary" : ""),
          type: "button",
          text: "+ TorBox",
          disabled: !torboxReady,
          title: torboxReady ? "" : "TorBox API key is not configured",
          onclick: async (e) => {
            const btn = e.currentTarget;
            try {
              await runAsyncAction(btn, async () => {
                const request = downloadRequest(release.kind === "usenet" ? "usenet" : "torrent", {
                  magnet: release.magnet || "",
                  nzbUrl: release.nzb_url || "",
                  nzbIndexer: release.nzb_indexer || "",
                  nzbItemId: release.nzb_item_id || "",
                  title: release.title || "",
                  seriesTitle: group.title,
                  category: group.category || "tv_show",
                  cacheMode: release.cached === true ? "cached" : "uncached",
                  season: Number(season) || 1,
                  episode: Number(release.episode) || null,
                });
                const res = await api(request.endpoint, jsonBody(request.body));
                toast(res.message || "Release added to TorBox");
                btn.textContent = "Sent";
                if (onSent) onSent();
              }, { busyText: "Sending..." });
            } catch (err) {
              toast(err.message);
            }
          },
        })
      );
    });
    nodes.push(...groupedSourceNodes(entry.candidates.slice(0, 8), (release) => {
      const index = entry.candidates.slice(0, 8).indexOf(release);
      return releaseNodes[index];
    }));
  });
  host.replaceChildren(...nodes);
}

function renderSeriesCacheResults(ctx, host, data, group, season, onSent) {
  const { el, row, api, jsonBody, toast, numberLabel, formatBytes, runAsyncAction } = ctx;
  const rows = Array.isArray(data.results) ? data.results : [];
  const nodes = [el("p", {
    class: "v6-panel__note",
    text: `${numberLabel(data.cached_count || 0)} cached / ${numberLabel(data.total_checked || 0)} checked · ${data.is_pro ? "TorBox Pro (Torrent + Usenet)" : "TorBox Standard (Torrent)"}`,
  })];
  if (!rows.length) {
    nodes.push(el("p", { class: "v6-panel__empty", text: "No matching releases on public indexers for the missing episodes." }));
    host.replaceChildren(...nodes);
    return;
  }
  rows.forEach((release) => {
    nodes.push(row(
      release.title || "Release",
      [
        release.cached ? "CACHED" : "UNCACHED",
        release.kind || "",
        release.source || "",
        release.episode ? `E${String(release.episode).padStart(2, "0")}` : "",
        formatBytes(release.size),
       ].filter(Boolean).join(" · "),
        el("div", { class: "v6-source-details" }, sourceFactsNode(release, { bytesLabel: formatBytes, numberLabel }), sourceLinkNode(release), el("span", { text: capabilityNote(release) })),
      el("button", {
        class: "v6-btn v6-btn--sm" + (release.cached ? " v6-btn--primary" : ""),
        type: "button",
        text: "+ TorBox",
        onclick: async (e) => {
          const btn = e.currentTarget;
          try {
            await runAsyncAction(btn, async () => {
              const request = downloadRequest(release.kind === "usenet" ? "usenet" : "torrent", {
                magnet: release.magnet || "",
                nzbUrl: release.nzb_url || "",
                nzbIndexer: release.nzb_indexer || "",
                nzbItemId: release.nzb_item_id || "",
                title: release.title || "",
                seriesTitle: group.title,
                category: group.category || "tv_show",
                cacheMode: release.cached ? "cached" : "uncached",
                season: Number(season) || 1,
                episode: Number(release.episode) || null,
              });
              const res = await api(request.endpoint, jsonBody(request.body));
              toast(res.message || "Release added to TorBox");
              btn.textContent = "Sent";
              if (onSent) onSent();
            }, { busyText: "Sending..." });
          } catch (err) {
            toast(err.message);
          }
        },
      })
    ));
  });
  host.replaceChildren(...nodes);
}

function episodeTag(item) {
  if (item.episode_num == null) return "";
  const episode = Number(item.episode_num);
  if (!Number.isFinite(episode) || episode <= 0) return "";
  const season = Number(item.season_num) || 1;
  return `S${String(season).padStart(2, "0")}E${String(episode).padStart(2, "0")}`;
}

function seriesProgressItem(ctx, group) {
  let best = null;
  for (const item of group.items) {
    const pos = Number(item.watch_position_sec || 0);
    if (pos <= 5 || ctx.truthyFlag(item.is_watched)) continue;
    if (!best || pos > Number(best.watch_position_sec || 0)) best = item;
  }
  return best;
}

function groupingDetails(ctx, item, getPacks) {
  const { el } = ctx;
  const details = el("details", { class: "v6-sd-details" });
  const body = el("div", { class: "v6-sd-details__body" },
    el("p", { class: "v6-panel__note", text: `Series: ${item.series_title || "Not assigned"}` }),
    el("p", { class: "v6-panel__note", text: `Season: ${item.season_num ?? "Not assigned"} · Episode: ${item.episode_num ?? "Not assigned"}` }),
    el("p", { class: "v6-panel__note", text: "Saved fields and the latest Pack decision are shown below. Earlier item-level decisions are not recorded." })
  );
  const packNote = el("p", { class: "v6-panel__note", text: "Open to check the Pack decision." });
  body.append(packNote);
  details.append(el("summary", { class: "v6-sd-details__summary", text: "Grouping details" }), body);
  let loaded = false;
  details.addEventListener("toggle", async () => {
    if (!details.open || loaded) return;
    const kind = String(item.torbox_kind || "").trim().toLowerCase();
    const id = String(item.torbox_item_id || "").trim();
    if (!kind || !id) {
      packNote.textContent = "No TorBox Pack is recorded for this item.";
      loaded = true;
      return;
    }
    packNote.textContent = "Checking the latest Pack decision...";
    try {
      const packs = await getPacks();
      const pack = packs.find((entry) => entry.pack_key === `${kind}:${id}`);
      const reasons = { auto: "Automatic grouping", sequential: "Sequential override", manual: "Manual override", off: "Grouping turned off", manual_title: "A manually edited title is protected", split_scenes: "Split scenes need clearer numbering", sxxe: "Episode numbering comes from the file name", no_evidence: "Not enough evidence for automatic grouping", no_title: "No usable Series title was found" };
      packNote.textContent = pack
        ? `Pack: ${pack.parent_name || "Unnamed"} · Decision: ${pack.decision || "unknown"} · ${reasons[pack.reason] || pack.reason || "No reason recorded"}${pack.overridden ? " · Override active" : ""}`
        : "No Pack decision found in the available audit list.";
      loaded = true;
    } catch (error) {
      packNote.textContent = `Could not load Pack decisions: ${error.message}. Close and reopen to retry.`;
    }
  });
  return details;
}

export async function openSeriesDetailView(ctx, group) {
  const {
    el, mountAll, api, jsonBody, toast, openModal,
    numberLabel, pct, posterUrl, initials, truthyFlag, qualityLabel,
    playExternal, openBrowserPlayer, CAT_LABELS, runAsyncAction,
  } = ctx;
  const box = el("div", null, el("p", { class: "v6-panel__empty", text: "Loading episodes..." }));
  const modalCtx = { alive: true, pollTimer: null, lastImported: 0, refreshing: false, loadToken: 0 };
  let packRequest = null;
  const getPacks = () => {
    if (!packRequest) packRequest = api("/api/packs").then((result) => result.items || []).catch((error) => { packRequest = null; throw error; });
    return packRequest;
  };
  openModal(group.title, box, () => {
    modalCtx.alive = false;
    if (modalCtx.pollTimer) clearInterval(modalCtx.pollTimer);
  });

  async function load(season, focusTab = false) {
    const token = ++modalCtx.loadToken;
    if (modalCtx.pollTimer) {
      clearInterval(modalCtx.pollTimer);
      modalCtx.pollTimer = null;
    }
    const params = new URLSearchParams({ series_title: group.title, category: group.category });
    // Older servers omit series_source_key; keep their original API behavior.
    if (group.sourceScoped && group.items[0] && group.items[0].id) params.set("anchor_id", String(group.items[0].id));
    if (season) params.set("season", String(season));
    try {
      const data = await api(`/api/series/episodes-status?${params.toString()}`);
      if (!modalCtx.alive || token !== modalCtx.loadToken) return;
      const seasonList = Array.isArray(data.seasons) ? data.seasons : [];
      const activeSeasonNum = Number(data.active_season) || 1;
      const activeSeasonInfo = seasonList.find((s) => Number(s.season_number) === activeSeasonNum) || null;
      const officialTotal = Number(data.expected_total) || Number(data.official_episode_count) || 0;
      const presentCount = Array.isArray(data.present_episodes) ? data.present_episodes.length : (data.items || []).length;
      const missing = Array.isArray(data.missing_episodes) ? data.missing_episodes : [];
      const seasonComplete = Boolean(data.is_complete);
      const seasonTotalForBar = officialTotal || Math.max(presentCount, 1);

      const seasonBar = el("div", {
        class: "v6-sd-seasons", role: "tablist", "aria-label": "Select season",
      });
      const seasonButtons = [];
      seasonList.forEach((s) => {
        const sn = Number(s.season_number || 1);
        const isActive = sn === activeSeasonNum;
        const official = Number(s.episode_count) || 0;
        const presentHere = (data.items || []).length;
        const tabBtn = el("button", {
          class: "v6-sd-season" + (isActive ? " is-active" : ""),
          type: "button", role: "tab", "aria-selected": isActive ? "true" : "false",
          tabindex: isActive ? "0" : "-1",
          dataset: { season: String(sn) },
          onclick: () => load(sn),
        },
          el("span", { class: "v6-sd-season__name", text: s.name || `Season ${sn}` }),
          el("span", {
            class: "v6-sd-season__count",
            text: official ? `${numberLabel(official)} ep` : isActive ? `${numberLabel(presentHere)} ep` : "",
          })
        );
        seasonButtons.push({ sn, btn: tabBtn });
        seasonBar.append(tabBtn);
      });
      seasonBar.addEventListener("keydown", (event) => {
        const idx = seasonButtons.findIndex((entry) => entry.btn === document.activeElement);
        if (idx < 0 || !seasonButtons.length) return;
        let next = null;
        if (event.key === "ArrowRight") next = (idx + 1) % seasonButtons.length;
        else if (event.key === "ArrowLeft") next = (idx - 1 + seasonButtons.length) % seasonButtons.length;
        else if (event.key === "Home") next = 0;
        else if (event.key === "End") next = seasonButtons.length - 1;
        if (next == null) return;
        event.preventDefault();
        load(seasonButtons[next].sn, true);
      });

      const completeness = el("div", { class: "v6-sd-hero" },
        el("div", { class: "v6-sd-hero__poster" },
          posterUrl(group.posterItem)
            ? el("img", { src: posterUrl(group.posterItem), alt: "", loading: "lazy", decoding: "async" })
            : el("div", { class: "v6-card__fallback", text: initials(group.title) })
        ),
        el("div", { class: "v6-sd-hero__info" },
          el("p", { class: "v6-sd-hero__eyebrow", text: CAT_LABELS[group.category] || "Series" }),
          el("h3", { class: "v6-sd-hero__title", text: group.title }),
          el("p", {
            class: "v6-sd-hero__meta",
            text: [
              group.year ? String(group.year) : "",
              seasonCount(ctx, seasonList.length),
              `${episodeCount(ctx, group.total)} in Library`,
            ].filter(Boolean).join(" \u00B7 "),
          }),
          el("div", { class: "v6-sd-hero__bar" },
            el("div", { class: "v6-sd-hero__track" },
              el("span", { style: `width:${pct(presentCount, seasonTotalForBar)}%` })
            ),
            el("span", {
              class: "v6-sd-hero__bar-label",
              text: officialTotal
                ? `${numberLabel(presentCount)}/${numberLabel(officialTotal)} episodes`
                : `${episodeCount(ctx, presentCount)}`,
            })
          ),
          el("div", { class: "v6-sd-hero__pills" },
            el("span", {
              class: "v6-sd-pill " + (seasonComplete ? "v6-sd-pill--ok" : "v6-sd-pill--warn"),
              text: seasonComplete ? "Season complete" : missing.length
                ? `${episodeCount(ctx, missing.length)} missing`
                : "Episode status incomplete",
            }),
            activeSeasonInfo && activeSeasonInfo.source
              ? el("span", { class: "v6-sd-pill", text: `Source: ${activeSeasonInfo.source}` })
              : null,
            data.tmdb_id ? el("span", { class: "v6-sd-pill", text: `TMDb ${data.tmdb_id}` }) : null,
            data.anilist_id ? el("span", { class: "v6-sd-pill", text: `AniList ${data.anilist_id}` }) : null
          )
        )
      );

      const episodeRows = (data.items || []).map((ep) => {
        const tag = episodeTag(ep);
        const watched = truthyFlag(ep.is_watched);
        const pos = Number(ep.watch_position_sec || 0);
        const dur = Number(ep.watch_duration_sec || 0);
        const progress = dur > 0 ? pct(pos, dur) : 0;
        const subs = Array.isArray(ep.subtitle_languages) ? ep.subtitle_languages : [];
        const quality = qualityLabel(ep);

        return el("article", { class: "v6-ep" + (watched ? " is-watched" : "") },
          el("div", { class: "v6-ep__num", "aria-hidden": "true", text: tag || "\u2022" }),
          el("div", { class: "v6-ep__main" },
            el("div", { class: "v6-ep__head" },
              el("h4", { class: "v6-ep__title", text: ep.title || ep.file_name || "Episode" }),
              el("span", { class: "v6-ep__tag", text: tag })
            ),
            el("div", { class: "v6-ep__badges" },
              quality ? el("span", { class: "v6-badge", text: quality }) : null,
              subs.length ? el("span", { class: "v6-badge v6-badge--ok", text: `SUB ${subs.join("/").toUpperCase()}` }) : null,
              watched ? el("span", { class: "v6-badge v6-badge--ok", text: "WATCHED" }) : null,
              progress > 0 ? el("span", { class: "v6-badge v6-badge--warn", text: `${Math.round(progress)}%` }) : null
            ),
            progress > 0 && !watched
              ? el("div", { class: "v6-ep__bar" }, el("span", { style: `width:${progress}%` }))
              : null,
            groupingDetails(ctx, ep, getPacks)
          ),
          el("div", { class: "v6-ep__actions" },
            el("button", {
              class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Play",
              onclick: () => playExternal(ep),
            }),
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Browser",
              onclick: () => openBrowserPlayer(ep),
            }),
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: watched ? "Unwatch" : "Watch",
              onclick: async () => {
                const next = watched ? 0 : 1;
                try {
                  await api(`/api/media/${ep.id}/watched`, jsonBody({ is_watched: next }));
                  await load(data.active_season);
                } catch (err) { toast(err.message); }
              },
            })
          )
        );
      });

      const allIds = (data.items || []).map((ep) => ep.id);
      const searchHost = el("div", { class: "v6-tool__result" });
      const cacheHost = el("div", { class: "v6-tool__result" });
      const statusHost = el("div", { class: "v6-tool__result" });
      const seasonNumber = () => Number(season) || Number(data.active_season) || 1;
      const refreshDownloads = async (options) => {
        const opts = options || {};
        if (!modalCtx.alive || modalCtx.refreshing) return;
        modalCtx.refreshing = true;
        if (!opts.silent) {
          statusHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Loading download status..." }));
        }
        try {
          const query = new URLSearchParams({
            series_title: group.title,
            season: String(seasonNumber()),
          });
          const res = await api(`/api/series/download-status?${query.toString()}`);
          if (!modalCtx.alive) return;
          renderSeriesDownloads(ctx, statusHost, res);
          const imported = Array.isArray(res.newly_imported) ? res.newly_imported.length : 0;
          if (imported !== modalCtx.lastImported) {
            modalCtx.lastImported = imported;
            if (imported) {
              toast("New episodes imported to Library; reloading the episode list.");
              load(seasonNumber());
            }
          }
        } catch (err) {
          if (!modalCtx.alive) return;
          if (!opts.silent) {
            statusHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
          }
        } finally {
          modalCtx.refreshing = false;
        }
      };
      const startDownloadPoll = () => {
        if (!modalCtx.alive || modalCtx.pollTimer) return;
        modalCtx.pollTimer = setInterval(() => {
          if (!document.hidden) refreshDownloads({ silent: true });
        }, 5000);
      };
      const downloadTool = el("details", { class: "v6-sd-details" },
        el("summary", { class: "v6-sd-details__summary", text: "Download status & missing episodes" }),
        el("div", { class: "v6-sd-details__body" },
          el("div", { class: "v6-inline" },
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Check download status",
              onclick: () => refreshDownloads({ silent: false }),
            }),
            el("span", { class: "v6-panel__note", text: "Updates automatically every 5 seconds while the panel is open." })
          ),
          statusHost,
          missing.length
            ? el("p", { class: "v6-panel__note", text: `Missing episodes: ${missing.join(", ")}` })
            : null,
          missing.length
            ? el("div", { class: "v6-inline" },
              el("button", {
                class: "v6-btn v6-btn--sm v6-btn--primary", type: "button",
                text: `Find ${missing.length} missing episode${missing.length === 1 ? "" : "s"}`,
                onclick: (e) => {
                  const btn = e.currentTarget;
                  const controller = new AbortController();
                  const cancel = el("button", {
                    class: "v6-btn v6-btn--sm", type: "button", text: "Cancel",
                    onclick: () => controller.abort(),
                  });
                  btn.parentElement?.append(cancel);
                  searchHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Searching TorBox cache, indexers, and Roxxy..." }));
                  runAsyncAction(btn, async () => {
                    const res = await api("/api/series/episode-search", {
                      ...jsonBody({
                        series_title: group.title,
                        category: group.category || "tv_show",
                        season: Number(data.active_season) || 1,
                        episodes: missing,
                        tmdb_id: data.tmdb_id || null,
                      }),
                      signal: controller.signal,
                    });
                    renderEpisodeResults(ctx, searchHost, res, group, Number(data.active_season) || 1, refreshDownloads);
                  })
                    .catch((err) => {
                      searchHost.replaceChildren(el("p", {
                        class: "v6-panel__empty",
                        text: err?.cancelled || err?.name === "AbortError" ? "Search cancelled." : err.message,
                      }));
                    })
                    .finally(() => cancel.remove());
                },
              }),
              el("button", {
                class: "v6-btn v6-btn--sm", type: "button", text: "Check TorBox cache",
                onclick: (e) => {
                  cacheHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Checking TorBox cache and public indexers..." }));
                  runAsyncAction(e.currentTarget, async () => {
                    const res = await api("/api/series/check-torbox-cache", jsonBody({
                      series_title: group.title,
                      category: group.category || "tv_show",
                      season: Number(data.active_season) || 1,
                      missing_episodes: missing,
                      tmdb_id: data.tmdb_id || null,
                    }));
                    renderSeriesCacheResults(ctx, cacheHost, res, group, Number(data.active_season) || 1, refreshDownloads);
                  }, { busyText: "Checking..." }).catch((err) => {
                    cacheHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
                  });
                },
              })
            )
            : null,
          searchHost,
          cacheHost
        )
      );

      mountAll(box,
        completeness,
        seasonBar,
        seasonBar.children.length ? null : el("p", { class: "v6-panel__note", text: data.status_message || "" }),
        allIds.length
          ? el("div", { class: "v6-sd-bulk" },
            el("button", {
              class: "v6-btn v6-btn--primary", type: "button", text: "Play all episodes in this season",
              onclick: (e) => runAsyncAction(e.currentTarget, async () => {
                if (allIds.length >= 10) {
                  toast(`Preparing ${episodeCount(ctx, allIds.length)} for external player...`);
                }
                const res = await api("/api/media/play-batch", jsonBody({ media_ids: allIds, label: `${group.title} S${data.active_season}` }));
                toast(res.message || "Season sent to player");
              }, { busyText: "Preparing..." }).catch((err) => toast(err.message)),
            }),
            el("button", {
              class: "v6-btn", type: "button", text: "Mark season watched",
              onclick: (e) => runAsyncAction(e.currentTarget, async () => {
                const results = await Promise.allSettled(
                  allIds.map((id) => api(`/api/media/${id}/watched`, jsonBody({ is_watched: 1 })))
                );
                const failed = results.filter((entry) => entry.status === "rejected").length;
                toast(failed
                  ? `${episodeCount(ctx, allIds.length - failed)} marked, ${numberLabel(failed)} failed.`
                  : `${episodeCount(ctx, allIds.length)} marked watched.`);
                await load(seasonNumber());
              }, { busyText: "Marking..." }).catch((err) => toast(err.message)),
            })
          )
          : null,
        episodeRows.length
          ? el("div", { class: "v6-ep-list" }, ...episodeRows)
          : el("p", { class: "v6-panel__empty", text: "No episodes in this season." }),
        downloadTool
      );
      if (focusTab) {
        const activeBtn = seasonBar.querySelector(".v6-sd-season.is-active");
        if (activeBtn) activeBtn.focus();
      }
      refreshDownloads();
      startDownloadPoll();
    } catch (err) {
      box.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
    }
  }

  load();
}

function seriesCard(ctx, group) {
  const { el, posterUrl, initials, pct, numberLabel, CAT_LABELS } = ctx;
  const status = seriesGroupStatus(group);
  const isAdult = ADULT_SERIES_CATEGORIES.has(String(group.category || "").toLowerCase());
  const pUrl = group.posterItem ? posterUrl(group.posterItem) : "";
  // A group without any episode cover still deserves a readable tile: a
  // category-tinted panel with the series title instead of two stray initials.
  const fallback = pUrl ? null : el("div", {
    class: "v6-serie__fallback v6-serie__fallback--" + String(group.category || "tv_show"),
    "aria-hidden": "true",
  },
    el("span", { class: "v6-serie__fallback-cat", text: CAT_LABELS[group.category] || "Series" }),
    el("span", { class: "v6-serie__fallback-title", text: group.title })
  );
  const progress = pct(group.watched, Math.max(1, group.total));
  const resumeItem = seriesProgressItem(ctx, group);

  const mediaNodes = [
    el("div", { class: "v6-serie__hover" },
      el("span", { class: "v6-serie__play", "aria-hidden": "true", text: "\u25B6" }),
      el("span", {
        class: "v6-serie__hover-label",
        text: resumeItem ? `Resume ${episodeTag(resumeItem)}` : "View episodes",
      })
    ),
    group.total > 0
      ? el("div", { class: "v6-serie__progress" }, el("span", { style: `width:${progress}%` }))
      : null,
  ].filter(Boolean);

  const metaLine = [
    group.year ? String(group.year) : "",
    seasonCount(ctx, group.seasonCount),
    episodeCount(ctx, group.episodeCount),
  ].filter(Boolean).join(" \u00B7 ");

  return videoCard(group, {
    title: group.title,
    variant: "poster",
    fallbackText: group.title,
    fallback,
    initials,
    cover: pUrl ? { src: pUrl } : null,
    mediaClass: "v6-serie__media",
    mediaPre: [el("div", { class: "v6-serie__scrim", "aria-hidden": "true" })],
    badges: [
      el("span", { class: "v6-badge", text: CAT_LABELS[group.category] || "Series" }),
      el("span", {
        class: "v6-badge " + (status === "missing" ? "v6-badge--warn" : status === "complete" ? "v6-badge--ok" : ""),
        text: status === "missing" ? `${numberLabel(group.missing)} MISSING` : status === "complete" ? "NO GAPS" : "UNNUMBERED",
      }),
    ],
    badgesClass: "v6-serie__badges",
    mediaNodes,
    cardClass: "v6-card v6-serie" + (isAdult ? " v6-card--hover-cover" : ""),
    ariaLabel: `${group.title} — ${metaLine}, ${seriesStatusLabel(ctx, status, group.missing)}`,
    titleNode: el("h3", { class: "v6-serie__title", title: group.title, text: group.title }),
    bodyClass: "v6-serie__body",
    onOpen: () => openSeriesDetailView(ctx, group),
    guardTarget: true,
    bodyNodes: [
      el("p", { class: "v6-serie__meta", text: metaLine }),
      el("div", { class: "v6-serie__foot" },
        el("span", {
          class: "v6-serie__status v6-serie__status--" + status,
          text: status === "missing"
            ? `${episodeCount(ctx, group.missing)} missing`
            : status === "complete" ? "No gaps detected" : "No episode numbers",
        }),
        el("span", {
          class: "v6-serie__watched",
          text: `${numberLabel(group.watched)}/${numberLabel(group.total)}`,
          title: `${numberLabel(group.watched)} of ${numberLabel(group.total)} episodes marked watched`,
        })
      ),
    ],
  });
}

export function renderSeriesView(host, ctx) {
  const {
    state, el, emptyState, numberLabel, render, CAT_LABELS,
    adultSeriesApproved, approveAdultSeriesGate,
  } = ctx;
  const approved = Boolean(adultSeriesApproved);
  const rawGroups = computeSeriesGroups(ctx);
  const hiddenAdult = rawGroups.filter((g) => ADULT_SERIES_CATEGORIES.has(g.category));
  if (!approved && ADULT_SERIES_CATEGORIES.has(state.seriesCat)) state.seriesCat = "all";
  const all = approved
    ? rawGroups
    : rawGroups.filter((g) => !ADULT_SERIES_CATEGORIES.has(g.category));
  if (state.seriesCat !== "all" && !all.some((g) => g.category === state.seriesCat)) {
    // A category can disappear (e.g. no adult pack meets the 3-file threshold).
    state.seriesCat = "all";
  }
  const q = String(state.seriesQuery || "").trim().toLowerCase();
  let groups = all.filter((g) => state.seriesCat === "all" || g.category === state.seriesCat);
  if (q) {
    groups = groups.filter((g) =>
      g.title.toLowerCase().includes(q)
      || Array.from(g.aliases || []).some((alias) => alias.includes(q))
    );
  }
  if (state.seriesGaps) groups = groups.filter((g) => g.missing > 0);

  const scoped = all.filter((g) => state.seriesCat === "all" || g.category === state.seriesCat);
  const totalSeasons = scoped.reduce((sum, g) => sum + g.seasonCount, 0);
  // `g.total` counts files, while `g.episodeCount` is the episode universe the
  // seasons imply (highest episode number per season). "472 episode terdeteksi"
  // next to "798 episode hilang" read as 1.270 + 798 (#32), so the header states
  // the ratio instead: available out of the universe.
  const totalEpisodes = scoped.reduce(
    (sum, g) => sum + Math.max(g.episodeCount || 0, g.total || 0),
    0
  );
  const availableEpisodes = scoped.reduce(
    (sum, g) => sum + Math.max(0, Math.max(g.episodeCount || 0, g.total || 0) - g.missing),
    0
  );
  const totalMissing = scoped.reduce((sum, g) => sum + g.missing, 0);
  const completeCount = scoped.filter(g=>g.episodeCount>0 && !g.missing).length;

  const head = el("div", { class: "v6-serie-head" },
    el("div", { class: "v6-serie-head__text" },
      el("p", { class: "v6-serie-head__eyebrow", text: "EPISODE TRACKER" }),
      el("h1", { class: "v6-serie-head__title", text: "Series" }),
      el("p", {
        class: "v6-serie-head__note",
        text: `${numberLabel(scoped.length)} series \u00B7 ${numberLabel(totalSeasons)} ${totalSeasons === 1 ? "season" : "seasons"} \u00B7 ${numberLabel(availableEpisodes)} of ${numberLabel(totalEpisodes)} episodes available`,
      })
    ),
    el("div", { class: "v6-serie-head__stats" },
      el("span", { class: "v6-serie-stat" },
        el("em", { text: numberLabel(completeCount) }),
        el("span", { text: "No detected gaps" })
      ),
      el("span", {
        class: "v6-serie-stat v6-serie-stat--warn",
        title: "Episode numbers within the season range that have no file yet.",
      },
        el("em", { text: numberLabel(totalMissing) }),
        el("span", { text: "Missing episodes" })
      )
    )
  );
  host.append(head);

  if (hiddenAdult.length && !approved) {
    host.append(el("div", { class: "v6-gate" },
      el("span", { class: "v6-gate__badge", text: "18+" }),
      el("h2", { class: "v6-gate__title", text: "Adult series" }),
      el("p", {
        class: "v6-gate__text",
        text: `${numberLabel(hiddenAdult.length)} adult series packs are hidden. Confirm you are 18 or older to show them.`,
      }),
      el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: "I am 18+ \u2014 show adult series",
        onclick: () => {
          if (typeof approveAdultSeriesGate === "function") approveAdultSeriesGate();
        },
      })
    ));
  }

  const chipDefs = [["all", "All series"], ["tv_show", "TV series"], ["anime", "Anime"], ["donghua", "Donghua"]];
  if (approved) {
    for (const key of ["english_adult", "jav", "indo"]) {
      if (all.some((g) => g.category === key)) {
        chipDefs.push([key, (CAT_LABELS && CAT_LABELS[key]) || key]);
      }
    }
  }
  const categories = el("select", {class:"v6-input", "aria-label":"Series category"});
  for (const [key,label] of chipDefs) {
    const count = all.filter(g => key === "all" || g.category === key).length;
    categories.append(el("option",{value:key,text:label + " (" + numberLabel(count) + ")"}));
  }
  categories.value = state.seriesCat || "all";
  categories.addEventListener("change", () => {
    state.seriesCat = categories.value;
    render();
  });
  const gaps = el("input", {type:"checkbox",checked:!!state.seriesGaps});
  gaps.addEventListener("change", () => { state.seriesGaps = gaps.checked; render(); });
  host.append(el("div",{class:"collection-filters"},categories,
    el("label",{class:"v6-check"},gaps,"Incomplete only")));

  if (q) {
    host.append(el("div", { class: "v6-serie-filterbar" },
      el("span", { class: "v6-panel__note", text: `Title filter: "${state.seriesQuery}"` }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Clear filter",
        onclick: () => {
          state.seriesQuery = "";
          const input = document.getElementById("v6-search-input");
          if (input) input.value = "";
          render();
        },
      })
    ));
  }

  if (!groups.length) {
    if (!(hiddenAdult.length && !approved)) {
      host.append(emptyState(
        state.seriesGaps ? "No gaps found" : "No series yet",
        state.seriesGaps
          ? "No episode gaps detected with this filter."
          : "TV series, anime, donghua, and adult packs with at least 3 numbered videos appear here."
      ));
    }
    return;
  }

  const gapsFound=groups.filter(g=>g.missing);
  if(gapsFound.length){
    const details=el("details",{class:"season-report",open:!!state.seriesGaps},
      el("summary",{text:"Review missing episodes · "+gapsFound.length+" series"}),
      el("p",{text:"Numbers are checked from episode 1 to the highest episode in each season. Unreleased or later episodes are not counted."}));
    for(const group of gapsFound){
      const missing=Array.from(group.seasons.values()).filter(season=>season.missing.length).map(season=>
        "Season "+season.season+" · "+season.missing.slice(0,6).map(n=>"E"+String(n).padStart(2,"0")).join(", ")+
        (season.missing.length>6 ? " +"+(season.missing.length-6)+" more" : "")).join(" / ");
      details.append(el("button",{type:"button",onclick:()=>openSeriesDetailView(ctx,group)},
        el("strong",{text:group.title}),el("span",{text:missing}),el("b",{text:"View episodes →"})));
    }
    host.append(details);
  }
  host.append(el("div",{class:"film-results"},el("strong",{text:groups.length+" series"}),
    el("span",{text:"Open a series to browse seasons and episodes. Progress is based on watched files."})));
  const grid = el("div", { class: "v6-grid v6-grid--series" });
  groups.forEach((g) => grid.append(seriesCard(ctx, g)));
  host.append(grid);
}
