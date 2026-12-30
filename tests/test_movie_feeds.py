"""Tests for the curated mainstream movie feed and its search engine.

The feed is *not* the adult catalogue: it parses Rotten Tomatoes' editorial
countdown, enriches each title with TMDB metadata (cover, synopsis, trailer) and
resolves download sources (TorBox cached, torrent uncached, NZB) only when the
user picks a movie.  Every test here stays offline by patching the session and
the provider helpers.
"""

import unittest
from unittest.mock import MagicMock, patch

import movie_feeds
import routes_movies


EDITORIAL_FIXTURE = """
<div id="countdown-index-1" class="block-countdown rkv-block">
  <span class="indicator">#12</span>
  <a class="poster-wrapper" href="https://www.rottentomatoes.com/m/wild_things">
    <img class="article_poster" src="https://resizing.flixster.com/wild.jpg" />
  </a>
  <a class="meta-title" href="https://www.rottentomatoes.com/m/wild_things">Wild Things</a>
  <span class="meta-year">(1998)</span>
  <span class="tMeterScore">88%</span>
  <p><span class="title">Synopsis:</span> A plot with teeth.</p>
  <p><span class="title">Critics Consensus:</span> Deliciously trashy.</p>
  <p><span class="title">Starring:</span> <a>Neve Campbell</a>, <a>Matt Dillon</a></p>
  <p><span class="title">Directed By:</span> <a>John McNaughton</a></p>
</div>
"""

RT_SEARCH_FIXTURE = """
<search-page-media-row release-year="1998" tomatometer-score="88" data-qa="data-row">
  <a href="https://www.rottentomatoes.com/m/wild_things" data-qa="thumbnail-link">
    <img src="https://resizing.flixster.com/wild.jpg" />
  </a>
  <a href="https://www.rottentomatoes.com/m/wild_things" data-qa="info-name">Wild Things</a>
</search-page-media-row>
"""


def _editorial_row(**extra):
    row = {
        "title": "Wild Things",
        "year": 1998,
        "rt_url": "https://www.rottentomatoes.com/m/wild_things",
        "rt_slug": "wild_things",
        "poster": "https://resizing.flixster.com/wild.jpg",
        "tomato_score": 88,
        "overview": "A plot with teeth.",
        "consensus": "Deliciously trashy.",
        "cast": ["Neve Campbell"],
        "director": "John McNaughton",
        "rank": 1,
    }
    row.update(extra)
    return row


class EditorialParserTests(unittest.TestCase):
    def test_parses_countdown_block_fields(self):
        rows = movie_feeds._parse_editorial(EDITORIAL_FIXTURE)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["title"], "Wild Things")
        self.assertEqual(row["year"], 1998)
        self.assertEqual(row["tomato_score"], 88)
        self.assertEqual(row["rank"], 12)
        self.assertEqual(row["rt_slug"], "wild_things")
        self.assertEqual(row["director"], "John McNaughton")
        self.assertEqual(row["cast"][:2], ["Neve Campbell", "Matt Dillon"])
        self.assertEqual(row["overview"], "A plot with teeth")
        self.assertTrue(row["poster"].startswith("https://"))

    def test_page_without_countdown_blocks_is_empty(self):
        self.assertEqual(movie_feeds._parse_editorial("<html><body>nope</body></html>"), [])

    def test_rt_search_rows_are_server_rendered(self):
        rows = movie_feeds._parse_rt_search(RT_SEARCH_FIXTURE)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Wild Things")
        self.assertEqual(rows[0]["year"], 1998)
        self.assertEqual(rows[0]["tomato_score"], 88)
        self.assertEqual(rows[0]["sources"], ["rottentomatoes"])
        self.assertTrue(rows[0]["rt_url"].endswith("/m/wild_things"))


class FeedBuildTests(unittest.TestCase):
    def test_builds_display_rows_with_stable_ids(self):
        with patch.object(movie_feeds, "_fetch_editorial", return_value=[_editorial_row()]):
            first = movie_feeds.build_payload()
            second = movie_feeds.build_payload()
        self.assertTrue(first["ok"])
        self.assertEqual(first["items"][0]["media_type"], "movie")
        self.assertEqual(first["items"][0]["tomato_score"], 88)
        self.assertEqual(len(first["items"][0]["id"]), 24)
        self.assertEqual(first["items"][0]["id"], second["items"][0]["id"])
        self.assertFalse(first["needs_preferences"])

    def test_falls_back_to_curated_titles_with_a_warning(self):
        with patch.object(movie_feeds, "_fetch_editorial", return_value=[]):
            payload = movie_feeds.build_payload()
        self.assertEqual(payload["providers"][0]["status"], "fallback")
        self.assertEqual(payload["warnings"][0]["code"], "editorial_unavailable")
        self.assertEqual(len(payload["items"]), len(movie_feeds.FALLBACK_TITLES))
        self.assertTrue(payload["items"][0]["fallback"])

    def test_public_item_has_no_provider_internals(self):
        item = movie_feeds._prepare_row(_editorial_row())
        item["magnet"] = "magnet:?xt=urn:btih:secret"
        item["api_key"] = "secret"
        public = movie_feeds.public_item(item)
        self.assertNotIn("magnet", public)
        self.assertNotIn("api_key", public)
        self.assertEqual(public["poster_url"], public["thumb"])
        self.assertEqual(public["media_type"], "movie")

    def test_get_item_rebuilds_from_cache_and_rejects_unknown(self):
        with patch.object(movie_feeds, "_fetch_editorial", return_value=[_editorial_row()]):
            payload = movie_feeds.build_payload()
            item = movie_feeds.get_item(payload["items"][0]["id"])
            self.assertEqual(item["title"], "Wild Things")
            with self.assertRaises(movie_feeds.MovieFeedError) as ctx:
                movie_feeds.get_item("0" * 24)
        self.assertEqual(ctx.exception.status, 404)


class TmdbTests(unittest.TestCase):
    def test_trailer_prefers_official_youtube_trailer(self):
        videos = [
            {"site": "YouTube", "type": "Teaser", "key": "teaser", "name": "Teaser", "official": True},
            {"site": "YouTube", "type": "Trailer", "key": "trail", "name": "Main Trailer", "official": True},
            {"site": "Vimeo", "type": "Trailer", "key": "vimeo"},
        ]
        url, name = movie_feeds._tmdb_trailer(videos)
        self.assertEqual(url, "https://www.youtube.com/watch?v=trail")
        self.assertEqual(name, "Main Trailer")

    def test_tmdb_metadata_adds_detail_and_trailer(self):
        base = {
            "tmdb_id": 14412,
            "title": "Wild Things",
            "year": 1998,
            "release_date": "1998-03-20",
            "rating": 6.8,
            "runtime": 108,
            "genres": ["Thriller"],
            "plot": "A plot with teeth.",
            "studio": "Studio",
            "director": "John McNaughton",
            "actresses": ["Neve Campbell"],
            "poster_url": "https://image.tmdb.org/t/p/w500/wild.jpg",
        }
        response = MagicMock()
        response.status_code = 200
        response.json.return_value = {
            "videos": {"results": [
                {"site": "YouTube", "type": "Trailer", "key": "abc123", "name": "Trailer", "official": True}
            ]}
        }
        with patch.object(movie_feeds.meta_eng, "_fetch_tmdb_metadata", return_value=base), \
                patch.object(movie_feeds.meta_eng.HTTP_SESSION, "get", return_value=response):
            meta = movie_feeds._tmdb_metadata("Wild Things", 1998, "tmdb-key")
        self.assertEqual(meta["tmdb_id"], 14412)
        self.assertEqual(meta["trailer_url"], "https://www.youtube.com/watch?v=abc123")
        self.assertEqual(meta["page_url"], "https://www.themoviedb.org/movie/14412")


class SearchEngineTests(unittest.TestCase):
    def test_merge_combines_tmdb_and_rt_rows(self):
        tmdb_rows = [{
            "title": "Wild Things", "year": 1998, "tmdb_id": 14412,
            "poster_url": "https://image.tmdb.org/t/p/w342/wild.jpg",
            "overview": "A plot.", "rating": 6.8, "rt_url": "",
            "tomato_score": 0, "sources": ["tmdb"],
        }]
        rt_rows = [{
            "title": "Wild Things", "year": 1998, "tmdb_id": 0,
            "poster_url": "https://resizing.flixster.com/wild.jpg",
            "overview": "", "rating": 0.0,
            "rt_url": "https://www.rottentomatoes.com/m/wild_things",
            "tomato_score": 88, "sources": ["rottentomatoes"],
        }]
        merged = movie_feeds._merge_search(tmdb_rows, rt_rows)
        self.assertEqual(len(merged), 1)
        row = merged[0]
        self.assertEqual(sorted(row["sources"]), ["rottentomatoes", "tmdb"])
        self.assertEqual(row["tmdb_id"], 14412)
        self.assertEqual(row["tomato_score"], 88)
        self.assertTrue(row["rt_url"])

    def test_search_movies_reports_provider_status_without_a_key(self):
        with patch.object(movie_feeds, "_search_tmdb", return_value=[]) as tmdb, \
                patch.object(movie_feeds, "_search_rt", return_value=([], "ok")) as rt, \
                patch("discovery_reference_service.search_catalog", return_value={"items": [], "status": "ok"}):
            payload = movie_feeds.search_movies("wild things", "", limit=10)
        tmdb.assert_not_called()
        rt.assert_called_once()
        self.assertTrue(payload["ok"])
        statuses = {row["id"]: row["status"] for row in payload["providers"]}
        self.assertEqual(statuses["rottentomatoes"], "ok")
        self.assertNotIn("tmdb", statuses)

    def test_search_rejects_short_query(self):
        with self.assertRaises(movie_feeds.MovieFeedError) as ctx:
            movie_feeds.search_movies("a", "")
        self.assertEqual(ctx.exception.status, 400)


class ResolveTests(unittest.TestCase):
    def setUp(self):
        self.item = movie_feeds._prepare_row(_editorial_row())

    def test_without_keys_is_honest_and_still_links(self):
        with patch.object(movie_feeds, "_tmdb_metadata", return_value=None), \
                patch.object(movie_feeds.db, "get_settings", return_value={"tmdb_api_key": ""}):
            data = movie_feeds.resolve_item_sources(self.item, "")
        self.assertTrue(data["ok"])
        self.assertFalse(data["availability"]["configured"])
        self.assertEqual(data["metadata_status"]["tmdb"], "not_used")
        self.assertEqual(data["streams"], [])
        self.assertTrue(data["auto_add"]["enabled"])
        self.assertTrue(data["links"])
        self.assertNotIn("torbox_api_key", data)

    def test_buckets_cached_uncached_and_gates_nzb_for_free_plan(self):
        rows = [
            {"hash": "a" * 40, "magnet": "magnet:?xt=urn:btih:" + "a" * 40,
             "title": "Cached", "seeders": 9, "leechers": 1, "size": 1000, "source": "idx", "cached": True},
            {"hash": "b" * 40, "magnet": "magnet:?xt=urn:btih:" + "b" * 40,
             "title": "Fresh", "seeders": 5, "leechers": 2, "size": 2000, "source": "idx", "cached": False},
        ]
        with patch.object(movie_feeds, "_tmdb_metadata", return_value=None), \
                patch.object(movie_feeds.db, "get_settings", return_value={"tmdb_api_key": ""}), \
                patch.object(movie_feeds.torbox_api, "_get_torbox_user_info", return_value={"is_pro": False}), \
                patch.object(movie_feeds, "_torrent_sources",
                             return_value={"rows": rows, "cache_diag": {"ok": True}, "verified": True}), \
                patch.object(movie_feeds, "_nzb_sources",
                             side_effect=AssertionError("NZB must need Pro")):
            data = movie_feeds.resolve_item_sources(self.item, "torbox-key")
        availability = data["availability"]
        self.assertEqual(availability["counts"]["cached"], 1)
        self.assertEqual(availability["counts"]["uncached"], 1)
        self.assertEqual(availability["counts"]["nzb"], 0)
        self.assertTrue(any("Pro" in note for note in availability["notices"]))
        self.assertEqual(data["play_modes"], [])
        self.assertEqual(data["poster_url"], self.item["thumb"])

    def test_payload_always_carries_the_release_page_and_priority_legend(self):
        with patch.object(movie_feeds, "_tmdb_metadata", return_value=None), \
                patch.object(movie_feeds.db, "get_settings", return_value={"tmdb_api_key": ""}):
            data = movie_feeds.resolve_item_sources(self.item, "")
        self.assertEqual(data["release_page_url"], self.item["page_url"])
        self.assertEqual(data["release_page_label"], "Open release page")
        self.assertEqual(data["webdl"], "unsupported")
        self.assertFalse(data["webdl_supported"])
        availability = data["availability"]
        self.assertEqual(
            [row["id"] for row in availability["recommended_order"]],
            [
                "drunkenslug",
                "torbox_cached",
                "torrent_uncached",
                "nzb_other",
                "prowlarr",
                "ytdlp",
                "aria2c",
            ],
        )
        self.assertEqual(availability["nzb_groups"], {"drunkenslug": [], "nzb_other": []})
        self.assertEqual(availability["counts"]["drunkenslug"], 0)

    def test_drunkenslug_nzb_rows_use_their_own_count(self):
        rows = [
            {"indexer": "drunkenslug", "indexer_label": "DrunkenSlug",
             "nzb_item_id": "a" * 40, "title": "Hit", "size": 10, "published": ""},
            {"indexer": "nzbgeek", "indexer_label": "NZBGeek",
             "nzb_item_id": "b" * 40, "title": "Hit", "size": 10, "published": ""},
        ]
        with patch.object(movie_feeds, "_tmdb_metadata", return_value=None), \
                patch.object(movie_feeds.db, "get_settings", return_value={"tmdb_api_key": ""}), \
                patch.object(movie_feeds.torbox_api, "_get_torbox_user_info", return_value={"is_pro": True}), \
                patch.object(movie_feeds, "_torrent_sources",
                             return_value={"rows": [], "cache_diag": {"ok": True}, "verified": True}), \
                patch.object(movie_feeds, "_nzb_sources", return_value=rows):
            data = movie_feeds.resolve_item_sources(self.item, "torbox-key")
        availability = data["availability"]
        self.assertEqual(availability["counts"]["nzb"], 2)
        self.assertEqual(availability["counts"]["drunkenslug"], 1)
        self.assertEqual(availability["counts"]["nzb_other"], 1)
        order = {row["id"]: row for row in availability["recommended_order"]}
        self.assertEqual(order["drunkenslug"]["count"], 1)
        self.assertEqual(order["nzb_other"]["count"], 1)

    def test_search_sources_refetches_numeric_tmdb_id(self):
        detail = {
            "tmdb_id": 14412, "title": "Wild Things", "year": 1998,
            "poster_url": "https://image.tmdb.org/t/p/w500/wild.jpg",
            "overview": "A plot.", "page_url": "https://www.themoviedb.org/movie/14412",
            "trailer_url": "", "trailer_name": "",
        }
        resolved = {"ok": True, "title": "Wild Things", "metadata": detail}
        with patch.object(movie_feeds, "tmdb_metadata_by_id", return_value=detail) as lookup, \
                patch.object(movie_feeds, "resolve_item_sources", return_value=resolved) as resolver:
            payload = movie_feeds.resolve_search_sources(tmdb_id=14412, title="Wild Things", api_key="tb", tmdb_key="tmdb")
        lookup.assert_not_called()
        self.assertTrue(payload["ok"])
        self.assertEqual(resolver.call_args.args[0]["title"], "Wild Things")
        self.assertEqual(resolver.call_args.args[0]["provider_id"], "14412")

    def test_search_sources_requires_a_title_or_id(self):
        with self.assertRaises(movie_feeds.MovieFeedError) as ctx:
            movie_feeds.resolve_search_sources(tmdb_id=0, title="", tmdb_key="")
        self.assertEqual(ctx.exception.status, 400)


class RouteTests(unittest.TestCase):
    def setUp(self):
        routes_movies._reset_rate_limit()
        import app as app_module
        self.client = app_module.app.test_client()

    def test_search_route_uses_server_key_and_never_echoes_it(self):
        payload = {"ok": True, "results": [], "providers": [], "warnings": []}
        with patch.object(routes_movies.db, "get_settings",
                          return_value={"tmdb_api_key": "secret-tmdb"}), \
                patch.object(routes_movies.movie_feeds, "search_movies", return_value=payload) as searched:
            response = self.client.post("/api/movies/search?q=wild%20things")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("secret-tmdb", response.get_data(as_text=True))
        self.assertEqual(searched.call_args.args[1], "secret-tmdb")

    def test_search_route_rejects_bad_query(self):
        with patch.object(routes_movies.db, "get_settings", return_value={"tmdb_api_key": ""}), \
                patch.object(routes_movies.movie_feeds, "search_movies",
                             side_effect=movie_feeds.MovieFeedError("terlalu pendek", 400)):
            response = self.client.post("/api/movies/search?q=a")
        self.assertEqual(response.status_code, 400)

    def test_search_route_rate_limits(self):
        with patch.object(routes_movies, "_rate_allowed", return_value=False):
            response = self.client.post("/api/movies/search?q=wild")
        self.assertEqual(response.status_code, 429)

    def test_sources_route_posts_and_uses_server_credentials(self):
        payload = {"ok": True, "title": "Wild Things", "availability": {"ok": True}}
        with patch.object(routes_movies.db, "get_settings",
                          return_value={"torbox_api_key": "tb", "tmdb_api_key": "tmdb"}), \
                patch.object(routes_movies.movie_feeds, "resolve_search_sources",
                             return_value=payload) as resolver:
            response = self.client.post(
                "/api/movies/search/sources",
                json={"tmdb_id": 14412, "title": "Wild Things", "year": 1998},
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("tb", response.get_data(as_text=True))
        kwargs = resolver.call_args.kwargs
        self.assertEqual(kwargs["api_key"], "tb")
        self.assertEqual(kwargs["tmdb_key"], "tmdb")


if __name__ == "__main__":
    unittest.main()
