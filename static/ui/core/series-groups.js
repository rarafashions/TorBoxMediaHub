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
    const key = String(item.series_title || item.title || item.file_name || "").trim().toLowerCase();
    if (!key) continue;
    // A shared title alone must never merge an adult Series with a
    // mainstream show; the first row otherwise determines the whole group's gate.
    const isAdult = ADULT_SERIES_CATEGORIES.has(item.content_category);
    const groupKey = (isAdult ? "adult:" : "mainstream:") + key + (isAdult && item.series_source_key ? ":" + item.series_source_key : "");
    let group = map.get(groupKey);
    if (!group) {
      group = {
        key,
        title: String(item.series_title || item.title || item.file_name || "Untitled").trim(),
        category: item.content_category,
        sourceScoped: Boolean(isAdult && item.series_source_key),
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
    if (item.parent_name) group.aliases.add(String(item.parent_name).toLowerCase());
    group.items.push(item);
    group.total += 1;
    if (Number(item.is_watched || 0)) group.watched += 1;
    if (!group.posterItem && cover(item)) group.posterItem = item;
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

  return Array.from(map.values())
    .filter(qualifiesForSeriesView)
    .sort((a, b) => a.title.localeCompare(b.title));
}
