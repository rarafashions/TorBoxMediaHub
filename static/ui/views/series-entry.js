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
import { detailTabs } from "../core/discovery/detail.js";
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

function seasonNumberOf(item) {
  const raw = item ? item.season_num : null;
  if (raw == null || String(raw).trim() === "") return 1;
  const parsed = Number(raw);
  return Number.isFinite(parsed) ? parsed : 1;
}

function seasonLabel(number, fallback = "") {
  return Number(number) === 0 ? (fallback || "Specials") : (fallback || `Season ${number}`);
}

function numericSeason(value, fallback = 1) {
  if (value == null || String(value).trim() === "") return fallback;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
}

function seriesDownloadHints(group, release) {
  const item = (Array.isArray(group && group.items) ? group.items : []).find((row) =>
    row && (row.metadata || row.source_key || row.poster_url || row.poster || row.metadata_source || Array.isArray(row.subtitles))) || {};
  const itemMetadata = item.metadata && typeof item.metadata === "object"
    ? item.metadata
    : Object.fromEntries([
      ["name", item.title],
      ["description", item.overview || item.description],
      ["poster", item.poster_url || item.poster],
      ["year", item.year],
      ["tmdb_id", item.tmdb_id],
      ["anilist_id", item.anilist_id],
      ["genres", item.genres],
      ["cast", item.cast],
      ["_metadataSource", item.metadata_source],
    ].filter(([, value]) => value != null && value !== ""));
  const metadata = release && release.metadata && typeof release.metadata === "object"
    ? release.metadata
    : (Object.keys(itemMetadata).length ? itemMetadata : undefined);
  return {
    sourceKey: (release && (release.source_key || release.sourceKey)) || item.source_key || undefined,
    metadata,
    posterUrl: (release && (release.poster_url || release.posterUrl)) || item.poster_url || item.poster || undefined,
    subtitles: Array.isArray(release && release.subtitles)
      ? release.subtitles
      : (Array.isArray(item.subtitles) ? item.subtitles : undefined),
  };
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
                  ...seriesDownloadHints(group, release),
                  cacheMode: release.cached === true ? "cached" : "uncached",
                  season: numericSeason(season),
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
                ...seriesDownloadHints(group, release),
                cacheMode: release.cached ? "cached" : "uncached",
                season: numericSeason(season),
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
  const season = seasonNumberOf(item);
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

const PROTECTED_SERIES_CATEGORIES = new Set(["jav", "english_adult", "indo"]);

function representativeItem(group) {
  if (!group) return null;
  return group.posterItem || (Array.isArray(group.items) && group.items[0]) || null;
}

function seriesNextEpisode(ctx, group) {
  const items = (group.items || []).slice().sort((a, b) => {
    const sa = seasonNumberOf(a);
    const sb = seasonNumberOf(b);
    if (sa !== sb) return sa - sb;
    return (Number(a.episode_num) || 0) - (Number(b.episode_num) || 0);
  });
  const resume = seriesProgressItem(ctx, group);
  if (resume) {
    const tag = episodeTag(resume);
    return { item: resume, label: tag ? `Resume ${tag}` : "Resume episode" };
  }
  const next = items.find((item) => !ctx.truthyFlag(item.is_watched));
  if (next) return { item: next, label: episodeTag(next) ? `Next ${episodeTag(next)}` : "Next episode" };
  return items[0] ? { item: items[0], label: "Watch again" } : null;
}

function seriesOverviewPanel(ctx, group, data, onOpenDetails, onRefreshOfficial) {
  const { el, numberLabel, CAT_LABELS, playExternal } = ctx;
  const rep = representativeItem(group) || {};
  const overview = (data && data.overview) || {};
  const activeSeasonInfo = data && Array.isArray(data.seasons)
    ? data.seasons.find((entry) => Number(entry.season_number) === Number(data.active_season))
    : null;
  const rawGenres = Array.isArray(overview.genres)
    ? overview.genres
    : Array.isArray(rep.genres) ? rep.genres : String(overview.genres || rep.genres || "").split(",");
  const genres = rawGenres.map((entry) => String(entry || "").trim()).filter(Boolean);
  const rawCast = overview.cast != null ? overview.cast
    : rep.cast != null ? rep.cast : rep.actresses;
  const castSource = Array.isArray(rawCast) ? rawCast : String(rawCast || "").split(",");
  const castNames = [];
  for (const entry of castSource) {
    const name = typeof entry === "string" ? entry : entry && entry.name;
    const clean = String(name || "").trim();
    if (clean) castNames.push(clean);
  }
  const plot = overview.plot || rep.plot || "";
  const seasonSource = (data && data.season_source)
    || (activeSeasonInfo && activeSeasonInfo.source)
    || "";
  const provider = overview.provider || overview.source || seasonSource || "";
  const providerId = overview.external_id || overview.provider_id
    || (data && (data.external_id || data.tmdb_id || data.anilist_id))
    || "";
  const cacheTime = data && data.season_cache_updated_at ? String(data.season_cache_updated_at) : "";
  const rating = Number(overview.rating) > 0 ? Number(overview.rating) : Number(rep.rating);
  const runtime = Number(overview.runtime) > 0 ? Number(overview.runtime) : Number(rep.runtime);
  const providerChips = [
    provider ? el("span", { class: "v6-tag", text: `Provider: ${provider}` }) : null,
    providerId ? el("span", { class: "v6-tag", text: `Provider ID: ${providerId}` }) : null,
    seasonSource ? el("span", { class: "v6-tag", text: `Season source: ${seasonSource}` }) : null,
    cacheTime ? el("span", { class: "v6-tag", text: `Cached ${cacheTime}` }) : null,
    typeof onRefreshOfficial === "function"
      ? el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Refresh official data",
        onclick: onRefreshOfficial,
      })
      : null,
  ].filter(Boolean);
  const next = seriesNextEpisode(ctx, group);
  const rows = [
    ["Category", CAT_LABELS[group.category] || group.category],
    ["Year", overview.year || group.year || rep.year || ""],
    ["Seasons", group.seasonCount],
    ["Episodes in Library", `${numberLabel(group.total)} (${numberLabel(group.watched)} watched)`],
    ["Rating", rating > 0 ? `\u2605 ${rating.toFixed(1)}/10` : ""],
    ["Runtime", runtime > 0 ? `${numberLabel(runtime)} min` : ""],
    ["Studio", overview.studio || rep.studio || ""],
    ["Director", overview.director || rep.director || ""],
    ["Released", overview.release_date || rep.release_date || ""],
    ["Genres", genres.join(", ")],
    ["Starring", castNames.slice(0, 10).join(", ")],
    ["TMDb", data && data.tmdb_id ? String(data.tmdb_id) : ""],
    ["AniList", data && data.anilist_id ? String(data.anilist_id) : ""],
  ].filter(([, value]) => value !== "" && value != null);
  const hasOverview = data && data.overview && (plot || genres.length || castNames.length
    || overview.studio || overview.director || overview.release_date || rating > 0 || runtime > 0);
  return el("div", { class: "v6-sd-overview" },
    el("div", { class: "film-overview" },
      plot
        ? el("p", { class: "film-story", text: String(plot) })
        : el("p", { class: "film-director", text: "No synopsis yet. Open an episode's Details to edit its metadata." }),
      providerChips.length
        ? el("div", { class: "v6-sd-overview__provider v6-tagrow" }, ...providerChips)
        : null,
      next
        ? el("div", { class: "film-buttons" },
          el("button", {
            class: "v6-btn v6-btn--primary", type: "button", text: next.label,
            onclick: () => { if (next.item) playExternal(next.item); },
          }),
          el("button", {
            class: "v6-btn", type: "button", text: "Episode details",
            onclick: () => { if (next.item) onOpenDetails(next.item); },
          })
        )
        : null,
      el("dl", { class: "film-credits" }, ...rows.flatMap(([name, value]) => [
        el("dt", { text: name }),
        el("dd", { text: String(value) }),
      ])),
      el("p", {
        class: "v6-panel__note",
        text: hasOverview
          ? "Series overview uses series-level metadata with per-episode fallbacks."
          : "Series overview uses metadata from the first episode with artwork. Per-episode metadata stays editable from Details.",
      }),
      seasonSource
        ? el("p", {
          class: "v6-panel__note",
          text: `Season structure source: ${seasonSource}${cacheTime ? ` \u00B7 cached ${cacheTime}` : " \u00B7 from the Library"}. Refresh official data only when you need a provider update.`,
        })
        : null
    )
  );
}

function subtitleLanguagesOf(item) {
  const languages = new Set();
  const tracks = Array.isArray(item && item.subtitle_tracks) ? item.subtitle_tracks : [];
  tracks.forEach((track) => {
    const language = String((track && track.language) || "").toLowerCase();
    if (language) languages.add(language);
  });
  for (const language of Array.isArray(item && item.subtitle_languages) ? item.subtitle_languages : []) {
    const clean = String(language || "").toLowerCase();
    if (clean) languages.add(clean);
  }
  // Older rows only carry has_subtitle/subtitle_path; keep them visible as an
  // "other" track instead of claiming the episode has no subtitle at all.
  if (!languages.size && item && (item.has_subtitle || item.subtitle_path)) languages.add("other");
  return languages;
}

function subtitleChipLabel(language) {
  if (language === "id" || language === "en") return language.toUpperCase();
  if (language === "other") return "SUB";
  return String(language || "?").toUpperCase();
}

function subtitleCoverage(items) {
  const counts = { total: 0, id: 0, en: 0, other: 0, none: 0 };
  (Array.isArray(items) ? items : []).forEach((item) => {
    counts.total += 1;
    const languages = subtitleLanguagesOf(item);
    if (languages.has("id")) counts.id += 1;
    if (languages.has("en")) counts.en += 1;
    if ([...languages].some((language) => language !== "id" && language !== "en")) counts.other += 1;
    if (!languages.size) counts.none += 1;
  });
  return counts;
}

function shiftableSubtitleTracks(item) {
  return (Array.isArray(item && item.subtitle_tracks) ? item.subtitle_tracks : [])
    .filter((track) => track
      && track.source === "external"
      && (track.language === "en" || track.language === "id"));
}

function seriesRelatedCard(ctx, item, opener) {
  const { el, posterUrl, initials } = ctx;
  const title = item.title || item.file_name || "Untitled";
  const pUrl = posterUrl(item);
  const media = el("div", { class: "v6-related-card__media" },
    el("div", { class: "v6-card__fallback", text: initials(title) })
  );
  if (pUrl) {
    const img = el("img", {
      src: pUrl,
      alt: "",
      loading: "lazy",
      decoding: "async",
      referrerpolicy: "no-referrer",
    });
    img.addEventListener("error", () => img.remove());
    media.append(img);
  }
  const reason = item.related_reason || item.smart_reason || item.site || "";
  return el("article", {
    class: "v6-related-card",
    tabindex: "0",
    role: "button",
    "aria-label": `Open ${title}`,
    onclick: () => opener(item),
    onkeydown: (event) => {
      if (event.target !== event.currentTarget) return;
      if (event.key !== "Enter" && event.key !== " ") return;
      event.preventDefault();
      opener(item);
    },
  },
    media,
    el("div", { class: "v6-related-card__body" },
      el("span", { class: "v6-related-card__title", text: title }),
      reason ? el("span", { class: "v6-related-card__reason", text: reason }) : null
    )
  );
}

export async function openSeriesDetailView(ctx, group, initialTab = "episodes") {
  const {
    el, mountAll, api, jsonBody, toast, openModal,
    numberLabel, pct, posterUrl, initials, truthyFlag, qualityLabel,
    playExternal, openBrowserPlayer, CAT_LABELS, runAsyncAction,
  } = ctx;
  const openMediaDetail = typeof ctx.openMediaDetail === "function" ? ctx.openMediaDetail : null;
  const askConfirm = (options) => (typeof ctx.confirmDialog === "function"
    ? ctx.confirmDialog(options)
    : Promise.resolve(window.confirm(options.message || "Continue?")));

  const modalCtx = {
    alive: true, pollTimer: null, importedBySeason: {},
    loadToken: 0, activeSeason: 1, activeTab: initialTab || "episodes",
    playlistScope: "season", activeItems: [], seriesData: null,
  };
  let packRequest = null;
  let managePacksRefresher = null;
  let modal = null;
  let relatedLoaded = false;
  let relatedLoading = false;
  const getPacks = () => {
    if (!packRequest) packRequest = api("/api/packs").then((result) => result.items || []).catch((error) => { packRequest = null; throw error; });
    return packRequest;
  };

  const heroHost = el("div", { class: "v6-sd-hero-host" });
  const episodesHost = el("div", null, el("p", { class: "v6-panel__empty", text: "Loading episodes..." }));
  const overviewHost = el("div", null, el("p", { class: "v6-panel__empty", text: "Loading overview..." }));
  const subtitlesHost = el("div", null, el("p", { class: "v6-panel__empty", text: "Loading subtitles..." }));
  const relatedResultHost = el("div", { class: "v6-tool__result" });
  const relatedReloadButton = el("button", {
    class: "v6-btn v6-btn--sm", type: "button", text: "Find related titles",
    onclick: async (e) => {
      const button = e.currentTarget;
      if (button.disabled) return;
      button.disabled = true;
      try {
        await loadRelated(true);
      } finally {
        button.disabled = false;
      }
    },
  });
  const relatedHost = el("div", null,
    el("p", {
      class: "film-help",
      text: "Related Library titles are ranked from genre, cast, studio, and catalog metadata. Nothing is downloaded automatically.",
    }),
    el("section", { class: "v6-tool v6-tool--wide" },
      el("h3", { class: "v6-tool__title", text: "Related titles" }),
      relatedReloadButton,
      relatedResultHost
    )
  );
  const playlistsHost = el("div", null, el("p", { class: "v6-panel__empty", text: "Loading playlists..." }));
  const manageHost = el("div");

  const tabs = detailTabs([
    { id: "episodes", label: "Episodes", count: group.total, node: episodesHost },
    { id: "overview", label: "Overview", node: overviewHost },
    { id: "subtitles", label: "Subtitles", count: group.total, node: subtitlesHost },
    { id: "related", label: "Related", node: relatedHost },
    { id: "playlists", label: "Playlists", node: playlistsHost },
    { id: "manage", label: "Manage", node: manageHost },
  ], {
    ariaLabel: "Series details",
    className: "film-tabs series-tabs",
    active: modalCtx.activeTab,
    onSelect: (id) => {
      modalCtx.activeTab = id;
      if (id === "related") loadRelated();
      else if (id === "playlists") renderPlaylistsPanel();
    },
  });
  const sheet = el("div", {
    class: "v6-modal__detail series-sheet"
      + (PROTECTED_SERIES_CATEGORIES.has(String(group.category || "").toLowerCase()) ? " film-protected" : ""),
  }, heroHost, tabs);
  modal = openModal(group.title, sheet, () => {
    modalCtx.alive = false;
    if (modalCtx.pollTimer) clearInterval(modalCtx.pollTimer);
  });

  const setModalTitle = (title) => {
    const modalNode = modal && modal.modal ? modal.modal : null;
    if (!modalNode) return;
    modalNode.setAttribute("aria-label", String(title));
    const titleNode = modalNode.querySelector(".v6-modal__title");
    if (titleNode) titleNode.textContent = String(title);
  };

  const openEpisodeDetails = (item) => {
    if (!item || !openMediaDetail) return;
    if (modal) modal.close();
    openMediaDetail(item);
  };

  let refreshingOfficial = false;
  const refreshOfficialData = async () => {
    if (refreshingOfficial) return;
    refreshingOfficial = true;
    toast("Refreshing official season data...");
    try {
      await load(modalCtx.activeSeason, false, true);
      toast("Official series data refreshed");
    } catch (err) {
      toast(err.message);
    } finally {
      refreshingOfficial = false;
    }
  };

  async function reopenSeries(preferredTitle) {
    const preferred = String(preferredTitle || group.title || "").trim().toLowerCase();
    if (typeof ctx.refreshBootstrap === "function") {
      const ok = await ctx.refreshBootstrap(false);
      if (ok) {
        if (typeof ctx.render === "function") ctx.render();
        const groups = groupSeriesItems(ctx.state ? ctx.state.items : [], ctx.posterUrl);
        const oldIds = new Set(group.items.map((item) => Number(item.id)));
        const ranked = groups
          .map((entry) => ({
            entry,
            overlap: entry.items.filter((item) => oldIds.has(Number(item.id))).length,
          }))
          .filter((row) => row.overlap > 0)
          .sort((a, b) => b.overlap - a.overlap);
        const next = (ranked[0] && ranked[0].entry)
          || groups.find((entry) => entry.category === group.category && entry.title.toLowerCase() === preferred)
          || groups.find((entry) => entry.title.toLowerCase() === preferred)
          || groups.find((entry) => entry.category === group.category && entry.title.toLowerCase() === String(group.title).toLowerCase())
          || groups.find((entry) => entry.title.toLowerCase() === String(group.title).toLowerCase());
        if (next) {
          if (modal) modal.close();
          openSeriesDetailView(ctx, next, modalCtx.activeTab);
          return;
        }
      }
    }
    await load(modalCtx.activeSeason);
  }

  async function refreshSeriesState() {
    if (typeof ctx.refreshBootstrap !== "function") return;
    try {
      await ctx.refreshBootstrap(false);
    } catch (_) {
      // The playlist action already succeeded; a failed bootstrap refresh must
      // not turn it into a visible error.
    }
  }

  async function loadRelated(force = false) {
    if (relatedLoading || (relatedLoaded && !force)) return;
    const seed = representativeItem(group);
    if (!seed || seed.id == null) {
      relatedLoaded = true;
      relatedResultHost.replaceChildren(el("p", {
        class: "v6-panel__note",
        text: "No episode is available to seed related titles.",
      }));
      return;
    }
    relatedLoading = true;
    relatedResultHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Searching for related titles..." }));
    try {
      const data = await api(`/api/media/${Number(seed.id)}/related?limit=8`);
      if (!modalCtx.alive) return;
      const ownIds = new Set((group.items || []).map((item) => Number(item.id)));
      const library = (Array.isArray(data.library) ? data.library : [])
        .filter((row) => row && row.id != null && !ownIds.has(Number(row.id)));
      if (library.length) {
        relatedResultHost.replaceChildren(
          el("p", { class: "v6-panel__note", text: "From Library" }),
          el("div", { class: "v6-related-grid" },
            ...library.map((row) => seriesRelatedCard(ctx, row, openEpisodeDetails)))
        );
      } else {
        relatedResultHost.replaceChildren(el("p", {
          class: "v6-panel__note",
          text: "No related titles matched yet. Add genres, cast, or studio to episode metadata for better results.",
        }));
      }
      relatedLoaded = true;
      relatedReloadButton.textContent = "Reload related titles";
    } catch (err) {
      if (modalCtx.alive) {
        relatedResultHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
      }
    } finally {
      relatedLoading = false;
    }
  }

  function renderPlaylistsPanel(noticeText = "") {
    const playlists = Array.isArray(ctx.state && ctx.state.playlists) ? ctx.state.playlists : [];
    const activeSeason = numericSeason(modalCtx.activeSeason);
    const allItems = group.items || [];
    const seasonItems = (Array.isArray(modalCtx.activeItems) && modalCtx.activeItems.length
      ? modalCtx.activeItems
      : allItems.filter((item) => seasonNumberOf(item) === activeSeason));
    const rows = playlists.map((playlist) => {
      const memberIds = new Set((Array.isArray(playlist.items) ? playlist.items : [])
        .map((entry) => Number(entry && entry.id != null ? entry.id : entry)));
      const contained = allItems.filter((item) => memberIds.has(Number(item.id))).length;
      return { playlist, memberIds, contained };
    });
    const containing = rows.filter((row) => row.contained > 0);
    const nodes = [];
    if (noticeText) nodes.push(el("p", { class: "v6-panel__note", text: noticeText }));
    nodes.push(el("p", {
      class: "film-help",
      text: "Add the active season or every episode in this series to a playlist. Episodes already in the destination playlist are skipped.",
    }));
    const scope = el("select", { class: "v6-input", "aria-label": "Playlist scope" },
      el("option", {
        value: "season",
        text: `${seasonLabel(activeSeason)} (${episodeCount(ctx, seasonItems.length)})`,
        selected: modalCtx.playlistScope !== "all",
      }),
      el("option", {
        value: "all",
        text: `All episodes (${episodeCount(ctx, allItems.length)})`,
        selected: modalCtx.playlistScope === "all",
      })
    );
    scope.addEventListener("change", () => { modalCtx.playlistScope = scope.value; });
    const scopeItems = () => (scope.value === "all" ? allItems : seasonItems);
    const scopeIds = () => scopeItems()
      .map((item) => Number(item.id))
      .filter((id) => Number.isFinite(id) && id > 0);
    nodes.push(el("div", { class: "v6-inline v6-sd-playlist-scope" },
      el("span", { class: "v6-panel__note", text: "Scope" }),
      scope,
      el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Refresh playlists",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          await refreshSeriesState();
          renderPlaylistsPanel("Playlist list refreshed.");
        }, { busyText: "Refreshing..." }).catch((err) => toast(err.message)),
      })
    ));
    if (containing.length) {
      nodes.push(
        el("p", {
          class: "v6-panel__note",
          text: `Already in ${numberLabel(containing.length)} playlist${containing.length === 1 ? "" : "s"}.`,
        }),
        el("div", { class: "v6-tagrow" },
          ...containing.map(({ playlist, contained }) => el("span", { class: "v6-tag" },
            el("span", {
              text: `${playlist.name || "Playlist"} \u00B7 ${numberLabel(contained)}/${numberLabel(allItems.length)}`,
            })
          ))
        )
      );
    } else {
      nodes.push(el("p", { class: "v6-panel__note", text: "No playlist contains an episode of this series yet." }));
    }
    if (playlists.length) {
      const destination = el("select", { class: "v6-input", "aria-label": "Destination playlist" },
        ...rows.map(({ playlist, contained }) => el("option", {
          value: String(playlist.id),
          text: `${playlist.name || "Untitled"} (${numberLabel(contained)}/${numberLabel(allItems.length)})`,
        }))
      );
      const addButton = el("button", {
        class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Add to playlist",
        onclick: (e) => runAsyncAction(e.currentTarget, async () => {
          const target = Number(destination.value);
          if (!target) { toast("Choose a destination playlist first."); return; }
          const ids = scopeIds();
          if (!ids.length) { toast("This scope has no episodes to add."); return; }
          const row = rows.find((entry) => Number(entry.playlist.id) === target);
          const playlist = row ? row.playlist : null;
          const name = playlist && playlist.name ? playlist.name : "playlist";
          const pendingIds = ids.filter((id) => !row || !row.memberIds.has(id));
          if (!pendingIds.length) {
            toast(`All ${episodeCount(ctx, ids.length)} in this scope are already in "${name}".`);
            return;
          }
          await api(`/api/playlists/${target}/items`, jsonBody({ media_ids: pendingIds }));
          toast(`Adding ${episodeCount(ctx, pendingIds.length)} to "${name}"`);
          await refreshSeriesState();
          renderPlaylistsPanel(`Queued ${episodeCount(ctx, pendingIds.length)} for "${name}". Refresh the list after the task finishes.`);
        }, { busyText: "Adding..." }).catch((err) => {
          if (typeof ctx.adoptConflictTask !== "function" || !ctx.adoptConflictTask(err)) toast(err.message);
        }),
      });
      nodes.push(el("div", { class: "v6-inline" }, destination, addButton));
    } else {
      nodes.push(el("p", { class: "v6-panel__note", text: "No playlists yet. Create one below with the active scope." }));
    }
    const createButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "New playlist from this scope",
      onclick: (e) => {
        const ids = scopeIds();
        if (!ids.length) { toast("This scope has no episodes to add."); return; }
        const name = window.prompt("New playlist name:", `${group.title} playlist`);
        if (!name || !name.trim()) return;
        runAsyncAction(e.currentTarget, async () => {
          await api("/api/playlists", jsonBody({ name: name.trim(), media_ids: ids }));
          toast(`Creating playlist "${name.trim()}" with ${episodeCount(ctx, ids.length)}`);
          await refreshSeriesState();
          renderPlaylistsPanel(`Playlist "${name.trim()}" is being created with ${episodeCount(ctx, ids.length)}. Refresh the list after the task finishes.`);
        }, { busyText: "Creating..." }).catch((err) => {
          if (typeof ctx.adoptConflictTask !== "function" || !ctx.adoptConflictTask(err)) toast(err.message);
        });
      },
    });
    nodes.push(el("div", { class: "v6-inline" }, createButton));
    mountAll(playlistsHost, ...nodes);
  }

  function buildSubtitlesPanel(data) {
    const seasonItems = Array.isArray(data.items) ? data.items : [];
    const activeSeason = numericSeason(data.active_season);
    const panel = el("div", { class: "v6-sd-subtitles" });
    const coverageHost = el("div", { class: "v6-sd-coverage" });
    const listHost = el("div", { class: "v6-sd-sub__list" });
    const batchNote = el("p", { class: "v6-panel__note", hidden: true, "aria-live": "polite" });
    const batchButton = el("button", {
      class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Find missing subtitles",
    });

    const coverageChip = (text, ok) => el("span", {
      class: "v6-tag" + (ok ? " v6-tag--ok" : ""),
      text,
    });

    const coverageFromStats = (stats) => ({
      total: Number(stats && stats.total) || 0,
      id: Number(stats && stats.by_language && stats.by_language.id) || 0,
      en: Number(stats && stats.by_language && stats.by_language.en) || 0,
      other: Number(stats && stats.by_language && stats.by_language.other) || 0,
      none: Number(stats && stats.missing) || 0,
    });
    const seasonStats = (sn) => {
      const bySeason = data && data.subtitle_stats && data.subtitle_stats.by_season;
      if (!bySeason) return null;
      return bySeason[String(sn)] || bySeason[sn] || null;
    };

    const paintCoverage = () => {
      const seasons = Array.isArray(data.seasons) && data.seasons.length
        ? data.seasons
        : [{ season_number: activeSeason, name: seasonLabel(activeSeason) }];
      const rows = seasons.map((season) => {
        const sn = numericSeason(season.season_number);
        // The active season keeps its fresh per-episode tracks; other seasons use
        // the backend series-wide subtitle_stats instead of stale bootstrap rows.
        const stats = sn === activeSeason ? null : seasonStats(sn);
        const items = sn === activeSeason
          ? seasonItems
          : (group.items || []).filter((item) => seasonNumberOf(item) === sn);
        const coverage = stats ? coverageFromStats(stats) : subtitleCoverage(items);
        return el("div", { class: "v6-sd-coverage__row" },
          el("span", { class: "v6-sd-coverage__season", text: season.name || seasonLabel(sn) }),
          el("span", { class: "v6-sd-coverage__stat", text: `${numberLabel(coverage.total)} in Library` }),
          coverageChip(`ID ${numberLabel(coverage.id)}/${numberLabel(coverage.total)}`, coverage.id > 0),
          coverageChip(`EN ${numberLabel(coverage.en)}/${numberLabel(coverage.total)}`, coverage.en > 0),
          coverage.other ? coverageChip(`Other ${numberLabel(coverage.other)}/${numberLabel(coverage.total)}`, true) : null,
          coverage.total && coverage.none === coverage.total
            ? el("span", { class: "v6-tag v6-tag--warn", text: "No subtitles" })
            : null
        );
      });
      mountAll(coverageHost, ...rows, el("p", {
        class: "v6-panel__note",
        text: "Coverage counts episodes with at least one subtitle track in each language. Other means any language other than ID/EN, including embedded tracks with no recorded language.",
      }));
    };

    const applySubtitleAvailability = (ep, language, res) => {
      const lang = String(language || "").toLowerCase();
      if (res && res.item) Object.assign(ep, res.item);
      const languages = Array.isArray(ep.subtitle_languages) ? ep.subtitle_languages.slice() : [];
      if (lang && !languages.includes(lang)) languages.push(lang);
      ep.subtitle_languages = languages;
      ep.has_subtitle = 1;
      if (!ep.subtitle_lang) ep.subtitle_lang = lang;
      const subtitle = res && res.subtitle ? res.subtitle : null;
      if (subtitle) {
        const trackLang = String(subtitle.language || lang).toLowerCase();
        const embedded = Boolean(subtitle.is_embedded)
          || String(subtitle.subtitle_path || "").startsWith("embedded://");
        const tracks = Array.isArray(ep.subtitle_tracks) ? ep.subtitle_tracks.slice() : [];
        const exists = tracks.some((track) => String(track.language || "").toLowerCase() === trackLang
          && String(track.source || "") === (embedded ? "embedded" : "external"));
        if (!exists) {
          tracks.push({
            language: trackLang,
            source: embedded ? "embedded" : "external",
            kind: subtitle.track_kind || subtitle.kind || "full",
          });
        }
        ep.subtitle_tracks = tracks;
      }
      const source = (group.items || []).find((item) => Number(item.id) === Number(ep.id));
      if (source && source !== ep) Object.assign(source, ep);
    };

    const buildRow = (ep) => {
      const chipsHost = el("div", { class: "v6-sd-sub__chips" });
      const statusNote = el("span", { class: "v6-panel__note" });
      const shiftSlot = el("div", { class: "v6-sd-sub__shift", hidden: true });
      const shiftButton = el("button", {
        class: "v6-btn v6-btn--sm", type: "button", text: "Shift timing",
      });
      const findButton = (label, language) => {
        const props = {
          class: "v6-btn v6-btn--sm", type: "button", text: label,
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            statusNote.textContent = `Searching ${language.toUpperCase()} subtitle...`;
            const res = await api(`/api/media/${ep.id}/subtitle/${language}`, jsonBody({}));
            applySubtitleAvailability(ep, language, res);
            statusNote.textContent = res.already_available
              ? `${language.toUpperCase()} subtitle already available.`
              : `${language.toUpperCase()} subtitle found.`;
            refresh();
            paintCoverage();
            toast(res.already_available
              ? `${episodeTag(ep) || "Episode"} already has ${language.toUpperCase()} subtitles`
              : `${episodeTag(ep) || "Episode"} ${language.toUpperCase()} subtitle found`);
          }, { busyText: "Searching..." }).catch((err) => {
            statusNote.textContent = err.message;
            if (typeof ctx.adoptConflictTask !== "function" || !ctx.adoptConflictTask(err)) toast(err.message);
          }),
        };
        return el("button", typeof ctx.conflictGuardProps === "function"
          ? ctx.conflictGuardProps("subtitle", props)
          : props);
      };
      const refresh = () => {
        const languages = [...subtitleLanguagesOf(ep)].sort((a, b) => {
          const order = { id: 0, en: 1 };
          return (order[a] == null ? 2 : order[a]) - (order[b] == null ? 2 : order[b]) || a.localeCompare(b);
        });
        chipsHost.replaceChildren(...(languages.length
          ? languages.map((language) => el("span", {
            class: "v6-tag" + (language === "id" || language === "en" ? " v6-tag--ok" : ""),
            text: subtitleChipLabel(language),
          }))
          : [el("span", { class: "v6-tag v6-tag--warn", text: "No subtitle" })]));
        const shiftable = shiftableSubtitleTracks(ep);
        shiftButton.disabled = !shiftable.length;
        shiftButton.title = shiftable.length
          ? "Shift an external ID/EN subtitle file by \u00B10.5 seconds"
          : "No external ID/EN subtitle file is available to shift.";
        if (!shiftable.length) shiftSlot.hidden = true;
      };
      shiftButton.addEventListener("click", () => {
        if (shiftButton.disabled) return;
        if (!shiftSlot.hidden) {
          shiftSlot.hidden = true;
          return;
        }
        const tracks = shiftableSubtitleTracks(ep);
        if (!tracks.length) return;
        const seen = new Set();
        const select = el("select", { class: "v6-input", "aria-label": "Subtitle language to shift" });
        tracks.forEach((track) => {
          const language = String(track.language || "").toLowerCase();
          if (!language || seen.has(language)) return;
          seen.add(language);
          select.append(el("option", {
            value: language,
            text: `${language.toUpperCase()}${track.kind ? ` \u00B7 ${track.kind}` : ""}`,
          }));
        });
        const note = el("p", {
          class: "v6-panel__note",
          text: "Shift the timing when subtitles run too early or too late. One .bak backup is kept.",
        });
        const shift = (offset, button) => runAsyncAction(button, async () => {
          const res = await api(`/api/media/${ep.id}/subtitle/${select.value}/shift`, jsonBody({ offset_ms: offset }));
          const signed = `${res.offset_ms > 0 ? "+" : ""}${res.offset_ms}`;
          note.textContent = `Timing for ${String(res.language).toUpperCase()} shifted ${signed} ms. .bak backup: ${res.backup ? "yes" : "no"}.`;
          toast(`Timing for ${String(res.language).toUpperCase()} shifted ${signed} ms`);
        }, { busyText: "Shifting..." }).catch((err) => {
          note.textContent = err.message;
          if (typeof ctx.adoptConflictTask === "function") ctx.adoptConflictTask(err);
        });
        shiftSlot.replaceChildren(note,
          el("div", { class: "v6-inline" },
            select,
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "\u22120.5 s",
              title: "Move subtitles 500 ms earlier",
              onclick: (e) => shift(-500, e.currentTarget),
            }),
            el("button", {
              class: "v6-btn v6-btn--sm", type: "button", text: "+0.5 s",
              title: "Move subtitles 500 ms later",
              onclick: (e) => shift(500, e.currentTarget),
            })
          )
        );
        shiftSlot.hidden = false;
      });
      refresh();
      return el("article", { class: "v6-sd-sub" },
        el("div", { class: "v6-sd-sub__head" },
          el("span", { class: "v6-sd-sub__tag", text: episodeTag(ep) || "Episode" }),
          el("h4", { class: "v6-sd-sub__title", text: ep.title || ep.file_name || "Episode" }),
          statusNote
        ),
        chipsHost,
        el("div", { class: "v6-sd-sub__actions" },
          findButton("Find ID subtitle", "id"),
          findButton("Find EN subtitle", "en"),
          shiftButton
        ),
        shiftSlot
      );
    };

    batchButton.addEventListener("click", async () => {
      const ids = seasonItems
        .filter((ep) => {
          const languages = subtitleLanguagesOf(ep);
          return !languages.has("id") || !languages.has("en");
        })
        .map((ep) => Number(ep.id))
        .filter((id) => Number.isFinite(id) && id > 0);
      if (!ids.length) {
        toast("Every episode in this season already has ID and EN subtitles.");
        return;
      }
      let confirmed = false;
      try {
        confirmed = await askConfirm({
          title: "Find missing subtitles",
          message: `Search missing ID/EN subtitles for ${episodeCount(ctx, ids.length)} in ${seasonLabel(activeSeason)}? A background task will run; cancel it from Downloads \u2192 Background tasks.`,
          confirmLabel: "Find subtitles",
        });
      } catch (_) {
        confirmed = false;
      }
      if (!confirmed || !modalCtx.alive) return;
      batchButton.disabled = true;
      batchNote.hidden = false;
      batchNote.textContent = `Starting subtitle search for ${episodeCount(ctx, ids.length)}...`;
      try {
        const res = await api("/api/tasks/batch-subtitle", jsonBody({ media_ids: ids }));
        if (typeof ctx.adoptTask === "function") ctx.adoptTask(res, `Find subtitles \u00B7 ${seasonLabel(activeSeason)}`);
        batchNote.textContent = `Background subtitle search started for ${episodeCount(ctx, ids.length)}. Open Downloads \u2192 Background tasks to watch progress or cancel.`;
        toast(`Subtitle search started for ${episodeCount(ctx, ids.length)}`);
      } catch (err) {
        batchNote.textContent = err.message;
        if (typeof ctx.adoptConflictTask !== "function" || !ctx.adoptConflictTask(err)) toast(err.message);
      } finally {
        batchButton.disabled = false;
      }
    });

    mountAll(panel,
      el("p", {
        class: "film-help",
        text: "Subtitle coverage and per-episode search for this series. Find missing subtitles runs as a cancellable background task in Downloads.",
      }),
      el("section", { class: "v6-tool v6-tool--wide" },
        el("h3", { class: "v6-tool__title", text: "Subtitle coverage" }),
        coverageHost
      ),
      el("section", { class: "v6-tool v6-tool--wide" },
        el("h3", { class: "v6-tool__title", text: `Episode subtitles \u00B7 ${seasonLabel(activeSeason)}` }),
        el("div", { class: "v6-inline" }, batchButton),
        batchNote,
        listHost
      )
    );
    paintCoverage();
    if (seasonItems.length) {
      listHost.append(...seasonItems.map((ep) => buildRow(ep)));
    } else {
      listHost.append(el("p", { class: "v6-panel__empty", text: "No episodes in this season, so there are no subtitle tracks to check." }));
    }
    return panel;
  }

  function buildManagePanel() {
    const total = group.items.length;
    const plural = total === 1 ? "episode" : "episodes";
    const field = (labelText, control) => el("label", { class: "v6-field" },
      el("span", { class: "v6-field__label", text: labelText }),
      control
    );
    const bulkNote = el("p", { class: "v6-panel__note", hidden: true });
    const setBulkNote = (text) => {
      bulkNote.textContent = text;
      bulkNote.hidden = !text;
    };
    const scopePayload = (action, extra = {}) => {
      const payload = {
        action,
        series_title: group.title,
        category: group.category,
        ...extra,
      };
      if (group.seriesKey) payload.series_key = group.seriesKey;
      if (group.sourceScoped && group.items[0] && group.items[0].id) {
        payload.anchor_id = group.items[0].id;
      }
      return payload;
    };
    const manageAction = (action, extra) => api("/api/series/manage", jsonBody(scopePayload(action, extra)));
    const summarize = (res) => res.message
      || `${numberLabel(res.updated || 0)} updated, ${numberLabel(res.failed || 0)} failed, ${numberLabel(res.skipped || 0)} skipped.`;
    const seriesIds = () => (group.items || [])
      .map((item) => Number(item.id))
      .filter((id) => Number.isFinite(id) && id > 0);

    const titleInput = el("input", {
      class: "v6-input", type: "text", value: group.title, "aria-label": "Series title",
    });
    const renameButton = el("button", {
      class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Rename series",
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const nextTitle = titleInput.value.trim();
        if (!nextTitle) { toast("Enter a series title first."); return; }
        if (nextTitle === group.title) { toast("Title is unchanged."); return; }
        const confirmed = await askConfirm({
          title: "Rename series",
          message: `Rename "${group.title}" to "${nextTitle}"? Apply to ${total} ${plural}.`,
          confirmLabel: "Rename series",
        });
        if (!confirmed) return;
        setBulkNote(`Renaming ${total} ${plural}...`);
        const res = await manageAction("rename_series", { new_series_title: nextTitle });
        setBulkNote(summarize(res));
        if ((res.failed || 0) > 0) {
          toast(`${res.failed} episode update${res.failed === 1 ? "" : "s"} failed`);
          if ((res.updated || 0) > 0) {
            await load(modalCtx.activeSeason);
            if (typeof ctx.render === "function") ctx.render();
          }
          return;
        }
        if ((res.updated || 0) === 0) {
          toast(res.message || "Series title is unchanged.");
          return;
        }
        group.title = nextTitle;
        group.key = nextTitle.toLowerCase();
        setModalTitle(nextTitle);
        toast(res.message || `Series renamed to "${nextTitle}"`);
        packRequest = null;
        modalCtx.seriesData = null;
        await reopenSeries(nextTitle);
      }, { busyText: "Renaming..." }).catch((err) => toast(err.message)),
    });

    const categoryOptions = Object.entries(CAT_LABELS).filter(([key]) => key !== "all" && key !== "uncategorized");
    const categorySelect = el("select", { class: "v6-input", "aria-label": "Series category" },
      ...categoryOptions.map(([key, label]) => el("option", {
        value: key, text: label, selected: key === group.category,
      }))
    );
    const lockInput = el("input", { type: "checkbox", checked: true, "aria-label": "Lock classification" });
    const overrideInput = el("input", { type: "checkbox", "aria-label": "Override classification lock" });
    const categoryButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Apply category to series",
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const category = categorySelect.value;
        const lock = lockInput.checked;
        const force = overrideInput.checked;
        const confirmed = await askConfirm({
          title: "Apply category",
          message: `Apply "${CAT_LABELS[category] || category}" to ${total} ${plural}?`
            + (force ? " Locked episodes will be overridden." : " Locked episodes are skipped."),
          confirmLabel: "Apply category",
        });
        if (!confirmed) return;
        setBulkNote(`Applying category to ${total} ${plural}...`);
        const res = await manageAction("set_category", {
          new_category: category,
          lock,
          force,
          learn: true,
          note: "Manual series edit from GUI v6",
        });
        setBulkNote(summarize(res));
        if ((res.failed || 0) > 0) {
          toast(`${res.failed} episode update${res.failed === 1 ? "" : "s"} failed`);
        }
        if ((res.updated || 0) === 0) {
          if ((res.failed || 0) === 0) toast(res.message || "No episode category changed.");
          return;
        }
        group.category = category;
        toast(res.message || `Category applied to ${numberLabel(res.updated)} ${plural}`);
        packRequest = null;
        modalCtx.seriesData = null;
        await reopenSeries(group.title);
      }, { busyText: "Applying..." }).catch((err) => toast(err.message)),
    });

    const posterInput = el("input", {
      class: "v6-input", type: "url", placeholder: "Manual poster URL (https://...)",
      "aria-label": "Manual series cover URL",
    });
    const posterButton = el("button", {
      class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Save series cover",
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const url = posterInput.value.trim();
        if (!url) { toast("Enter a poster URL first."); return; }
        const confirmed = await askConfirm({
          title: "Save series cover",
          message: `Apply this cover to ${total} ${plural}? The image is downloaded and validated first.`,
          confirmLabel: "Save cover",
        });
        if (!confirmed) return;
        setBulkNote(`Validating and saving the cover for ${total} ${plural}...`);
        const res = await manageAction("set_poster", { poster_url: url });
        setBulkNote(summarize(res));
        if ((res.updated || 0) === 0) {
          toast((res.errors && res.errors[0] && res.errors[0].error) || res.message || "Cover could not be saved.");
          return;
        }
        toast(res.message || "Series cover saved");
        packRequest = null;
        modalCtx.seriesData = null;
        await reopenSeries(group.title);
      }, { busyText: "Saving..." }).catch((err) => toast(err.message)),
    });

    const forceEnrichInput = el("input", { type: "checkbox", "aria-label": "Force re-enrich metadata" });
    const startSeriesTask = async (path, label, body, noteText, confirmTitle, confirmMessage) => {
      const confirmed = await askConfirm({
        title: confirmTitle,
        message: confirmMessage,
        confirmLabel: confirmTitle,
      });
      if (!confirmed) return;
      try {
        const res = await api(path, jsonBody(body));
        if (!res || res.ok === false) {
          const message = (res && res.error) || `${label} could not start.`;
          setBulkNote(message);
          toast(message);
          return;
        }
        if (typeof ctx.adoptTask === "function") ctx.adoptTask(res, label);
        setBulkNote(noteText);
        toast(`${label} started`);
      } catch (err) {
        setBulkNote(err.message);
        if (typeof ctx.adoptConflictTask !== "function" || !ctx.adoptConflictTask(err)) toast(err.message);
      }
    };
    const enrichTaskButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Enrich series metadata",
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const ids = seriesIds();
        if (!ids.length) { toast("This series has no episode to enrich."); return; }
        await startSeriesTask(
          "/api/tasks/batch-enrich",
          "Enrich metadata",
          { media_ids: ids, force: forceEnrichInput.checked },
          `Background metadata enrichment started for ${episodeCount(ctx, ids.length)}. Open Downloads \u2192 Background tasks to watch progress or cancel.`,
          "Enrich series metadata",
          `Enrich metadata for ${episodeCount(ctx, ids.length)} in this series?`,
        );
      }, { busyText: "Starting..." }).catch((err) => toast(err.message)),
    });
    const subtitleTaskButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Find series subtitles",
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const ids = seriesIds();
        if (!ids.length) { toast("This series has no episode to search."); return; }
        await startSeriesTask(
          "/api/tasks/batch-subtitle",
          "Find subtitles",
          { media_ids: ids },
          `Background subtitle search started for ${episodeCount(ctx, ids.length)}. Open Downloads \u2192 Background tasks to watch progress or cancel.`,
          "Find series subtitles",
          `Search missing subtitles for ${episodeCount(ctx, ids.length)} in this series?`,
        );
      }, { busyText: "Starting..." }).catch((err) => toast(err.message)),
    });

    const removeGroupButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Remove series grouping",
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const confirmed = await askConfirm({
          title: "Remove series grouping",
          message: `Clear the series title and episode numbers for ${total} ${plural}? Files stay in the Library and are not deleted.`,
          confirmLabel: "Remove grouping",
        });
        if (!confirmed) return;
        const res = await manageAction("remove_grouping");
        setBulkNote(summarize(res));
        if ((res.updated || 0) === 0) {
          toast(res.message || "No episode grouping changed.");
          return;
        }
        toast(res.message || "Series grouping removed");
        if (modal) modal.close();
        if (typeof ctx.refreshBootstrap === "function") await ctx.refreshBootstrap(false);
        if (typeof ctx.render === "function") ctx.render();
      }, { busyText: "Removing..." }).catch((err) => toast(err.message)),
    });

    const matchQueryInput = el("input", {
      class: "v6-input", type: "text", value: group.title,
      "aria-label": "Provider search title",
    });
    const matchResultsHost = el("div", { class: "v6-tool__result" });
    const matchProvider = group.category === "tv_show" ? "tmdb" : "anilist";
    const supportsFixMatch = ["tv_show", "anime", "donghua"].includes(group.category);
    const renderMatchResults = (matches) => {
      if (!Array.isArray(matches) || !matches.length) {
        mountAll(matchResultsHost, el("p", {
          class: "v6-panel__note",
          text: "No provider match was found. Try the original title or a shorter query.",
        }));
        return;
      }
      mountAll(matchResultsHost, ...matches.map((match) => el("div", { class: "v6-sd-pack" },
        el("div", { class: "v6-section-head" },
          el("strong", { text: match.title || "Untitled" }),
          el("span", {
            class: "v6-panel__note",
            text: [
              match.year ? String(match.year) : "",
              match.format || "",
              match.provider ? `${match.provider} #${match.provider_id}` : "",
              match.episodes ? `${numberLabel(match.episodes)} ep` : "",
            ].filter(Boolean).join(" \u00B7 "),
          })
        ),
        match.original_title && match.original_title !== match.title
          ? el("p", { class: "v6-panel__note", text: match.original_title })
          : null,
        el("div", { class: "v6-inline" },
          el("button", {
            class: "v6-btn v6-btn--sm v6-btn--primary", type: "button",
            text: `Match ${match.provider === "anilist" ? "AniList" : "TMDb"} #${match.provider_id}`,
            onclick: (e) => runAsyncAction(e.currentTarget, async () => {
              const confirmed = await askConfirm({
                title: "Fix match",
                message: `Match "${group.title}" to "${match.title}" (#${match.provider_id})? `
                  + `The provider ID is saved for the whole series.`,
                confirmLabel: "Save match",
              });
              if (!confirmed) return;
              const res = await manageAction("fix_match", {
                provider: match.provider, provider_id: Number(match.provider_id),
                display_title: match.title || "", year: match.year || null,
              });
              setBulkNote(summarize(res));
              if ((res.updated || 0) === 0) {
                toast((res.errors && res.errors[0] && res.errors[0].error) || res.message || "Match could not be saved.");
                return;
              }
              toast(res.message || "Provider match saved");
              packRequest = null;
              modalCtx.seriesData = null;
              await reopenSeries(group.title);
            }, { busyText: "Saving..." }).catch((err) => toast(err.message)),
          })
        )
      )));
    };
    const matchSearchButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Search provider",
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const query = matchQueryInput.value.trim();
        if (!query) { toast("Enter a title to search first."); return; }
        matchResultsHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Searching provider catalogue..." }));
        const params = new URLSearchParams({
          series_title: query, category: group.category, limit: "5",
        });
        const res = await api(`/api/series/match-candidates?${params.toString()}`);
        renderMatchResults(res.items || []);
      }, { busyText: "Searching..." }).catch((err) => toast(err.message)),
    });

    const mergeTitleInput = el("input", {
      class: "v6-input", type: "text", placeholder: "Target series title",
      "aria-label": "Target series title for merge",
    });
    const mergeCategorySelect = el("select", { class: "v6-input", "aria-label": "Target series category for merge" },
      ...Object.entries(CAT_LABELS)
        .filter(([key]) => key !== "all" && key !== "uncategorized")
        .map(([key, label]) => el("option", {
          value: key, text: label, selected: key === group.category,
        }))
    );
    const mergeButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Merge into target",
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const targetTitle = mergeTitleInput.value.trim();
        if (!targetTitle) { toast("Enter the target series title first."); return; }
        const targetCategory = mergeCategorySelect.value;
        if (targetTitle.toLowerCase() === group.title.toLowerCase() && targetCategory === group.category) {
          toast("Source and target series are the same.");
          return;
        }
        const confirmed = await askConfirm({
          title: "Merge series",
          message: `Move ${total} ${plural} from "${group.title}" into "${targetTitle}" `
            + `(${CAT_LABELS[targetCategory] || targetCategory})? Files stay in the Library.`,
          confirmLabel: "Merge series",
        });
        if (!confirmed) return;
        setBulkNote(`Merging ${total} ${plural} into "${targetTitle}"...`);
        const res = await manageAction("merge_series", {
          target_series_title: targetTitle, target_category: targetCategory,
        });
        setBulkNote(summarize(res));
        if ((res.failed || 0) > 0) {
          toast(`${res.failed} episode update${res.failed === 1 ? "" : "s"} failed`);
        }
        if ((res.updated || 0) === 0) {
          if ((res.failed || 0) === 0) toast(res.message || "No episode was merged.");
          return;
        }
        toast(res.message || `Merged into "${targetTitle}"`);
        if (modal) modal.close();
        if (typeof ctx.refreshBootstrap === "function") await ctx.refreshBootstrap(false);
        if (typeof ctx.render === "function") ctx.render();
      }, { busyText: "Merging..." }).catch((err) => toast(err.message)),
    });

    const splitChecks = [];
    const splitList = el("div", { class: "v6-sd-split-list" },
      ...(group.items || [])
        .slice()
        .sort((a, b) => (
          seasonNumberOf(a) - seasonNumberOf(b)
          || Number(a.episode_num || 0) - Number(b.episode_num || 0)
          || String(a.file_name || "").localeCompare(String(b.file_name || ""))
        ))
        .map((item) => {
          const checkbox = el("input", { type: "checkbox", "aria-label": `Select ${item.file_name || item.title || "episode"}` });
          splitChecks.push({ item, checkbox });
          const tag = episodeTag(item);
          return el("label", { class: "v6-toggle-row" },
            checkbox,
            el("span", {
              text: [
                tag || "Episode",
                item.title || item.file_name || `#${item.id}`,
              ].filter(Boolean).join(" \u00B7 "),
            })
          );
        })
    );
    const splitTitleInput = el("input", {
      class: "v6-input", type: "text", placeholder: "New series title",
      "aria-label": "New series title for split",
    });
    const splitCategorySelect = el("select", { class: "v6-input", "aria-label": "New series category for split" },
      ...Object.entries(CAT_LABELS)
        .filter(([key]) => key !== "all" && key !== "uncategorized")
        .map(([key, label]) => el("option", {
          value: key, text: label, selected: key === group.category,
        }))
    );
    const splitButton = el("button", {
      class: "v6-btn v6-btn--sm", type: "button", text: "Split selected episodes",
      onclick: (e) => runAsyncAction(e.currentTarget, async () => {
        const selected = splitChecks
          .filter((entry) => entry.checkbox.checked)
          .map((entry) => Number(entry.item.id))
          .filter((id) => Number.isFinite(id) && id > 0);
        if (!selected.length) { toast("Select at least one episode to split."); return; }
        if (selected.length >= total) { toast("Leave at least one episode in the original series."); return; }
        const newTitle = splitTitleInput.value.trim();
        if (!newTitle) { toast("Enter the new series title first."); return; }
        const newCategory = splitCategorySelect.value;
        const confirmed = await askConfirm({
          title: "Split series",
          message: `Move ${episodeCount(ctx, selected.length)} into "${newTitle}" `
            + `(${CAT_LABELS[newCategory] || newCategory})? Provider match is cleared for the new series.`,
          confirmLabel: "Split series",
        });
        if (!confirmed) return;
        setBulkNote(`Splitting ${episodeCount(ctx, selected.length)} into "${newTitle}"...`);
        const res = await manageAction("split_series", {
          media_ids: selected, new_series_title: newTitle, new_category: newCategory,
        });
        setBulkNote(summarize(res));
        if ((res.updated || 0) === 0) {
          toast((res.errors && res.errors[0] && res.errors[0].error) || res.message || "No episode was split.");
          return;
        }
        toast(res.message || `Split into "${newTitle}"`);
        packRequest = null;
        modalCtx.seriesData = null;
        await reopenSeries(group.title);
      }, { busyText: "Splitting..." }).catch((err) => toast(err.message)),
    });

    const packsHost = el("div", { class: "v6-tool__result" });
    const packField = (labelText, control) => field(labelText, control);

    function renderPacks(packs) {
      const keys = new Set(
        group.items
          .filter((item) => item.torbox_kind && item.torbox_item_id != null)
          .map((item) => `${String(item.torbox_kind).toLowerCase()}:${item.torbox_item_id}`)
      );
      const matchesPack = (packKey) => Boolean(packKey) && [...keys].some(
        (key) => packKey === key || String(packKey).startsWith(`${key}:`)
      );
      const relevant = (packs || []).filter((pack) => matchesPack(pack.pack_key));
      if (!relevant.length) {
        mountAll(packsHost, el("p", {
          class: "v6-panel__note",
          text: "No TorBox Pack is recorded for these episodes. Grouping can still be edited per episode from Details.",
        }));
        return;
      }
      const rows = relevant.map((pack) => {
        const lockedFiles = Number(pack.classification_locked_files || 0);
        const manualFiles = Number(pack.manual_title_files || 0);
        const modeSelect = el("select", { class: "v6-input", "aria-label": `Pack mode for ${pack.parent_name || pack.pack_key}` },
          ...[["auto", "Automatic"], ["sequential", "Sequential"], ["manual", "Manual"], ["off", "Off"]].map(([value, label]) =>
            el("option", { value, text: label, selected: value === (pack.mode || "auto") })
          )
        );
        const startInput = el("input", {
          class: "v6-input", type: "number", min: "1", value: String(pack.episode_start || 1),
          "aria-label": "Pack episode start",
        });
        const packTitleInput = el("input", {
          class: "v6-input", type: "text", value: pack.series_title || "", "aria-label": "Pack series title",
        });
        const overrideLockInput = el("input", {
          type: "checkbox",
          "aria-label": `Override lock for ${pack.parent_name || pack.pack_key}`,
          disabled: manualFiles > 0,
        });
        const saveButton = el("button", {
          class: "v6-btn v6-btn--sm v6-btn--primary", type: "button", text: "Save Pack",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            if (manualFiles > 0) {
              toast("Manually edited titles protect this pack. Resolve them in the library first.");
              return;
            }
            if (lockedFiles > 0 && !overrideLockInput.checked) {
              toast("Enable Override lock to unlock and regroup this pack.");
              return;
            }
            if (lockedFiles > 0 && overrideLockInput.checked) {
              const confirmed = await askConfirm({
                title: "Override pack lock",
                message: `Unlock ${numberLabel(lockedFiles)} classification-locked file(s) in this pack and regroup it? Manually edited titles stay protected.`,
                confirmLabel: "Override lock",
              });
              if (!confirmed) return;
            }
            const nextTitle = packTitleInput.value.trim();
            const res = await api("/api/packs/update", jsonBody({
              kind: pack.kind, item_id: pack.item_id, pack_key: pack.pack_key,
              mode: modeSelect.value,
              series_title: nextTitle, episode_start: Number(startInput.value) || 1,
              force: Boolean(overrideLockInput.checked),
            }));
            toast(res.message || "Pack updated");
            packRequest = null;
            modalCtx.seriesData = null;
            await reopenSeries(nextTitle || group.title);
          }, { busyText: "Updating..." }).catch((err) => toast(err.message)),
        });
        const syncSave = () => {
          saveButton.disabled = manualFiles > 0 || (lockedFiles > 0 && !overrideLockInput.checked);
          saveButton.title = manualFiles > 0
            ? "Manually edited titles protect this pack."
            : (lockedFiles > 0 && !overrideLockInput.checked ? "Enable Override lock to regroup this pack." : "");
        };
        overrideLockInput.addEventListener("change", syncSave);
        syncSave();
        const resetButton = pack.overridden ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Reset override",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await api("/api/packs/reset", jsonBody({
              kind: pack.kind, item_id: pack.item_id, pack_key: pack.pack_key,
            }));
            toast(res.message || "Pack override removed");
            packRequest = null;
            modalCtx.seriesData = null;
            await reopenSeries(group.title);
          }, { busyText: "Resetting..." }).catch((err) => toast(err.message)),
        }) : null;
        const splitButton = (pack.mode || "auto") !== "off" ? el("button", {
          class: "v6-btn v6-btn--sm", type: "button", text: "Split pack",
          onclick: (e) => runAsyncAction(e.currentTarget, async () => {
            const res = await manageAction("split_pack", {
              kind: pack.kind, item_id: pack.item_id, pack_key: pack.pack_key,
            });
            toast(res.message || "Pack split");
            packRequest = null;
            modalCtx.seriesData = null;
            await reopenSeries(group.title);
          }, { busyText: "Splitting..." }).catch((err) => toast(err.message)),
        }) : null;
        return el("div", { class: "v6-sd-pack" },
          el("div", { class: "v6-section-head" },
            el("strong", { text: pack.parent_name || pack.pack_key || "Pack" }),
            el("span", {
              class: "v6-panel__note",
              text: `${numberLabel(pack.video_files || 0)} files \u00B7 ${pack.decision || "unknown"}${pack.overridden ? " \u00B7 Override active" : ""}`,
            }),
            lockedFiles
              ? el("span", { class: "v6-tag v6-tag--warn", text: `LOCKED \u00B7 ${numberLabel(lockedFiles)}` })
              : el("span", { class: "v6-tag v6-tag--ok", text: "UNLOCKED" }),
            manualFiles
              ? el("span", { class: "v6-tag v6-tag--failed", text: `MANUAL TITLE \u00B7 ${numberLabel(manualFiles)}` })
              : null
          ),
          pack.reason ? el("p", { class: "v6-panel__note", text: pack.reason }) : null,
          el("div", { class: "v6-curate" },
            packField("Mode", modeSelect),
            packField("Episode start", startInput),
            packField("Series title", packTitleInput)
          ),
          lockedFiles > 0 ? el("label", { class: "v6-toggle-row" },
            overrideLockInput,
            el("span", { text: `Override lock (unlock ${numberLabel(lockedFiles)} classification lock${lockedFiles === 1 ? "" : "s"} for this pack)` })
          ) : null,
          manualFiles > 0 ? el("p", {
            class: "v6-panel__note",
            text: `${numberLabel(manualFiles)} manually edited title${manualFiles === 1 ? "" : "s"} remain protected; resolve them in the library first.`,
          }) : null,
          el("div", { class: "v6-inline" }, saveButton, resetButton, splitButton)
        );
      });
      mountAll(packsHost, ...rows);
    }

    async function refreshPacks() {
      const dataPacks = modalCtx.seriesData && Array.isArray(modalCtx.seriesData.packs)
        ? modalCtx.seriesData.packs
        : null;
      if (dataPacks) {
        renderPacks(dataPacks);
        return;
      }
      mountAll(packsHost, el("p", { class: "v6-panel__note", text: "Loading Pack decisions..." }));
      try {
        renderPacks(await getPacks());
      } catch (error) {
        mountAll(packsHost, el("p", { class: "v6-panel__note", text: `Could not load Pack decisions: ${error.message}` }));
      }
    }
    managePacksRefresher = refreshPacks;

    mountAll(manageHost,
      el("p", {
        class: "film-help",
        text: "Changes here apply to the whole series. Episode-specific edits remain available from Details.",
      }),
      el("div", { class: "v6-detail-tools" },
        el("section", { class: "v6-tool v6-tool--wide" },
          el("h3", { class: "v6-tool__title", text: "Series identity" }),
          el("div", { class: "v6-curate" },
            field(`Series title (applies to ${total} ${plural})`, titleInput),
            field("Category", categorySelect)
          ),
          el("label", { class: "v6-toggle-row" },
            lockInput,
            el("span", { text: "Lock classification (do not overwrite automatically)" })
          ),
          el("label", { class: "v6-toggle-row" },
            overrideInput,
            el("span", { text: "Override existing classification lock for this action" })
          ),
          el("div", { class: "v6-inline" }, renameButton, categoryButton)
        ),
        el("section", { class: "v6-tool" },
          el("h3", { class: "v6-tool__title", text: "Series cover" }),
          el("p", {
            class: "v6-panel__note",
            text: "Applies the validated cover to every episode in this series. Use an episode's Details to set a different cover for that episode.",
          }),
          el("div", { class: "v6-inline" }, posterInput, posterButton)
        ),
        supportsFixMatch ? el("section", { class: "v6-tool v6-tool--wide" },
          el("h3", { class: "v6-tool__title", text: "Fix provider match" }),
          el("p", {
            class: "v6-panel__note",
            text: `Search ${matchProvider === "anilist" ? "AniList" : "TMDb"} and save the correct provider ID to this series. Display metadata is stored in series_meta; episodes keep their own metadata.`,
          }),
          el("div", { class: "v6-inline" }, matchQueryInput, matchSearchButton),
          matchResultsHost
        ) : null,
        el("section", { class: "v6-tool v6-tool--wide" },
          el("h3", { class: "v6-tool__title", text: "Merge & split series" }),
          el("p", {
            class: "v6-panel__note",
            text: "Merge moves every episode here into another series. Split moves only the selected episodes into a new series and clears their provider match so they stay separate.",
          }),
          el("div", { class: "v6-curate" },
            field("Merge target title", mergeTitleInput),
            field("Merge target category", mergeCategorySelect)
          ),
          el("div", { class: "v6-inline" }, mergeButton),
          el("details", { class: "v6-sd-details" },
            el("summary", { class: "v6-sd-details__summary", text: "Split selected episodes" }),
            el("div", { class: "v6-sd-details__body" },
              splitList,
              el("div", { class: "v6-curate" },
                field("New series title", splitTitleInput),
                field("New series category", splitCategorySelect)
              ),
              el("div", { class: "v6-inline" }, splitButton)
            )
          )
        ),
        el("section", { class: "v6-tool v6-tool--wide" },
          el("h3", { class: "v6-tool__title", text: "Series tasks" }),
          el("p", {
            class: "v6-panel__note",
            text: "Enrich metadata or search subtitles for every episode in this series. These run as background tasks; cancel them from Downloads \u2192 Background tasks.",
          }),
          el("label", { class: "v6-toggle-row" },
            forceEnrichInput,
            el("span", { text: "Force re-enrich episodes that already have metadata" })
          ),
          el("div", { class: "v6-inline" }, enrichTaskButton, subtitleTaskButton)
        ),
        el("section", { class: "v6-tool v6-tool--wide" },
          el("h3", { class: "v6-tool__title", text: "Grouping & TorBox packs" }),
          el("p", {
            class: "v6-panel__note",
            text: "Override numbering or the series title for TorBox packs in this series. Saving re-consolidates the affected rows. Split pack sets a pack to off.",
          }),
          packsHost
        ),
        el("section", { class: "v6-tool v6-tool--wide" },
          el("h3", { class: "v6-tool__title", text: "Danger zone" }),
          el("p", {
            class: "v6-panel__note",
            text: "Remove grouping clears the series title and episode numbers only. It never deletes files.",
          }),
          el("div", { class: "v6-inline" }, removeGroupButton)
        )
      ),
      bulkNote
    );
    refreshPacks();
  }

  async function load(season, focusTab = false, forceRefresh = false) {
    const token = ++modalCtx.loadToken;
    if (modalCtx.pollTimer) {
      clearInterval(modalCtx.pollTimer);
      modalCtx.pollTimer = null;
    }
    const params = new URLSearchParams({ series_title: group.title, category: group.category });
    const canonicalKey = group.seriesKey
      || (group.items && group.items[0] ? group.items[0].series_key : "");
    if (canonicalKey) params.set("series_key", String(canonicalKey));
    if (modalCtx.numbering === "absolute") params.set("numbering", "absolute");
    // Older servers omit series_source_key; keep their original API behavior.
    if (group.sourceScoped && group.items[0] && group.items[0].id) params.set("anchor_id", String(group.items[0].id));
    if (season) params.set("season", String(season));
    if (forceRefresh) params.set("refresh", "1");
    try {
      const data = await api(`/api/series/episodes-status?${params.toString()}`);
      if (!modalCtx.alive || token !== modalCtx.loadToken) return;
      modalCtx.seriesData = data;
      if (data.series_key) group.seriesKey = data.series_key;
      const seasonList = Array.isArray(data.seasons) ? data.seasons : [];
      const activeSeasonNum = numericSeason(data.active_season);
      modalCtx.activeSeason = activeSeasonNum;
      modalCtx.activeItems = Array.isArray(data.items) ? data.items : [];
      const activeSeasonInfo = seasonList.find((s) => Number(s.season_number) === activeSeasonNum) || null;
      const officialTotal = Number(data.expected_total) || Number(data.official_episode_count) || 0;
      const presentCount = Array.isArray(data.present_episodes) ? data.present_episodes.length : (data.items || []).length;
      const missing = Array.isArray(data.missing_episodes) ? data.missing_episodes : [];
      const seasonComplete = Boolean(data.is_complete);
      const seasonTotalForBar = officialTotal || Math.max(presentCount, 1);

      const seasonBar = el("div", {
        class: "v6-sd-seasons", role: "group", "aria-label": "Select season",
      });
      const seasonButtons = [];
      seasonList.forEach((s) => {
        const sn = numericSeason(s.season_number);
        const isActive = sn === activeSeasonNum;
        const official = Number(s.episode_count) || 0;
        const presentHere = (data.items || []).length;
        const tabBtn = el("button", {
          class: "v6-sd-season" + (isActive ? " is-active" : ""),
          type: "button", "aria-pressed": isActive ? "true" : "false",
          dataset: { season: String(sn) },
          onclick: () => load(sn),
        },
          el("span", { class: "v6-sd-season__name", text: s.name || seasonLabel(sn) }),
          el("span", {
            class: "v6-sd-season__count",
            text: sn === 0
              ? (isActive ? `${numberLabel(presentHere)} specials` : "")
              : official ? `${numberLabel(official)} ep` : isActive ? `${numberLabel(presentHere)} ep` : "",
          })
        );
        seasonButtons.push({ sn, btn: tabBtn });
        seasonBar.append(tabBtn);
      });

      const numberingToggle = el("label", { class: "v6-toggle-row" },
        el("input", {
          type: "checkbox", checked: modalCtx.numbering === "absolute",
          "aria-label": "Use absolute episode numbering",
          onchange: (event) => {
            modalCtx.numbering = event.currentTarget.checked ? "absolute" : "season";
            load(activeSeasonNum);
          },
        }),
        el("span", { text: "Absolute numbering (ignore season mapping)" })
      );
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

      const hero = el("div", { class: "v6-sd-hero" },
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
              text: activeSeasonNum === 0
                ? (seasonComplete ? "Specials available" : "No specials in the Library")
                : seasonComplete ? "Season complete" : missing.length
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
      heroHost.replaceChildren(hero);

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
              class: "v6-btn v6-btn--sm", type: "button", text: "Details",
              title: "Open full episode details",
              onclick: () => openEpisodeDetails(ep),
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
      let localRefreshing = false;
      const seasonNumber = () => (
        season != null && String(season).trim() !== ""
          ? numericSeason(season)
          : numericSeason(data.active_season)
      );
      const refreshDownloads = async (options) => {
        const opts = options || {};
        if (!modalCtx.alive || localRefreshing || token !== modalCtx.loadToken) return;
        localRefreshing = true;
        if (!opts.silent) {
          statusHost.replaceChildren(el("p", { class: "v6-panel__note", text: "Loading download status..." }));
        }
        try {
          const currentSeason = seasonNumber();
          const query = new URLSearchParams({
            series_title: group.title,
            season: String(currentSeason),
          });
          const res = await api(`/api/series/download-status?${query.toString()}`);
          if (!modalCtx.alive || token !== modalCtx.loadToken) return;
          renderSeriesDownloads(ctx, statusHost, res);
          const imported = Array.isArray(res.newly_imported) ? res.newly_imported.length : 0;
          const seasonKey = String(currentSeason);
          const seen = Number(modalCtx.importedBySeason[seasonKey] || 0);
          if (imported > seen) {
            modalCtx.importedBySeason[seasonKey] = imported;
            toast("New episodes imported to Library; reloading the episode list.");
            load(currentSeason);
          }
        } catch (err) {
          if (!modalCtx.alive || token !== modalCtx.loadToken) return;
          if (!opts.silent) {
            statusHost.replaceChildren(el("p", { class: "v6-panel__note", text: err.message }));
          }
        } finally {
          localRefreshing = false;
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
                        season: numericSeason(data.active_season),
                        episodes: missing,
                        tmdb_id: data.tmdb_id || null,
                      }),
                      signal: controller.signal,
                    });
                    renderEpisodeResults(ctx, searchHost, res, group, numericSeason(data.active_season), refreshDownloads);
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
                      season: numericSeason(data.active_season),
                      missing_episodes: missing,
                      tmdb_id: data.tmdb_id || null,
                    }));
                    renderSeriesCacheResults(ctx, cacheHost, res, group, numericSeason(data.active_season), refreshDownloads);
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

      mountAll(episodesHost,
        seasonBar,
        seasonBar.children.length ? numberingToggle : null,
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
      overviewHost.replaceChildren(seriesOverviewPanel(ctx, group, data, openEpisodeDetails, refreshOfficialData));
      subtitlesHost.replaceChildren(buildSubtitlesPanel(data));
      renderPlaylistsPanel();
      if (typeof managePacksRefresher === "function") managePacksRefresher();
      if (focusTab) {
        const activeBtn = seasonBar.querySelector(".v6-sd-season.is-active");
        if (activeBtn) activeBtn.focus();
      }
      refreshDownloads();
      startDownloadPoll();
    } catch (err) {
      if (!modalCtx.alive || token !== modalCtx.loadToken) return;
      heroHost.replaceChildren();
      episodesHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
      overviewHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
      subtitlesHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
      playlistsHost.replaceChildren(el("p", { class: "v6-panel__empty", text: err.message }));
    }
  }

  buildManagePanel();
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
