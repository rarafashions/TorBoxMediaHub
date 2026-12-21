"""Tests for the curated Adults Media Finder Discovery Feeds."""

import unittest
from unittest.mock import patch

import adult_feeds
import app as app_module
import routes_adult


def _row(
    provider: str,
    provider_id: str,
    title: str,
    *,
    rating: float = 0.0,
    views: int = 0,
    published: str = "",
    page_url: str = "",
) -> dict:
    return {
        "provider": provider,
        "provider_id": provider_id,
        "page_url": page_url or f"https://{provider}.example/video/{provider_id}",
        "title": title,
        "thumb": f"https://cdn.example/{provider_id}.jpg",
        "duration_sec": 600,
        "views": views,
        "rating": rating,
        "published": published,
        "tags": ["tag"],
        "site_label": provider.title(),
        "webdl": "ok",
    }


def _feed_payload(items, **extra):
    payload = {
        "ok": True,
        "items": items,
        "providers": [{"id": "eporner", "label": "Eporner", "status": "ok", "count": len(items)}],
        "warnings": [],
        "has_more": False,
    }
    payload.update(extra)
    return payload


class FeedBuildTests(unittest.TestCase):
    def setUp(self):
        adult_feeds.clear_cache()

    def test_three_feeds_cover_the_requested_surface(self):
        ids = [row["id"] for row in adult_feeds.FEEDS]
        self.assertEqual(ids, ["best_all_time", "rt_sexiest_all_time", "for_you"])
        titles = [row["title"] for row in adult_feeds.FEEDS]
        self.assertIn("Best Porn Movies all the time", titles)
        self.assertIn("Sexiest Movies of all time", titles)
        self.assertIn("Adults Videos Based on preferences", titles)

    def test_best_all_time_ranks_rating_then_views(self):
        low = _row("eporner", "1", "Low", rating=6.1, views=90000)
        high = _row("eporner", "2", "High", rating=9.4, views=1200)
        tie = _row("eporner", "3", "Tie", rating=9.4, views=50000)
        with patch.object(adult_feeds.adult_disc, "feed", return_value=_feed_payload([low, high, tie])) as fetched:
            data = adult_feeds.build_feed("best_all_time")
        self.assertEqual([item["title"] for item in data["items"]], ["Tie", "High", "Low"])
        self.assertEqual(fetched.call_count, 1)
        self.assertEqual(fetched.call_args.kwargs["mode"], "top_rated")
        for item in data["items"]:
            self.assertEqual(len(item["id"]), 24)
            self.assertEqual(item["category"], "english_adult")

    def test_best_all_time_loads_more_pages(self):
        page1 = _feed_payload([_row("eporner", "1", "One")], has_more=True)
        page2 = _feed_payload([_row("eporner", "2", "Two")], has_more=True)
        with patch.object(adult_feeds.adult_disc, "feed", side_effect=[page1, page2]) as fetched:
            first = adult_feeds.feed_public_payload("best_all_time")
            second = adult_feeds.feed_public_payload("best_all_time", page=2)
        self.assertEqual([row["title"] for row in first["items"]], ["One"])
        self.assertEqual([row["title"] for row in second["items"]], ["Two"])
        self.assertTrue(first["has_more"])
        self.assertTrue(second["has_more"])
        self.assertEqual(fetched.call_args_list[0].kwargs["page"], 1)
        self.assertEqual(fetched.call_args_list[1].kwargs["page"], 2)

    def test_load_more_stops_at_last_page(self):
        last = _feed_payload([_row("eporner", "1", "Only")], has_more=False)
        with patch.object(adult_feeds.adult_disc, "feed", return_value=last):
            data = adult_feeds.feed_public_payload("best_all_time", page=1)
        self.assertFalse(data["has_more"])
        self.assertEqual(data["page"], 1)

    def test_get_item_resolves_items_from_later_pages(self):
        page1 = _feed_payload([_row("eporner", "1", "One")], has_more=True)
        page2 = _feed_payload([_row("eporner", "2", "Two")], has_more=True)
        with patch.object(adult_feeds.adult_disc, "feed", side_effect=[page1, page2]):
            adult_feeds.feed_public_payload("best_all_time")
            second = adult_feeds.feed_public_payload("best_all_time", page=2)
            item = adult_feeds.get_item("best_all_time", second["items"][0]["id"])
        self.assertEqual(item["title"], "Two")

    def test_sexiest_all_time_delegates_to_curated_movie_feed(self):
        payload = {
            "ok": True,
            "items": [{
                "id": "b" * 24,
                "feed": "rt_sexiest_all_time",
                "media_type": "movie",
                "title": "Wild Things",
                "year": 1998,
                "tomato_score": 88,
            }],
            "providers": [{"id": "rottentomatoes", "status": "ok", "count": 1}],
            "warnings": [],
            "has_more": False,
        }
        with patch.object(adult_feeds.movie_feeds, "build_payload", return_value=payload) as built, \
                patch.object(adult_feeds.adult_disc, "feed", side_effect=AssertionError("not the adult catalog")):
            data = adult_feeds.build_feed("rt_sexiest_all_time")
        built.assert_called_once_with()
        self.assertEqual(data["items"][0]["media_type"], "movie")
        self.assertEqual(data["items"][0]["tomato_score"], 88)
        self.assertEqual(data["providers"][0]["id"], "rottentomatoes")

    def test_legacy_sexiest_all_time_key_is_an_alias(self):
        """Old clients/bookmarks keep working, but the id is not advertised."""
        self.assertEqual(adult_feeds.FEED_ALIASES.get("sexiest_all_time"), "rt_sexiest_all_time")
        with patch.object(adult_feeds.movie_feeds, "build_payload", return_value={
            "ok": True, "items": [], "providers": [], "warnings": [], "has_more": False,
        }) as built:
            data = adult_feeds.build_feed("sexiest_all_time")
        built.assert_called_once_with()
        self.assertEqual(adult_feeds.feed_public(adult_feeds._definition("sexiest_all_time"))["id"], "rt_sexiest_all_time")
        self.assertEqual(data["cache_state"]["hit"], False)

    def test_public_payload_uses_definition_category_for_alias(self):
        items = [{
            "id": "c" * 24, "feed": "rt_sexiest_all_time", "provider": "rottentomatoes",
            "title": "Wild Things", "page_url": "https://example.test/movie",
        }]
        payload = {"ok": True, "items": items, "providers": [], "warnings": [], "has_more": False}
        with patch.object(adult_feeds.movie_feeds, "build_payload", return_value=payload), \
                patch.object(adult_feeds, "annotate_title_library", return_value=items) as annotate:
            adult_feeds.feed_public_payload("sexiest_all_time", force=True)
        annotate.assert_called_once_with(items, "general_movie")

    def test_rt_movie_feed_is_mainstream_and_other_feeds_are_adult(self):
        self.assertEqual(adult_feeds._definition("rt_sexiest_all_time")["category"], "general_movie")
        self.assertNotIn("category", adult_feeds._definition("best_all_time"))
        self.assertNotIn("category", adult_feeds._definition("for_you"))

    def test_for_you_requires_preferences(self):
        with patch.object(adult_feeds.smart_engine, "get_profile", return_value={}), \
                patch.object(adult_feeds.smart_engine, "adult_preferences", return_value=None), \
                patch.object(adult_feeds.adult_disc, "search", side_effect=AssertionError("must not search")):
            data = adult_feeds.build_feed("for_you")
        self.assertTrue(data["needs_preferences"])
        self.assertEqual(data["items"], [])
        self.assertIn("preference", data["message"].lower())

    def test_for_you_searches_top_preference_and_ranks(self):
        preferences = {
            "performers": ["Jane Doe"],
            "genres": ["creampie"],
            "studios": ["Site"],
            "keywords": ["amateur"],
        }
        rows = [_row("eporner", "7", "Jane Doe Scene")]

        def rank(items, profile):
            ranked = [dict(item, smart_score=1.0, smart_reason="Pemain Jane Doe") for item in items]
            return ranked

        with patch.object(adult_feeds.smart_engine, "get_profile", return_value={"adult": {"count": 3}}), \
                patch.object(adult_feeds.smart_engine, "adult_preferences", return_value=preferences), \
                patch.object(adult_feeds.smart_engine, "rank_catalog_items", side_effect=rank), \
                patch.object(adult_feeds.adult_disc, "search", return_value=_feed_payload(rows)) as searched:
            data = adult_feeds.build_feed("for_you")
        searched.assert_called_once_with(query="Jane Doe", provider_filter="all", page=1)
        self.assertFalse(data["needs_preferences"])
        self.assertEqual(data["items"][0]["smart_reason"], "Pemain Jane Doe")
        self.assertIn("Jane Doe", data["message"])
        # Ranked rows must still carry a stable feed id so the sources route can
        # re-derive them server-side.
        self.assertEqual(len(data["items"][0]["id"]), 24)
        self.assertEqual(data["items"][0]["feed"], "for_you")
        self.assertEqual(data["items"][0]["category"], "english_adult")

    def test_get_item_only_returns_items_from_the_built_feed(self):
        row = _row("eporner", "1", "Known")
        with patch.object(adult_feeds.adult_disc, "feed", return_value=_feed_payload([row])):
            data = adult_feeds.feed_public_payload("best_all_time")
            item = adult_feeds.get_item("best_all_time", data["items"][0]["id"])
            self.assertEqual(item["title"], "Known")
            with self.assertRaises(adult_feeds.FeedError) as ctx:
                adult_feeds.get_item("best_all_time", "0" * 24)
        self.assertEqual(ctx.exception.status, 404)

    def test_unknown_feed_is_rejected(self):
        with self.assertRaises(adult_feeds.FeedError) as ctx:
            adult_feeds.build_feed("missing")
        self.assertEqual(ctx.exception.status, 404)


class FeedResolveTests(unittest.TestCase):
    def setUp(self):
        adult_feeds.clear_cache()
        self.item = {
            "id": "a" * 24,
            "feed": "best_all_time",
            "provider": "eporner",
            "provider_id": "1",
            "page_url": "https://www.eporner.com/video-abc/example",
            "title": "Example Scene",
            "site_label": "Eporner",
            "thumb": "https://cdn.example/1.jpg",
            "webdl": "ok",
            "tags": [],
        }

    def test_resolve_merges_availability_and_direct_streams(self):
        availability = {
            "ok": True,
            "configured": True,
            "torrents": {"cached": [{"title": "cached"}], "uncached": [], "unknown": []},
            "nzb": [],
            "counts": {"cached": 1, "uncached": 0, "unknown": 0, "nzb": 0},
        }
        streams = {
            "ok": True,
            "streams": [{
                "name": "Eporner - HLS",
                "url": "https://cdn.example/master.m3u8",
                "route_hint": "yt_dlp_candidate",
            }],
            "warnings": [],
            "page_meta": {"title": "Example Scene"},
        }
        with patch.object(adult_feeds, "get_item", return_value=self.item), \
                patch.object(adult_feeds.adult_availability, "resolve_cached", return_value=availability) as resolver, \
                patch.object(adult_feeds.adult_streams, "streams_for", return_value=streams):
            data = adult_feeds.resolve_sources("best_all_time", self.item["id"], "torbox-key")
        self.assertTrue(data["ok"])
        self.assertEqual(data["original_url"], self.item["page_url"])
        self.assertEqual(data["streams"][0]["route_hint"], "yt_dlp_candidate")
        self.assertEqual(data["availability"]["counts"]["cached"], 1)
        self.assertTrue(data["auto_add"]["enabled"])
        self.assertEqual(data["play_modes"], ["web", "vlc", "mpv"])
        self.assertEqual(resolver.call_args.kwargs["scope"], "feed")

    def test_resolve_still_returns_streams_without_torbox_key(self):
        streams = {"ok": True, "streams": [{"url": "https://cdn.example/a.mp4"}], "warnings": []}
        with patch.object(adult_feeds, "get_item", return_value=self.item), \
                patch.object(adult_feeds.adult_availability, "resolve_cached", side_effect=AssertionError("no key")), \
                patch.object(adult_feeds.adult_streams, "streams_for", return_value=streams):
            data = adult_feeds.resolve_sources("best_all_time", self.item["id"], "")
        self.assertTrue(data["ok"])
        self.assertFalse(data["availability"]["configured"])
        self.assertIn("TorBox API Key", data["availability"]["error"])
        self.assertEqual(len(data["streams"]), 1)


class FeedRouteTests(unittest.TestCase):
    def setUp(self):
        adult_feeds.clear_cache()
        routes_adult._reset_local_source_rate_limit()
        self.client = app_module.app.test_client()

    def test_feed_catalog_route(self):
        with patch.object(routes_adult.adult_feeds, "feeds_payload", return_value={"ok": True, "feeds": []}):
            response = self.client.get("/api/adult/feeds")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["ok"])

    def test_feed_items_route(self):
        payload = {"ok": True, "feed": {"id": "best_all_time"}, "items": []}
        with patch.object(routes_adult.adult_feeds, "feed_public_payload", return_value=payload) as loaded:
            response = self.client.get("/api/adult/feeds/best_all_time?force=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(loaded.call_args.kwargs["force"], True)
        self.assertEqual(loaded.call_args.kwargs["page"], 1)

    def test_feed_items_route_forwards_page(self):
        payload = {"ok": True, "feed": {"id": "best_all_time"}, "items": [], "has_more": False, "page": 2}
        with patch.object(routes_adult.adult_feeds, "feed_public_payload", return_value=payload) as loaded:
            response = self.client.get("/api/adult/feeds/best_all_time?page=2")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(loaded.call_args.kwargs["page"], 2)

    def test_unknown_feed_returns_404(self):
        with patch.object(routes_adult.adult_feeds, "feed_public_payload",
                          side_effect=adult_feeds.FeedError("Feed tidak dikenal.", 404)):
            response = self.client.get("/api/adult/feeds/nope")
        self.assertEqual(response.status_code, 404)

    def test_sources_route_uses_server_key_and_never_echoes_it(self):
        payload = {
            "ok": True,
            "id": "a" * 24,
            "title": "Example",
            "original_url": "https://www.eporner.com/video-abc/example",
            "streams": [],
            "availability": {"ok": False, "error": "n/a"},
        }
        with patch.object(routes_adult.db, "get_settings", return_value={"torbox_api_key": "secret-key"}), \
                patch.object(routes_adult.adult_feeds, "resolve_sources", return_value=payload) as resolved:
            response = self.client.get(f"/api/adult/feeds/best_all_time/{'a' * 24}/sources")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("secret-key", response.get_data(as_text=True))
        self.assertEqual(resolved.call_args.args[2], "secret-key")

    def test_feed_webdl_route_derives_item_server_side(self):
        item = {
            "provider": "eporner",
            "provider_id": "abc",
            "title": "Example",
            "thumb": "https://cdn.example/1.jpg",
            "page_url": "https://www.eporner.com/video-abc/example",
        }
        with patch.object(routes_adult.adult_feeds, "get_item", return_value=item) as got, \
                patch.object(routes_adult, "_webdl_submit", create=True,
                             return_value=({"ok": True, "message": "Dikirim."}, 200)) as submitted:
            response = self.client.post(
                f"/api/adult/feeds/best_all_time/{'a' * 24}/webdl", json={}
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(got.call_args.args, ("best_all_time", "a" * 24))
        payload = submitted.call_args.args[0]
        self.assertEqual(payload["provider"], "eporner")
        self.assertEqual(payload["provider_id"], "abc")
        self.assertNotIn("url", payload)

    def test_feed_webdl_route_reports_unknown_item(self):
        with patch.object(routes_adult.adult_feeds, "get_item",
                          side_effect=adult_feeds.FeedError("Item feed tidak ditemukan.", 404)):
            response = self.client.post(
                f"/api/adult/feeds/best_all_time/{'a' * 24}/webdl", json={}
            )
        self.assertEqual(response.status_code, 404)

    def test_sources_route_rate_limits(self):
        with patch.object(routes_adult, "_local_source_rate_allowed", return_value=False), \
                patch.object(routes_adult.adult_feeds, "resolve_sources", side_effect=AssertionError("must not resolve")):
            response = self.client.get(f"/api/adult/feeds/best_all_time/{'a' * 24}/sources")
        self.assertEqual(response.status_code, 429)


if __name__ == "__main__":
    unittest.main()