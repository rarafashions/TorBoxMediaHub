import assert from "node:assert/strict";
import {
  downloadRequest,
  torboxRequest,
} from "../../static/ui/core/discovery/download.js";

const poster = "https://cdn.example.test/poster.jpg";
const tracks = [{ language: "en", url: "https://cdn.example.test/en.srt" }];
const metadata = { name: "Fixture title", studio: "Fixture studio", _metadataSource: "fixture" };

const page = downloadRequest("webdl", {
  url: "https://host.example.test/title",
  title: "Fixture title",
  sourceKey: "adult_feed",
  metadata,
  posterUrl: poster,
  subtitles: tracks,
  seriesTitle: "Fixture series",
});
assert.equal(page.endpoint, "/api/download/submit");
assert.deepEqual(page.body, {
  kind: "webdl",
  url: "https://host.example.test/title",
  title: "Fixture title",
  source_key: "adult_feed",
  metadata,
  subtitles: tracks,
  series_title: "Fixture series",
  poster_url: poster,
});

const feedWebdl = downloadRequest("webdl", {
  sourceKey: "adult_feed",
  feedId: "best_all_time",
  itemId: "fixture-item-42",
  subtitles: tracks,
  expectedFilename: "Fixture.Video.mkv",
  seriesTitle: "Fixture series",
  season: 2,
  episode: 4,
});
assert.deepEqual(feedWebdl.body, {
  kind: "webdl",
  feed_id: "best_all_time",
  item_id: "fixture-item-42",
  source_key: "adult_feed",
  subtitles: tracks,
  expected_filename: "Fixture.Video.mkv",
  series_title: "Fixture series",
  season: 2,
  episode: 4,
});
assert.ok(!("url" in feedWebdl.body));
assert.ok(!("title" in feedWebdl.body));

const link = downloadRequest("webdl_link", {
  url: "https://indo.example.test/movie",
  title: "Indo fixture",
  category: "indo_movie",
  sourceKey: "indo_movie",
  metadata,
  posterUrl: poster,
  subtitles: tracks,
});
assert.equal(link.body.category, "indo");
assert.equal(link.body.source_key, "indo");
assert.equal(link.body.metadata, metadata);
assert.equal(link.body.poster_url, poster);
assert.deepEqual(link.body.subtitles, tracks);

const hoster = downloadRequest("webdl_hoster", {
  url: "https://host.example.test/direct",
  title: "Direct fixture",
  sourceKey: "adult_feed",
  category: "english_adult",
  metadata,
  posterUrl: poster,
  subtitles: tracks,
  seriesTitle: "Fixture series",
});
assert.equal(hoster.body.source_key, "adult_feed");
assert.equal(hoster.body.category, "english_adult");
assert.equal(hoster.body.metadata, metadata);
assert.equal(hoster.body.poster_url, poster);
assert.deepEqual(hoster.body.subtitles, tracks);

const torrent = torboxRequest({
  magnet: "magnet:?xt=urn:btih:fixture",
  category: "general_movie",
  sourceKey: "curated_feed",
  metadata,
  posterUrl: poster,
  subtitles: tracks,
  seriesTitle: "Fixture series",
});
assert.equal(torrent.body.source_key, "curated_feed");
assert.equal(torrent.body.metadata, metadata);
assert.equal(torrent.body.poster_url, poster);
assert.deepEqual(torrent.body.subtitles, tracks);
assert.equal(torrent.body.series_title, "Fixture series");

const legacyOptional = downloadRequest("webdl_link", { category: "indo" });
assert.equal(legacyOptional.body.category, "indo");
assert.ok(!("metadata" in legacyOptional.body));
assert.ok(!("poster_url" in legacyOptional.body));
assert.ok(!("subtitles" in legacyOptional.body));

console.log("PASS: WebDL, Indo link, hoster, torrent payload fields and indo_movie normalization");
