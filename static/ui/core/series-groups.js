/* Pure series-grouping rules shared by the Series view and behaviour tests.
 *
 * Keeping this free of DOM/network code lets a Node test exercise the real
 * grouping logic (categories, season gaps, aliases) instead of asserting that a
 * string exists in a view file.
 */

export const SERIES_VIEW_CATEGORIES = new Set([
  "tv_show", "anime", "donghua", "english_adult", "jav", "indo",
]);

export const ADULT_SERIES_CATEGORIES = new Set(["english_adult", "jav", "indo"]);

/* A single film that happens to carry a title in `series_title` (every adult
 * row and every JAV code does) must never appear as a one-episode "series".
 * Only real multi-file packs qualify, and the pack grouping in the database
 * already requires at least this many video files. */
export const MIN_ADULT_PACK_ITEMS = 3;

function normalizedSeriesTitle(item) {
  return String(item.series_title || item.title || item.file_name || "")
    .trim().toLowerCase().replace(/\s+/g, " ");
}

/**
 * Canonical category-scoped series identity.
 * Provider IDs win over titles so retitles and same-title anime/TV rows stay
 * separate; older payloads without `series_key` use the same fallback order.
 */
export function canonicalSeriesKey(item) {
  if (!item) return "";
  const category = String(item.content_category || "").trim().toLowerCase();
  if (!category) return "";
  const provided = String(item.series_key || "").trim();
  if (provided) return provided;
  const tmdb = String(item.tmdb_id ?? "").trim();
  if (/^\d+$/.test(tmdb)) return `${category}:tmdb:${Number(tmdb)}`;
  const anilist = String(item.anilist_id ?? "").trim();
  if (/^\d+$/.test(anilist)) return `${category}:anilist:${Number(anilist)}`;
  const title = normalizedSeriesTitle(item);
  return title ? `${category}:title:${title}` : "";
}

/** Group key including the opaque source scope for title-fallback rows. */
export function seriesGroupKey(item) {
  const base = canonicalSeriesKey(item);
  if (!base) return "";
  const source = String(item.series_source_key || "").trim();
  if (!source) return base;
  return base.includes(":title:") ? `${base}:${source}` : base;
}

function qualifiesForSeriesView(group) {
  if (!ADULT_SERIES_CATEGORIES.has(String(group.category || "").toLowerCase())) {
    return true;
  }
  const numbered = group.items.filter((item) => item.episode_num != null).length;
  return group.items.length >= MIN_ADULT_PACK_ITEMS && numbered >= MIN_ADULT_PACK_ITEMS;
}

/**
 * Group Library rows into series.
 *
 * @param {Array<object>} items media rows from bootstrap
 * @param {(item: object) => string} [posterUrl] cover resolver
 * @returns {Array<object>} groups sorted by title
 */
export function groupSeriesItems(items, posterUrl) {
  const cover = typeof posterUrl === "function" ? posterUrl : () => "";
  const map = new Map();
  for (const item of Array.isArray(items) ? items : []) {
    if (!SERIES_VIEW_CATEGORIES.has(item.content_category)) continue;
    if (!String(item.series_title || "").trim() && item.episode_num == null) continue;
    const key = normalizedSeriesTitle(item) || String(item.series_title || item.title || item.file_name || "").trim().toLowerCase();
    const groupKey = seriesGroupKey(item);
    if (!groupKey) continue;
    const isAdult = ADULT_SERIES_CATEGORIES.has(item.content_category);
    let group = map.get(groupKey);
    if (!group) {
      group = {
        key,
        seriesKey: canonicalSeriesKey(item),
        groupKey,
        title: String(item.series_title || item.title || item.file_name || "Untitled").trim(),
        category: item.content_category,
        sourceScoped: Boolean(item.series_source_key),
        items: [],
        seasons: new Map(),
        watched: 0,
        total: 0,
        missing: 0,
        seasonCount: 0,
        episodeCount: 0,
        posterItem: null,
        year: item.year || null,
        aliases: new Set(),
      };
      map.set(groupKey, group);
    }
    if (isAdult && item.series_source_key && !group.sourceScoped) group.sourceScoped = true;
    if (item.parent_name) group.aliases.add(String(item.parent_name).toLowerCase());
    group.items.push(item);
    group.total += 1;
    if (Number(item.is_watched || 0)) group.watched += 1;
    if (!group.posterItem && cover(item)) group.posterItem = item;
    if (!group.year && item.year) group.year = item.year;

    const rawSeason = item.season_num;
    const sn = rawSeason == null || String(rawSeason).trim() === "" ? 1 : Number(rawSeason);
    const safeSeason = Number.isFinite(sn) ? sn : 1;
    let season = group.seasons.get(safeSeason);
    if (!season) {
      season = { season: safeSeason, episodes: new Set(), items: [], watched: 0 };
      group.seasons.set(safeSeason, season);
    }
    season.items.push(item);
    const epNum = Number(item.episode_num);
    if (item.episode_num != null && Number.isFinite(epNum)) season.episodes.add(epNum);
    if (Number(item.is_watched || 0)) season.watched += 1;
  }

  for (const group of map.values()) {
    let missing = 0;
    let episodeCount = 0;
    let seasonCount = 0;
    for (const [seasonNumber, season] of group.seasons.entries()) {
      const nums = Array.from(season.episodes).sort((a, b) => a - b);
      if (seasonNumber === 0) {
        // Specials/OVA are a separate bucket and never count as missing
        // regular episodes.
        season.missing = [];
        season.total = season.items.length;
        continue;
      }
      const max = nums.length ? nums[nums.length - 1] : 0;
      const present = new Set(nums);
      season.missing = [];
      for (let ep = 1; ep <= max; ep++) {
        if (!present.has(ep)) season.missing.push(ep);
      }
      season.total = max;
      missing += season.missing.length;
      episodeCount += season.total;
      seasonCount += 1;
    }
    group.missing = missing;
    group.seasonCount = seasonCount;
    group.episodeCount = episodeCount;
    group.specialsCount = group.seasons.has(0)
      ? group.seasons.get(0).items.length
      : 0;
  }

  return Array.from(map.values())
    .filter(qualifiesForSeriesView)
    .sort((a, b) => a.title.localeCompare(b.title));
}

function seriesItemGroupKey(item) {
  if (!item || !SERIES_VIEW_CATEGORIES.has(item.content_category)) return "";
  if (!String(item.series_title || "").trim() && item.episode_num == null) return "";
  return seriesGroupKey(item);
}

/**
 * Collapse episodic/grouped series items into 1 representative card per series
 * while preserving the input list's order and non-series items.
 */
export function collapseSeriesRows(items, allItems, posterUrl) {
  const rows = Array.isArray(items) ? items : [];
  if (!rows.length) return [];
  const groups = groupSeriesItems(
    Array.isArray(allItems) && allItems.length ? allItems : rows,
    posterUrl,
  );
  if (!groups.length) return rows;
  const byId = new Map();
  const byKey = new Map();
  for (const group of groups) {
    byKey.set(group.groupKey, group);
    for (const member of group.items) {
      if (member && member.id != null) byId.set(Number(member.id), group);
    }
  }
  const seen = new Set();
  const out = [];
  for (const item of rows) {
    if (!item) continue;
    const group = (item.id != null && byId.get(Number(item.id))) || byKey.get(seriesItemGroupKey(item)) || null;
    if (!group) {
      out.push(item);
      continue;
    }
    if (seen.has(group)) continue;
    seen.add(group);
    const rep = group.posterItem || item;
    out.push({
      ...rep,
      id: item.id != null ? item.id : rep.id,
      watch_position_sec: item.watch_position_sec != null ? item.watch_position_sec : rep.watch_position_sec,
      watch_duration_sec: item.watch_duration_sec != null ? item.watch_duration_sec : rep.watch_duration_sec,
      season_num: item.season_num != null ? item.season_num : rep.season_num,
      episode_num: item.episode_num != null ? item.episode_num : rep.episode_num,
      _seriesGroup: group,
    });
  }
  return out;
}
