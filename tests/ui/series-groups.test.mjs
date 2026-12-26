/* Behaviour test for the pure Series grouping module.
 *
 * Run directly with:  node tests/ui/series-groups.test.mjs
 * The Python suite invokes this file and skips when Node is unavailable.
 */

import assert from "node:assert/strict";
import {
  ADULT_SERIES_CATEGORIES,
  groupSeriesItems,
} from "../../static/ui/core/series-groups.js";

const poster = (item) => (item.poster_url ? item.poster_url : "");

function episode(overrides) {
  return {
    id: 1,
    content_category: "tv_show",
    series_title: "Dark",
    season_num: 1,
    episode_num: 1,
    title: "Dark",
    episode_title: "",
    parent_name: "Dark S01 1080p",
    poster_url: "",
    ...overrides,
  };
}

// A series with a gap is reported as missing, and seasons are counted.
{
  const groups = groupSeriesItems([
    episode({ id: 1, episode_num: 1 }),
    episode({ id: 2, episode_num: 2 }),
    episode({ id: 3, episode_num: 1, season_num: 2 }),
  ], poster);
  assert.equal(groups.length, 1);
  const [dark] = groups;
  assert.equal(dark.total, 3);
  assert.equal(dark.seasonCount, 2);
  assert.equal(dark.episodeCount, 3);
  assert.equal(dark.missing, 0);

  const gapped = groupSeriesItems([
    episode({ id: 1, episode_num: 1 }),
    episode({ id: 2, episode_num: 4 }),
  ], poster)[0];
  assert.deepEqual(gapped.seasons.get(1).missing, [2, 3]);
  assert.equal(gapped.missing, 2);
}

// Adult site-rip packs with at least three numbered episodes are grouped and
// stay in their adult category; the Series view decides whether to gate them.
{
  const groups = groupSeriesItems([
    episode({
      id: 10, content_category: "english_adult", series_title: "Massage Czech",
      episode_num: 1, parent_name: "Massage Czech site rip",
    }),
    episode({
      id: 11, content_category: "english_adult", series_title: "Massage Czech",
      episode_num: 2, parent_name: "Massage Czech site rip",
    }),
    episode({
      id: 12, content_category: "english_adult", series_title: "Massage Czech",
      episode_num: 3, parent_name: "Massage Czech site rip",
    }),
  ], poster);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].category, "english_adult");
  assert.ok(ADULT_SERIES_CATEGORIES.has(groups[0].category));
  assert.ok(groups[0].aliases.has("massage czech site rip"));
}

// An adult row with a title but no episode number is a single film, not a
// series, and must not appear in the Series view.
{
  const groups = groupSeriesItems([
    episode({
      id: 13, content_category: "jav", series_title: "SDJS-390",
      episode_num: null, title: "SDJS-390", file_name: "SDJS-390.mp4",
    }),
  ], poster);
  assert.equal(groups.length, 0);
}

// Adult packs below the three-file threshold are excluded too.
{
  const groups = groupSeriesItems([
    episode({ id: 14, content_category: "english_adult", series_title: "Small Pack", episode_num: 1 }),
    episode({ id: 15, content_category: "english_adult", series_title: "Small Pack", episode_num: 2 }),
  ], poster);
  assert.equal(groups.length, 0);
}

// A split film that shares a title across 4 rows but has no episode numbers is
// not a series either.
{
  const groups = groupSeriesItems([
    episode({ id: 16, content_category: "english_adult", series_title: "Split Film", episode_num: null }),
    episode({ id: 17, content_category: "english_adult", series_title: "Split Film", episode_num: null }),
    episode({ id: 18, content_category: "english_adult", series_title: "Split Film", episode_num: null }),
    episode({ id: 19, content_category: "english_adult", series_title: "Split Film", episode_num: null }),
  ], poster);
  assert.equal(groups.length, 0);
}

// Once the repair pass numbers spelled-out episodes, the same adult pack clears
// the three-episode threshold and appears as one group.
{
  const groups = groupSeriesItems([
    episode({ id: 22, content_category: "jav", series_title: "Jenna Jameson's American Sex Star", episode_num: 1 }),
    episode({ id: 23, content_category: "jav", series_title: "Jenna Jameson's American Sex Star", episode_num: 2 }),
    episode({ id: 24, content_category: "jav", series_title: "Jenna Jameson's American Sex Star", episode_num: 3 }),
    episode({ id: 25, content_category: "jav", series_title: "Jenna Jameson's American Sex Star", episode_num: 4 }),
    episode({ id: 26, content_category: "jav", series_title: "Jenna Jameson's American Sex Star", episode_num: 3 }),
  ], poster);
  assert.equal(groups.length, 1);
  assert.equal(groups[0].total, 5);
  assert.equal(groups[0].episodeCount, 4);
  assert.equal(groups[0].missing, 0);
}

// Mainstream shows are not subject to the adult pack threshold.
{
  const groups = groupSeriesItems([
    episode({ id: 21, content_category: "tv_show", series_title: "One Episode Show", episode_num: 1 }),
  ], poster);
  assert.equal(groups.length, 1);
}

// Rows without a series title or episode number must not create a fake group.
{
  const groups = groupSeriesItems([
    episode({ id: 20, content_category: "general_movie", series_title: null, episode_num: null, title: "Some Movie" }),
  ], poster);
  assert.equal(groups.length, 0);
}

// Cover selection uses the first item that resolves a poster.
{
  const groups = groupSeriesItems([
    episode({ id: 30, episode_num: 1 }),
    episode({ id: 31, episode_num: 2, poster_url: "https://example.test/p.jpg" }),
  ], poster);
  assert.equal(groups[0].posterItem.id, 31);
}

// Groups are sorted by title.
{
  const groups = groupSeriesItems([
    episode({ id: 40, series_title: "Zeta", episode_num: 1 }),
    episode({ id: 41, series_title: "Alpha", episode_num: 1 }),
  ], poster);
  assert.deepEqual(groups.map((g) => g.title), ["Alpha", "Zeta"]);
}

console.log("series-groups behaviour tests passed");

// A title shared by adult and mainstream content must never merge their rows
// or allow the first row to determine the category of the other group.
{
  const items = [
    episode({ id: 101, series_title: "Shared title" }),
    ...[1, 2, 3].map((num) => episode({
      id: 110 + num, content_category: "english_adult",
      series_title: "Shared title", episode_num: num,
    })),
  ];
  for (const order of [items, [...items].reverse()]) {
    const groups = groupSeriesItems(order, poster);
    assert.equal(groups.length, 2);
    assert.deepEqual(groups.find((g) => g.category === "tv_show").items.map((i) => i.id), [101]);
    assert.equal(groups.find((g) => g.category === "english_adult").total, 3);
  }
}

// The same title in different mainstream categories stays separate. Matching
// on a bare title used to merge a TV show and an anime with a shared name.
{
  for (const order of [
    [
      episode({ id: 201, content_category: "tv_show", series_title: "Same Name" }),
      episode({ id: 202, content_category: "anime", series_title: "Same Name" }),
    ],
  ]) {
    const groups = groupSeriesItems(order, poster);
    assert.equal(groups.length, 2);
    assert.deepEqual(groups.map((g) => g.category).sort(), ["anime", "tv_show"]);
    for (const group of groups) {
      assert.equal(group.items.length, 1);
      assert.ok(group.seriesKey.startsWith(`${group.category}:title:`));
    }
  }
}

// Provider IDs are authoritative and category-scoped, so a provider retitle
// does not split a series and two categories cannot collide on one ID.
{
  const groups = groupSeriesItems([
    episode({ id: 211, content_category: "anime", series_title: "Old Name", anilist_id: 42 }),
    episode({ id: 212, content_category: "anime", series_title: "New Name", anilist_id: 42 }),
    episode({ id: 213, content_category: "tv_show", series_title: "New Name", tmdb_id: 42 }),
  ], poster);
  assert.equal(groups.length, 2);
  const anime = groups.find((g) => g.category === "anime");
  assert.equal(anime.total, 2);
  assert.equal(anime.seriesKey, "anime:anilist:42");
  assert.equal(groups.find((g) => g.category === "tv_show").seriesKey, "tv_show:tmdb:42");
}

// Season 0 is a separate Specials bucket: it is preserved (not coerced to
// season 1), never produces missing-episode entries, and is not counted as a
// regular season.
{
  const groups = groupSeriesItems([
    episode({ id: 221, season_num: 1, episode_num: 1 }),
    episode({ id: 222, season_num: 1, episode_num: 3 }),
    episode({ id: 223, season_num: 0, episode_num: 1, series_title: "Dark" }),
    episode({ id: 224, season_num: 0, episode_num: 2, series_title: "Dark" }),
  ], poster);
  assert.equal(groups.length, 1);
  const [dark] = groups;
  assert.deepEqual(dark.seasons.get(0).missing, []);
  assert.equal(dark.seasons.get(0).items.length, 2);
  assert.equal(dark.specialsCount, 2);
  assert.deepEqual(dark.seasons.get(1).missing, [2]);
  assert.equal(dark.missing, 1);
  assert.equal(dark.seasonCount, 1);
  assert.equal(dark.episodeCount, 3);
}

// Server-provided opaque source IDs keep same-title folder groups distinct.
{
  const rows = [];
  for (const source of ["one", "two"]) {
    for (let n = 1; n <= 3; n++) rows.push(episode({
      id: rows.length + 3000, content_category: "english_adult",
      series_title: "Same title", episode_num: n, series_source_key: source,
    }));
  }
  assert.deepEqual(groupSeriesItems(rows, poster).map((g) => g.total), [3, 3]);
}
