/* TorBox Media Hub - module: core/catalog.js (dipisah dari home.js) */
import { QUALITY_LABEL, QUALITY_TOKENS, SERIES_CATEGORIES, SUBTITLE_EXEMPT_CATEGORIES } from "./constants.js";
import { pct, truthyFlag } from "./format.js";
import { state } from "./state.js";
/* --------------------------- Series helpers ---------------------------- */

  function isSeriesCategory(cat) {
    return SERIES_CATEGORIES.has(cat);
  }

function isEpisodeItem(item) {
    return (
      isSeriesCategory(item.content_category) &&
      (Boolean(String(item.series_title || "").trim()) || item.episode_num != null)
    );
  }

function seriesKey(item) {
    return String(item.series_title || item.title || item.file_name || "").trim().toLowerCase();
  }

function videoQuality(item) {
    const name = `${item.file_name || ""} ${item.title || ""}`;
    for (const [re, value] of QUALITY_TOKENS) if (re.test(name)) return value;
    return 0;
  }

function qualityBucket(item) {
    const value = videoQuality(item);
    if (!value) return "unknown";
    if (value >= 2160) return "2160";
    if (value >= 1440) return "1440";
    if (value >= 1080) return "1080";
    if (value >= 720) return "720";
    return "sd";
  }

function qualityLabel(item) {
    return QUALITY_LABEL[videoQuality(item)] || "";
  }

function episodeOrder(a, b) {
    return (
      Number(a.season_num || 1) - Number(b.season_num || 1) ||
      Number(a.episode_num || 0) - Number(b.episode_num || 0) ||
      videoQuality(b) - videoQuality(a) ||
      (Number(b.file_size) || 0) - (Number(a.file_size) || 0)
    );
  }

function groupSeries(items) {
    const map = new Map();
    for (const item of items) {
      if (!isEpisodeItem(item)) continue;
      const key = seriesKey(item);
      if (!key) continue;

      let group = map.get(key);
      if (!group) {
        group = {
          kind: "series",
          key,
          title: String(item.series_title || item.title || item.file_name || "Tanpa Judul").trim(),
          category: item.content_category,
          items: [],
          seasons: new Set(),
          watched: 0,
          watchedCount: 0,
          total: 0,
          posterItem: null,
          year: null,
          rating: 0,
          rating_star: 0,
          plot: "",
          studio: "",
          updated_at: "",
          fileSize: 0,
        };
        map.set(key, group);
      }

      group.items.push(item);
      group.seasons.add(parseInt(item.season_num || 1, 10) || 1);
      if (Number(item.is_watched)) group.watchedCount += 1;
      if (!group.posterItem && item.has_poster) group.posterItem = item;
      if (!group.year && item.year) group.year = item.year;
      if (Number(item.rating) > Number(group.rating)) group.rating = Number(item.rating);
      if (Number(item.rating_star) > Number(group.rating_star)) group.rating_star = Number(item.rating_star);
      if (!group.plot && item.plot) group.plot = item.plot;
      if (!group.studio && item.studio) group.studio = item.studio;
      if (String(item.updated_at || "") > group.updated_at) group.updated_at = String(item.updated_at || "");
      group.fileSize += Number(item.file_size) || 0;
    }

    const groups = Array.from(map.values());
    for (const group of groups) {
      group.items.sort(episodeOrder);
      group.total = group.items.length;
      group.watched = group.watchedCount;
      group.posterItem = group.posterItem || group.items.find((it) => it.has_poster) || group.items[0] || null;
      group.nextEpisode = group.items.find((it) => !Number(it.is_watched)) || null;
    }
    return groups;
  }

function mixedEntries(items) {
    const groups = groupSeries(items);
    const grouped = new Set();
    for (const g of groups) for (const it of g.items) grouped.add(String(it.id));
    const singles = items.filter((it) => !grouped.has(String(it.id)));
    return [...groups, ...singles];
  }

function entryTitle(entry) {
    return entry.kind === "series" ? entry.title : entry.title || entry.file_name || "Tanpa Judul";
  }

function entryCategory(entry) {
    return entry.kind === "series" ? entry.category : entry.content_category;
  }

function entryStar(entry) {
    return Number(entry.rating_star || 0);
  }

function entryYear(entry) {
    if (entry.kind === "series") return entry.year || (entry.posterItem && entry.posterItem.year) || null;
    return entry.year || null;
  }

function entryUpdated(entry) {
    return String(entry.updated_at || "");
  }

function entrySize(entry) {
    return entry.kind === "series" ? Number(entry.fileSize) || 0 : Number(entry.file_size) || 0;
  }

function entryWatched(entry) {
    if (entry.kind !== "series") return truthyFlag(entry.is_watched);
    return entry.items.length > 0 && entry.items.every((it) => truthyFlag(it.is_watched));
  }

function entryIds(entry) {
    return entry.kind === "series" ? entry.items.map((it) => Number(it.id)) : [Number(entry.id)];
  }

function entrySeasonCount(entry) {
    if (entry.kind !== "series") return 0;
    return entry.seasons.size;
  }

function entryProgress(entry) {
    if (entry.kind !== "series") return truthyFlag(entry.is_watched) ? 100 : 0;
    return pct(entry.watchedCount, entry.total);
  }

function seasonNumbers(group) {
    return Array.from(group.seasons).sort((a, b) => a - b);
  }

function episodeLabel(num) {
    return num == null ? "EP" : `E${String(num).padStart(2, "0")}`;
  }

function posterUrl(item) {
    const id = item && typeof item === "object" ? item.id : item;
    const version = item && typeof item === "object" ? item.updated_at || "" : "";
    return version
      ? `/api/media/${id}/poster?v=${encodeURIComponent(version)}`
      : `/api/media/${id}/poster`;
  }

function provenanceLabel(source) {
    const key = String(source || "").trim().toLowerCase();
    const labels = {
      roxxy: "Roxxy manifest",
      tmdb: "TMDb",
      tvmaze: "TVMaze",
      anilist: "AniList",
      theporndb: "ThePornDB",
      adult_provider: "Adult provider",
      adult_nzb: "NZB Indexer",
      manual: "Manual",
      unmatched_adult_fallback: "Fallback adult",
    };
    return labels[key] || (key && key !== "none" ? key.replace(/[_-]+/g, " ") : "");
  }

function readItem(id) {
    return state.items.find((it) => Number(it.id) === Number(id)) || null;
  }

/* --------------------------- Filtering/sort --------------------------- */

  function itemMatchesSearch(item) {
    if (!state.q) return true;
    const idx = state.searchIndex.get(Number(item.id)) || "";
    return idx.includes(state.q);
  }

function passesFilters(item, skip) {
    if (!itemMatchesSearch(item)) return false;
    const f = state.filters;
    if (skip !== "cat" && f.cat !== "all" && item.content_category !== f.cat) return false;
    if (skip !== "scope") {
      const inPlaylist = truthyFlag(item.in_playlist);
      if (f.scope === "unassigned" && inPlaylist) return false;
      if (f.scope === "assigned" && !inPlaylist) return false;
    }
    if (f.source !== "all" && item.source_type !== f.source) return false;
    if (f.quality !== "all" && qualityBucket(item) !== f.quality) return false;
    if (f.watched === "watched" && !truthyFlag(item.is_watched)) return false;
    if (f.watched === "unwatched" && truthyFlag(item.is_watched)) return false;
    if (f.sub === "has" && !truthyFlag(item.has_subtitle)) return false;
    if (f.sub === "none" && truthyFlag(item.has_subtitle)) return false;
    if (f.sub === "missing_eligible" && (truthyFlag(item.has_subtitle) || SUBTITLE_EXEMPT_CATEGORIES.has(item.content_category || "uncategorized"))) return false;
    if (f.meta === "has" && !truthyFlag(item.has_metadata)) return false;
    if (f.meta === "none" && truthyFlag(item.has_metadata)) return false;
    if (skip !== "poster" && f.poster === "has" && !truthyFlag(item.has_poster)) return false;
    if (skip !== "poster" && f.poster === "missing" && truthyFlag(item.has_poster)) return false;
    const classification = String(item.classification_status || "");
    if (f.review === "needs_review" && classification !== "needs_review") return false;
    if (f.review === "classified" && classification !== "classified") return false;
    if (f.review === "manual" && classification !== "manually_classified") return false;
    if (f.review === "pending" && classification && classification !== "pending") return false;
    return true;
  }

function filteredItems() {
    return state.items.filter((it) => passesFilters(it));
  }

function sortEntries(entries, mode) {
    const list = entries.slice();
    const titleOf = (e) => entryTitle(e).toLowerCase();
    switch (mode) {
      case "oldest":
        return list.sort((a, b) => entryUpdated(a).localeCompare(entryUpdated(b)));
      case "title":
        return list.sort((a, b) => titleOf(a).localeCompare(titleOf(b), "id"));
      case "rating":
        return list.sort((a, b) => entryStar(b) - entryStar(a) || titleOf(a).localeCompare(titleOf(b), "id"));
      case "year":
        return list.sort((a, b) => (Number(entryYear(b)) || 0) - (Number(entryYear(a)) || 0));
      case "size":
        return list.sort((a, b) => entrySize(b) - entrySize(a));
      case "episodes":
        return list.sort((a, b) => {
          const ea = a.kind === "series" ? a.total : 1;
          const eb = b.kind === "series" ? b.total : 1;
          return eb - ea;
        });
      case "progress":
        return list.sort((a, b) => entryProgress(a) - entryProgress(b));
      case "newest":
      default:
        return list.sort((a, b) => entryUpdated(b).localeCompare(entryUpdated(a)));
    }
  }

function libraryEntries() {
    const entries = state.filters.grouped ? mixedEntries(filteredItems()) : filteredItems();
    return sortEntries(entries, state.filters.sort);
  }

function categoryCounts() {
    const counts = {};
    for (const item of state.items) {
      if (!passesFilters(item, "cat")) continue;
      const cat = item.content_category || "uncategorized";
      counts[cat] = (counts[cat] || 0) + 1;
    }
    return counts;
  }

function scopeCounts() {
    const counts = { all: 0, unassigned: 0, assigned: 0 };
    for (const item of state.items) {
      if (!passesFilters(item, "scope")) continue;
      counts.all += 1;
      if (truthyFlag(item.in_playlist)) counts.assigned += 1;
      else counts.unassigned += 1;
    }
    return counts;
  }

function seriesEntries() {
    const items = state.items.filter(
      (it) =>
        isSeriesCategory(it.content_category) &&
        isEpisodeItem(it) &&
        itemMatchesSearch(it) &&
        (state.seriesCat === "all" || it.content_category === state.seriesCat)
    );
    return sortEntries(groupSeries(items), state.seriesSort);
  }

function isDefaultFilters() {
    const f = state.filters;
    return (
      f.cat === "all" &&
      f.scope === "all" &&
      f.source === "all" &&
      f.quality === "all" &&
      f.watched === "all" &&
      f.sub === "all" &&
      f.meta === "all" &&
      f.poster === "all" &&
      f.review === "all" &&
      f.sort === "newest" &&
      f.grouped === true
    );
  }

/* ------------------------------ Cards --------------------------------- */

  function subtitleLanguagesForItem(item) {
    const source = Array.isArray(item && item.subtitle_languages)
      ? item.subtitle_languages
      : Array.isArray(item && item.subtitle_tracks)
        ? item.subtitle_tracks.map((track) => track && track.language)
        : [];
    const langs = new Set(source.map((lang) => String(lang || "").toLowerCase()).filter((lang) => lang === "en" || lang === "id"));
    if (!langs.size && item && truthyFlag(item.has_subtitle)) {
      const lang = String(item.subtitle_lang || "").toLowerCase();
      if (lang === "en" || lang === "id") langs.add(lang);
    }
    return ["en", "id"].filter((lang) => langs.has(lang));
  }

function subtitleBadgeText(itemOrEntry) {
    const entry = itemOrEntry || {};
    const items = entry.kind === "series" ? (entry.items || entry.episodes || []) : [entry];
    const langs = new Set();
    items.forEach((item) => subtitleLanguagesForItem(item).forEach((lang) => langs.add(lang)));
    const labels = ["en", "id"].filter((lang) => langs.has(lang)).map((lang) => lang === "en" ? "En" : "ID");
    return `Subs: ${labels.length ? labels.join(" | ") : "None"}`;
  }

function computedCounts() {
    let cloud = 0;
    let local = 0;
    let watched = 0;
    let sub = 0;
    let meta = 0;
    let poster = 0;
    let subEligible = 0;
    let subEligibleTotal = 0;
    for (const it of state.items) {
      if (it.source_type === "local") local += 1;
      else if (it.source_type === "cloud") cloud += 1;
      if (truthyFlag(it.is_watched)) watched += 1;
      if (truthyFlag(it.has_subtitle)) sub += 1;
      if (truthyFlag(it.has_metadata)) meta += 1;
      if (truthyFlag(it.has_poster)) poster += 1;
      if (!SUBTITLE_EXEMPT_CATEGORIES.has(it.content_category || "uncategorized")) {
        subEligibleTotal += 1;
        if (truthyFlag(it.has_subtitle)) subEligible += 1;
      }
    }
    return {
      total: state.items.length,
      cloud,
      local,
      watched,
      sub,
      meta,
      poster,
      subEligible,
      subEligibleTotal,
    };
  }
export { categoryCounts, computedCounts, entryCategory, entryIds, entryProgress, entrySeasonCount, entrySize, entryStar, entryTitle, entryUpdated, entryWatched, entryYear, episodeLabel, episodeOrder, filteredItems, groupSeries, isDefaultFilters, isEpisodeItem, isSeriesCategory, itemMatchesSearch, libraryEntries, mixedEntries, passesFilters, posterUrl, provenanceLabel, qualityBucket, qualityLabel, readItem, scopeCounts, seasonNumbers, seriesEntries, seriesKey, sortEntries, subtitleBadgeText, subtitleLanguagesForItem, videoQuality };