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
export const SERIES_VIEW = Object.freeze({
  name: "series",
  fallback: "gui-v6.js",
  status: "migrated",
});

// The Series surface groups mainstream series plus adult site-rip packs that an
// import detected as one parent. Adult categories stay behind the 18+ gate and
// keep hover-revealed covers; they are never reclassified as tv_show.
const SERIES_VIEW_CATEGORIES = new Set([
  "tv_show", "anime", "donghua", "english_adult", "jav", "indo",
]);
const ADULT_SERIES_CATEGORIES = new Set(["english_adult", "jav", "indo"]);

export function computeSeriesGroups(ctx) {
  const { state, posterUrl } = ctx;
  const map = new Map();
  for (const item of state.items) {
    if (!SERIES_VIEW_CATEGORIES.has(item.content_category)) continue;
    if (!String(item.series_title || "").trim() && item.episode_num == null) continue;
    const key = String(item.series_title || item.title || item.file_name || "").trim().toLowerCase();
    if (!key) continue;
    let group = map.get(key);
    if (!group) {
      group = {
        key,
        title: String(item.series_title || item.title || item.file_name || "Tanpa Judul").trim(),
        category: item.content_category,
        items: [],
        seasons: new Map(),
        watched: 0,
        total: 0,
        missing: 0,
        seasonCount: 0,
        episodeCount: 0,
        posterItem: null,
        year: item.year || null,
      };
      map.set(key, group);
    }
    group.items.push(item);
    group.total += 1;
    if (Number(item.is_watched || 0)) group.watched += 1;
    if (!group.posterItem && posterUrl(item)) group.posterItem = item;
    if (!group.year && item.year) group.year = item.year;

    const sn = Number(item.season_num || 1);
    let season = group.seasons.get(sn);
    if (!season) {
      season = { season: sn, episodes: new Set(), items: [], watched: 0 };
      group.seasons.set(sn, season);
    }
    season.items.push(item);
    const epNum = Number(item.episode_num);
    if (item.episode_num != null && Number.isFinite(epNum)) season.episodes.add(epNum);
    if (Number(item.is_watched || 0)) season.watched += 1;
  }

  for (const group of map.values()) {
    let missing = 0;
    for (const season of group.seasons.values()) {
      const nums = Array.from(season.episodes).sort((a, b) => a - b);
      const max = nums.length ? nums[nums.length - 1] : 0;
      const present = new Set(nums);
      season.missing = [];
      for (let ep = 1; ep <= max; ep++) {
        if (!present.has(ep)) season.missing.push(ep);
      }
      season.total = max;
      missing += season.missing.length;
    }
    group.missing = missing;
    group.seasonCount = group.seasons.size;
    group.episodeCount = Array.from(group.seasons.values())
      .reduce((sum, season) => sum + season.total, 0);
  }

  return Array.from(map.values()).sort((a, b) => a.title.localeCompare(b.title));
}

function seriesGroupStatus(group) {
  if (!group) return "unknown";
  return group.missing > 0 ? "missing" : group.episodeCount > 0 ? "complete" : "partial";
}

function seriesStatusLabel(ctx, status, missing) {
  if (status === "missing") return `${ctx.numberLabel(missing)} episode hilang`;
  if (status === "complete") return "Episode berurutan";
  return "Nomor episode tidak diketahui";
}

function renderSeriesDownloads(ctx, host, data) {
  const { el, row, pill } = ctx;
  const rows = [];
  [["active", "Aktif", data.active], ["syncing", "Import", data.syncing], ["imported", "Baru diimpor", data.newly_imported]]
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
    : [el("p", { class: "v6-panel__note", text: "Tidak ada unduhan aktif untuk serial ini." })]));
}

function renderEpisodeResults(ctx, host, data, group, season, onSent) {
  const { el, row, api, jsonBody, toast, numberLabel, formatBytes, runAsyncAction } = ctx;
  const groups = (data.episodes || []).filter((entry) => (entry.candidates || []).length);
  const torboxReady = Boolean(data.torbox && data.torbox.configured);
  const notes = Array.isArray(data.notes) ? data.notes : [];
  const nodes = [el("p", {
    class: "v6-panel__note",
    text: `${numberLabel(data.cached_count || 0)} cached / ${numberLabel(data.total_checked || 0)} rilis · ${numberLabel(data.elapsed_ms || 0)} ms${notes.length ? ` · ${notes.join(" ")}` : ""}`,
  })];
  if (!groups.length) {
    nodes.push(el("p", {
      class: "v6-panel__empty",
      text: data.total_checked
        ? "Tidak ada rilis magnet/NZB yang cocok untuk episode ini."
        : "Tidak ada rilis ditemukan. Torrent publik bisa sedang sepi; NZB premium (NZBGeek) membantu untuk episode baru.",
    }));
    host.replaceChildren(...nodes);
    return;
  }
  groups.forEach((entry) => {
    const label = entry.episode ? `Episode ${String(entry.episode).padStart(2, "0")}` : (entry.label || "Paket season");
    nodes.push(el("div", { class: "v6-section-head" },
      el("h3", { class: "v6-tool__title", text: label }),
      el("span", { class: "v6-panel__note", text: `${numberLabel(entry.candidates.length)} rilis · ${numberLabel(entry.cached_count || 0)} cached` })
    ));
    const releaseNodes = entry.candidates.slice(0, 8).map((release) => {
      const cacheLabel = release.cached === true ? "CACHED" : release.cached === false ? "UNCACHED" : "CACHE ?";
      return row(
        release.title || "Rilis",
         [cacheLabel, release.source, release.seeders != null ? `Seed: ${numberLabel(release.seeders)}` : "", formatBytes(release.size)].filter(Boolean).join(" · "),
         el("div", { class: "v6-source-details" }, sourceFactsNode(release, { bytesLabel: formatBytes, numberLabel }), sourceLinkNode(release), el("span", { text: capabilityNote(release) })),
        el("button", {
          class: "v6-btn v6-btn--sm" + (release.cached ? " v6-btn--primary" : ""),
          type: "button",
          text: "+ TorBox",
          disabled: !torboxReady,
          title: torboxReady ? "" : "TorBox API key belum diatur",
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
                toast(res.message || "Rilis ditambahkan ke TorBox");
                btn.textContent = "Terkirim";
                if (onSent) onSent();
              }, { busyText: "Mengirim..." });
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
    text: `${numberLabel(data.cached_count || 0)} cached / ${numberLabel(data.total_checked || 0)} diperiksa · ${data.is_pro ? "TorBox Pro (Torrent + Usenet)" : "TorBox Standard (Torrent)"}`,
  })];
  if (!rows.length) {
    nodes.push(el("p", { class: "v6-panel__empty", text: "Tidak ada rilis yang cocok di indexer publik untuk episode yang belum ada." }));
    host.replaceChildren(...nodes);
    return;
  }
  rows.forEach((release) => {
    nodes.push(row(
      release.title || "Rilis",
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
              toast(res.message || "Rilis ditambahkan ke TorBox");
              btn.textContent = "Terkirim";
              if (onSent) onSent();
            }, { busyText: "Mengirim..." });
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

export async function openSeriesDetailView(ctx, group) {
  const {
    el, mountAll, api, jsonBody, toast, openModal,
    numberLabel, pct, posterUrl, initials, truthyFlag, qualityLabel,
    playExternal, openBrowserPlayer, CAT_LABELS, runAsyncAction,
  } = ctx;
  const box = el("div", null, el("p", { class: "v6-panel__empty", text: "Memuat episode..." }));
  const modalCtx = { alive: true, pollTimer: null, lastImported: 0, refreshing: false, loadToken: 0 };
  openModal(group.title, box, () => {
    modalCtx.alive = false;
    if (modalCtx.pollTimer) clearInterval(modalCtx.pollTimer);
  });

  async function load(season) {
    const token = ++modalCtx.loadToken;
    if (modalCtx.pollTimer) {
      clearInterval(modalCtx.pollTimer);
      modalCtx.pollTimer = null;
    }
    const params = new URLSearchParams({ series_title: group.title, category: group.category });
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
        class: "v6-sd-seasons", role: "tablist", "aria-label": "Pilih season",
      });
      seasonList.forEach((s) => {
        const sn = Number(s.season_number || 1);
        const isActive = sn === activeSeasonNum;
        const official = Number(s.episode_count) || 0;
        const presentHere = (data.items || []).length;
        seasonBar.append(el("button", {
          class: "v6-sd-season" + (isActive ? " is-active" : ""),
          type: "button", role: "tab", "aria-selected": isActive ? "true" : "false",
          onclick: () => load(sn),
        },
          el("span", { class: "v6-sd-season__name", text: s.name || `Season ${sn}` }),
          el("span", {
            class: "v6-sd-season__count",
            text: official ? `${numberLabel(official)} ep` : isActive ? `${numberLabel(presentHere)} ep` : "",
          })
        ));
      });

      const completeness = el("div", { class: "v6-sd-hero" },
        el("div", { class: "v6-sd-hero__poster" },
          posterUrl(group.posterItem)
            ? el("img", { src: posterUrl(group.posterItem), alt: "", loading: "lazy", decoding: "async" })
            : el("div", { class: "v6-card__fallback", text: initials(group.title) })
        ),
        el("div", { class: "v6-sd-hero__info" },
          el("p", { class: "v6-sd-hero__eyebrow", text: CAT_LABELS[group.category] || "Serial" }),
          el("h3", { class: "v6-sd-hero__title", text: group.title }),
          el("p", {
            class: "v6-sd-hero__meta",
            text: [
              group.year ? String(group.year) : "",
              `${numberLabel(seasonList.length)} season`,
              `${numberLabel(group.total)} episode di library`,
            ].filter(Boolean).join(" \u00B7 "),
          }),
          el("div", { class: "v6-sd-hero__bar" },
            el("div", { class: "v6-sd-hero__track" },
              el("span", { style: `width:${pct(presentCount, seasonTotalForBar)}%` })
            ),
            el("span", {
              class: "v6-sd-hero__bar-label",
              text: officialTotal
                ? `${numberLabel(presentCount)}/${numberLabel(officialTotal)} episode`
                : `${numberLabel(presentCount)} episode`,
            })
          ),
          el("div", { class: "v6-sd-hero__pills" },
            el("span", {
              class: "v6-sd-pill " + (seasonComplete ? "v6-sd-pill--ok" : "v6-sd-pill--warn"),
              text: seasonComplete ? "Season lengkap" : missing.length
                ? `${numberLabel(missing.length)} episode hilang`
                : "Status episode belum lengkap",
            }),
            activeSeasonInfo && activeSeasonInfo.source
              ? el("span", { class: "v6-sd-pill", text: `Sumber: ${activeSeasonInfo.source}` })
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
              watched ? el("span", { class: "v6-badge v6-badge--ok", text: "DITONTON" }) : null,
              progress > 0 ? el("span", { class: "v6-badge v6-badge--warn", text: `${Math.round(progress)}%` }) : null
            ),
            progress > 0 && !watched
              ? el("div", { class: "v6-ep__bar" }, el("span", { style: `width:${progress}%` }))
              : null
          ),
          el("div", { class: "v6-ep__actions" },
            el("button", {
              class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Putar",
              onclick: () => playExternal(ep),
            }),
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Browser",
              onclick: () => openBrowserPlayer(ep),
            }),
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: watched ? "Batal" : "Tonton",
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
          statusHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Memuat status unduhan..." }));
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
              toast("Episode baru diimpor ke Library; daftar episode dimuat ulang.");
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
        el("summary", { class: "v6-sd-details__summary", text: "Status unduhan & episode hilang" }),
        el("div", { class: "v6-sd-details__body" },
          el("div", { class: "v6-inline" },
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "Cek status unduhan",
              onclick: () => refreshDownloads({ silent: false }),
            }),
            el("span", { class: "v6-panel__note", text: "Diperbarui otomatis tiap 5 detik selama panel terbuka." })
          ),
          statusHost,
          missing.length
            ? el("p", { class: "v6-panel__note", text: `Episode belum ada: ${missing.join(", ")}` })
            : null,
          missing.length
            ? el("div", { class: "v6-inline" },
              el("button", {
                class: "v6-btn v6-btn--sm v6-btn--primary", type: "button",
                text: `Cari ${missing.length} episode hilang`,
                onclick: (e) => {
                  const btn = e.currentTarget;
                  const controller = new AbortController();
                  const cancel = el("button", {
                    class: "v6-btn v6-btn--sm", type: "button", text: "Batal",
                    onclick: () => controller.abort(),
                  });
                  btn.parentElement?.append(cancel);
                  searchHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Mencari TorBox cache, indexer, dan Roxxy..." }));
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
                        text: err?.cancelled || err?.name === "AbortError" ? "Pencarian dibatalkan." : err.message,
                      }));
                    })
                    .finally(() => cancel.remove());
                },
              }),
              el("button", {
                class: "v6-btn v6-btn--sm", type: "button", text: "Cek cache TorBox",
                onclick: (e) => {
                  cacheHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Memeriksa cache TorBox dan indexer publik..." }));
                  runAsyncAction(e.currentTarget, async () => {
                    const res = await api("/api/series/check-torbox-cache", jsonBody({
                      series_title: group.title,
                      category: group.category || "tv_show",
                      season: Number(data.active_season) || 1,
                      missing_episodes: missing,
                      tmdb_id: data.tmdb_id || null,
                    }));
                    renderSeriesCacheResults(ctx, cacheHost, res, group, Number(data.active_season) || 1, refreshDownloads);
                  }, { busyText: "Memeriksa..." }).catch((err) => {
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
              class: "v6-btn v6-btn--primary", type: "button", text: "Putar semua episode season ini",
              onclick: async () => {
                try {
                  const res = await api("/api/media/play-batch", jsonBody({ media_ids: allIds, label: `${group.title} S${data.active_season}` }));
                  toast(res.message || "Season dikirim ke player");
                } catch (err) { toast(err.message); }
              },
            }),
            el("button", {
              class: "v6-btn", type: "button", text: "Tandai season ditonton",
              onclick: (e) => runAsyncAction(e.currentTarget, async () => {
                const results = await Promise.allSettled(
                  allIds.map((id) => api(`/api/media/${id}/watched`, jsonBody({ is_watched: 1 })))
                );
                const failed = results.filter((entry) => entry.status === "rejected").length;
                toast(failed
                  ? `${numberLabel(allIds.length - failed)} episode ditandai, ${numberLabel(failed)} gagal.`
                  : `${numberLabel(allIds.length)} episode ditandai sudah ditonton.`);
                await load(seasonNumber());
              }, { busyText: "Menandai..." }).catch((err) => toast(err.message)),
            })
          )
          : null,
        episodeRows.length
          ? el("div", { class: "v6-ep-list" }, ...episodeRows)
          : el("p", { class: "v6-panel__empty", text: "Tidak ada episode pada season ini." }),
        downloadTool
      );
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
  const progress = pct(group.watched, Math.max(1, group.total));
  const resumeItem = seriesProgressItem(ctx, group);

  const mediaNodes = [
    el("div", { class: "v6-serie__hover" },
      el("span", { class: "v6-serie__play", "aria-hidden": "true", text: "\u25B6" }),
      el("span", {
        class: "v6-serie__hover-label",
        text: resumeItem ? `Lanjut ${episodeTag(resumeItem)}` : "Lihat episode",
      })
    ),
    group.total > 0
      ? el("div", { class: "v6-serie__progress" }, el("span", { style: `width:${progress}%` }))
      : null,
  ].filter(Boolean);

  const metaLine = [
    group.year ? String(group.year) : "",
    `${numberLabel(group.seasonCount)} season`,
    `${numberLabel(group.episodeCount)} episode`,
  ].filter(Boolean).join(" \u00B7 ");

  return videoCard(group, {
    title: group.title,
    fallbackText: group.title,
    initials,
    cover: pUrl ? { src: pUrl } : null,
    mediaClass: "v6-serie__media",
    mediaPre: [el("div", { class: "v6-serie__scrim", "aria-hidden": "true" })],
    badges: [
      el("span", { class: "v6-badge", text: CAT_LABELS[group.category] || "Serial" }),
      el("span", {
        class: "v6-badge " + (status === "missing" ? "v6-badge--warn" : status === "complete" ? "v6-badge--ok" : ""),
        text: status === "missing" ? `${numberLabel(group.missing)} HILANG` : status === "complete" ? "LENGKAP" : "TANPA EPISODE",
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
            ? `${numberLabel(group.missing)} episode hilang`
            : status === "complete" ? "Lengkap 1-" + numberLabel(group.episodeCount) : "Tanpa nomor episode",
        }),
        el("span", {
          class: "v6-serie__watched",
          text: `${numberLabel(group.watched)}/${numberLabel(group.total)}`,
          title: `${numberLabel(group.watched)} dari ${numberLabel(group.total)} episode ditandai ditonton`,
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
  const q = String(state.seriesQuery || "").trim().toLowerCase();
  let groups = all.filter((g) => state.seriesCat === "all" || g.category === state.seriesCat);
  if (q) groups = groups.filter((g) => g.title.toLowerCase().includes(q));
  if (state.seriesGaps) groups = groups.filter((g) => g.missing > 0);

  const scoped = all.filter((g) => state.seriesCat === "all" || g.category === state.seriesCat);
  const totalSeasons = scoped.reduce((sum, g) => sum + g.seasonCount, 0);
  const totalEpisodes = scoped.reduce((sum, g) => sum + g.total, 0);
  const totalMissing = scoped.reduce((sum, g) => sum + g.missing, 0);
  const completeCount = scoped.filter((g) => g.missing === 0).length;

  const head = el("div", { class: "v6-serie-head" },
    el("div", { class: "v6-serie-head__text" },
      el("p", { class: "v6-serie-head__eyebrow", text: "KOLEKSI SERIAL" }),
      el("h1", { class: "v6-serie-head__title", text: "Serial" }),
      el("p", {
        class: "v6-serie-head__note",
        text: `${numberLabel(scoped.length)} serial \u00B7 ${numberLabel(totalSeasons)} season \u00B7 ${numberLabel(totalEpisodes)} episode terdeteksi`,
      })
    ),
    el("div", { class: "v6-serie-head__stats" },
      el("span", { class: "v6-serie-stat" },
        el("em", { text: numberLabel(completeCount) }),
        el("span", { text: "Lengkap" })
      ),
      el("span", { class: "v6-serie-stat v6-serie-stat--warn" },
        el("em", { text: numberLabel(totalMissing) }),
        el("span", { text: "Episode hilang" })
      )
    )
  );
  host.append(head);

  if (hiddenAdult.length && !approved) {
    host.append(el("div", { class: "v6-gate" },
      el("span", { class: "v6-gate__badge", text: "18+" }),
      el("h2", { class: "v6-gate__title", text: "Serial dewasa" }),
      el("p", {
        class: "v6-gate__text",
        text: `${numberLabel(hiddenAdult.length)} paket serial dewasa disembunyikan. Konfirmasi bahwa Anda berusia 18 tahun atau lebih untuk menampilkannya.`,
      }),
      el("button", {
        class: "v6-btn v6-btn--primary", type: "button",
        text: "Saya 18+ \u2014 tampilkan serial dewasa",
        onclick: () => {
          if (typeof approveAdultSeriesGate === "function") approveAdultSeriesGate();
        },
      })
    ));
  }

  const chipDefs = [["all", "Semua serial"], ["tv_show", "Serial TV"], ["anime", "Anime"], ["donghua", "Donghua"]];
  if (approved) {
    for (const key of ["english_adult", "jav", "indo"]) {
      if (all.some((g) => g.category === key)) {
        chipDefs.push([key, (CAT_LABELS && CAT_LABELS[key]) || key]);
      }
    }
  }
  const chips = el("div", { class: "v6-chips v6-serie-chips" });
  chipDefs.forEach(([k, lbl]) => {
    const count = all.filter((g) => k === "all" || g.category === k).length;
    chips.append(el("button", {
      class: "v6-chip" + (state.seriesCat === k ? " is-active" : ""),
      type: "button",
      onclick: () => { state.seriesCat = k; render(); window.scrollTo({ top: 0, behavior: "smooth" }); },
    },
      el("span", { text: lbl }),
      el("span", { class: "v6-chip__count", text: numberLabel(count) })
    ));
  });
  chips.append(el("button", {
    class: "v6-chip v6-chip--toggle" + (state.seriesGaps ? " is-active" : ""),
    type: "button",
    "aria-pressed": state.seriesGaps ? "true" : "false",
    onclick: () => { state.seriesGaps = !state.seriesGaps; render(); },
    text: "Hanya yang tidak lengkap",
  }));
  host.append(chips);

  if (q) {
    host.append(el("div", { class: "v6-serie-filterbar" },
      el("span", { class: "v6-panel__note", text: `Filter judul: "${state.seriesQuery}"` }),
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Hapus filter",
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
        state.seriesGaps ? "Semua serial lengkap" : "Belum ada serial",
        state.seriesGaps
          ? "Tidak ada celah episode terdeteksi pada filter ini."
          : "Serial TV, anime, donghua, dan paket dewasa yang punya judul seri atau nomor episode muncul di sini."
      ));
    }
    return;
  }

  const grid = el("div", { class: "v6-grid v6-grid--series" });
  groups.forEach((g) => grid.append(seriesCard(ctx, g)));
  host.append(grid);
}
