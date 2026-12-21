"""Tests for the local smart engine and its HTTP surface."""

import unittest
from unittest.mock import patch

import adult_catalog
import adult_indo_finder as finder
import app as tbh
import indo_sites
import routes_smart
import smart_engine


def media_row(media_id, title, **overrides):
    row = {
        "id": media_id,
        "title": title,
        "file_name": f"{title}.mp4",
        "content_category": "general_movie",
        "genres": [],
        "actresses": [],
        "studio": "",
        "is_watched": 0,
        "watch_position_sec": 0,
        "rating_star": 0,
        "rating": 0,
        "playlist_names": [],
        "year": 2020,
        "updated_at": f"2026-12-0{min(9, media_id)}T10:00:00",
    }
    row.update(overrides)
    return row


def adult_profile(**overrides):
    profile = smart_engine.build_profile(
        [
            media_row(
                1,
                "Alpha",
                content_category="english_adult",
                genres=["Anal", "Big Tits"],
                actresses=["Jane Doe"],
                studio="Brazzers",
                is_watched=1,
                rating_star=5,
                rating=8.5,
            )
        ]
    )
    profile.update(overrides)
    return profile


class ProfileTests(unittest.TestCase):
    def test_profile_tracks_categories_genres_studios_and_performers(self):
        profile = adult_profile()
        adult = profile["adult"]
        self.assertEqual(adult["count"], 1)
        self.assertEqual(adult["favorite_categories"][0]["name"], "english_adult")
        self.assertEqual(adult["favorite_genres"][0]["name"], "Anal")
        self.assertEqual(adult["favorite_studios"][0]["name"], "Brazzers")
        self.assertEqual(adult["favorite_performers"][0]["name"], "Jane Doe")

    def test_encoding_tags_never_become_taste_signals(self):
        profile = smart_engine.build_profile(
            [media_row(1, "Alpha", genres=["1080p", "x264", "Anal"])]
        )
        names = [row["name"] for row in profile["favorite_genres"]]
        self.assertEqual(names, ["Anal"])

    def test_search_intent_is_kept_and_matched_to_adult_context(self):
        profile = smart_engine.build_profile(
            [media_row(1, "Anal Scene", content_category="english_adult", genres=["Anal"])],
            searches=[
                {"keyword": "anal", "search_count": 4},
                {"keyword": "unrelated", "search_count": 2},
            ],
        )
        self.assertEqual(profile["keywords"][0]["name"], "anal")
        self.assertEqual(
            [row["name"] for row in profile["adult"]["keywords"]], ["anal"]
        )

    def test_adult_favorites_map_to_registry_sites(self):
        profile = adult_profile()
        favorites = smart_engine.adult_favorites(profile)
        self.assertTrue(favorites["has_signals"])
        self.assertEqual(favorites["sites"][0]["id"], "brazzers")
        plan = smart_engine.adult_preferences(profile)
        self.assertEqual(plan["studios"][0], "Brazzers")

    def test_registry_lookup_is_exact_before_substring(self):
        self.assertEqual(smart_engine.registry_site_for_studio("Brazzers")["id"], "brazzers")
        self.assertIsNone(smart_engine.registry_site_for_studio(""))


class RecommendationTests(unittest.TestCase):
    def setUp(self):
        self.profile = adult_profile()
        self.items = [
            media_row(
                1, "Alpha", content_category="english_adult", genres=["Anal"],
                actresses=["Jane Doe"], studio="Brazzers", is_watched=1,
                rating_star=5, rating=8.5,
            ),
            media_row(
                2, "Beta", content_category="english_adult", genres=["Anal"],
                actresses=["Jane Doe"], studio="Brazzers",
            ),
            media_row(
                3, "Gamma", content_category="english_adult", genres=["Big Tits"],
                actresses=["Other"], studio="Other",
            ),
            media_row(4, "Delta", content_category="general_movie", genres=["Action"]),
        ]

    def test_for_you_excludes_watched_items(self):
        rows = smart_engine.recommend_library(self.profile, self.items, limit=8)
        self.assertNotIn(1, [row["id"] for row in rows])
        self.assertTrue(rows)
        self.assertIn("smart_reason", rows[0])

    def test_episodic_items_keep_one_episode_per_series(self):
        items = [
            media_row(10, "Show A S01E01", content_category="tv_show", genres=["Drama"], series_title="Show A"),
            media_row(11, "Show A S01E02", content_category="tv_show", genres=["Drama"], series_title="Show A"),
            media_row(12, "Show B S01E01", content_category="tv_show", genres=["Drama"], series_title="Show B"),
        ]
        profile = smart_engine.build_profile(items)
        rows = smart_engine.recommend_library(profile, items, limit=8)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({row.get("series_title") for row in rows}), 2)

    def test_duplicate_title_and_year_are_deduped(self):
        items = [
            media_row(20, "DVMM-458 Scene", content_category="jav", genres=["Creampie"], year=2024),
            media_row(21, "DVMM-458 Scene", content_category="jav", genres=["Creampie"], year=2024),
            media_row(22, "Other JAV", content_category="jav", genres=["Creampie"], year=2023),
        ]
        profile = smart_engine.build_profile(items)
        rows = smart_engine.recommend_library(profile, items, limit=8)
        self.assertEqual([row["title"] for row in rows].count("DVMM-458 Scene"), 1)
        self.assertEqual(len(rows), 2)

    def test_genre_filter(self):
        rows = smart_engine.recommend_library(
            self.profile, self.items, genre="Big Tits", limit=8
        )
        self.assertEqual([row["title"] for row in rows], ["Gamma"])

    def test_home_payload_builds_explained_rails(self):
        payload = smart_engine.home_payload(self.profile, self.items, limit=6)
        ids = [rail["id"] for rail in payload["rails"]]
        self.assertEqual(ids[0], "for_you")
        self.assertIn("favourite_genre", ids)
        self.assertIn("favourite_studio", ids)
        for rail in payload["rails"]:
            self.assertTrue(rail["items"], rail["id"])
            self.assertTrue(rail["items"][0]["smart_reason"])

    def test_home_payload_has_a_fallback_message(self):
        empty = smart_engine.build_profile([])
        payload = smart_engine.home_payload(empty, [])
        self.assertEqual(payload["rails"], [])
        self.assertIn("not have enough signals", payload["message"])

    def test_rank_catalog_boosts_tags_performers_and_sites_but_keeps_order(self):
        rows = [
            {"id": "a", "title": "x", "tags": ["Anal"], "performers": ["Jane Doe"], "site": "Brazzers"},
            {"id": "b", "title": "y", "tags": ["Action"], "performers": ["Other"], "site": "Other"},
            {"id": "c", "title": "z", "tags": [], "performers": [], "site": ""},
        ]
        ranked = smart_engine.rank_catalog_items(rows, self.profile)
        self.assertEqual([row["id"] for row in ranked], ["a", "b", "c"])
        self.assertIn("Tag Anal", ranked[0]["smart_reason"])
        self.assertEqual(ranked[1]["smart_reason"], "")
        self.assertEqual(ranked[2]["smart_reason"], "")


class RelatedTests(unittest.TestCase):
    def test_related_items_match_genre_and_cast(self):
        seed = media_row(1, "Seed", genres=["Action"], actresses=["Jane Doe"], year=2020)
        items = [
            media_row(1, "Seed", genres=["Action"], actresses=["Jane Doe"]),
            media_row(2, "Genre", genres=["Action"], year=2021),
            media_row(3, "Cast", actresses=["Jane Doe"], year=2019),
            media_row(4, "Unrelated", genres=["Comedy"], year=2022),
        ]
        rows = smart_engine.related_items(seed, items, limit=8)
        self.assertEqual([row["title"] for row in rows], ["Cast", "Genre"])
        self.assertTrue(all(row["smart_reason"] for row in rows))

    def test_related_items_keep_one_episode_per_series(self):
        seed = media_row(
            1, "Seed S01E01", content_category="tv_show",
            genres=["Drama"], series_title="Seed Show", year=2020,
        )
        items = [
            seed,
            media_row(2, "Other S01E01", content_category="tv_show", genres=["Drama"], series_title="Other Show"),
            media_row(3, "Other S01E02", content_category="tv_show", genres=["Drama"], series_title="Other Show"),
            media_row(4, "Third S01E01", content_category="tv_show", genres=["Drama"], series_title="Third Show"),
        ]
        rows = smart_engine.related_items(seed, items, limit=8)
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({row.get("series_title") for row in rows}), 2)

    def test_related_items_forces_non_adult_scope(self):
        seed = media_row(1, "Seed", content_category="general_movie", genres=["Action"])
        items = [
            media_row(2, "Adult", content_category="english_adult", genres=["Action"]),
            media_row(3, "Movie", content_category="general_movie", genres=["Action"]),
        ]
        rows = smart_engine.related_items(seed, items)
        self.assertEqual([row["title"] for row in rows], ["Movie"])

    def test_catalog_plan_only_for_adult_rows(self):
        plan = smart_engine.catalog_related_plan(
            media_row(
                1, "Alpha", content_category="english_adult",
                genres=["Anal"], actresses=["Jane Doe"], studio="Brazzers",
            )
        )
        self.assertTrue(plan["enabled"])
        self.assertEqual(plan["site"]["id"], "brazzers")
        self.assertEqual([row["kind"] for row in plan["queries"]], ["tag", "performer"])
        self.assertFalse(
            smart_engine.catalog_related_plan(media_row(1, "Movie"))["enabled"]
        )


class RouteTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_profile_endpoint_exposes_affinity_and_registry_matches(self):
        with patch.object(smart_engine, "get_profile", return_value=adult_profile()):
            response = self.client.get("/api/smart/profile")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["has_adult_signals"])
        self.assertEqual(data["adult_favorites"]["sites"][0]["id"], "brazzers")
        self.assertEqual(data["favorite_performers"][0]["name"], "Jane Doe")

    def test_home_endpoint_wraps_rails_and_strips_stream_urls(self):
        items = [
            media_row(
                2, "Beta", content_category="english_adult", genres=["Anal"],
                actresses=["Jane Doe"], studio="Brazzers", stream_url="signed",
            )
        ]
        with patch.object(smart_engine, "get_profile", return_value=adult_profile()), patch.object(
            routes_smart.db, "query_media_items", return_value=items
        ):
            response = self.client.get("/api/smart/home?limit=6")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["rails"][0]["id"], "for_you")
        self.assertNotIn("stream_url", data["rails"][0]["items"][0])

    def test_media_related_returns_library_section(self):
        seed = media_row(1, "Seed", genres=["Action"], actresses=["Jane Doe"], year=2020)
        items = [
            media_row(2, "Genre", genres=["Action"], year=2021),
            media_row(3, "Unrelated", genres=["Comedy"], year=2022),
        ]
        with patch.object(routes_smart.db, "get_media_item", return_value=seed), patch.object(
            routes_smart.db, "query_media_items", return_value=items
        ), patch.object(
            smart_engine, "catalog_related_plan", side_effect=AssertionError("TPDB called")
        ):
            response = self.client.get("/api/media/1/related")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual([row["title"] for row in data["library"]], ["Genre"])
        self.assertNotIn("catalog", data)
        self.assertNotIn("stream_url", data["seed"])

    def test_media_related_404(self):
        with patch.object(routes_smart.db, "get_media_item", return_value=None):
            response = self.client.get("/api/media/999/related")
        self.assertEqual(response.status_code, 404)

    def test_catalog_search_smart_flag_reorders_items(self):
        rows = [
            {"id": "b", "title": "Other", "tags": ["Action"], "performers": [], "site": "Other"},
            {"id": "a", "title": "Match", "tags": ["Anal"], "performers": [], "site": "Brazzers"},
        ]
        with patch("routes_adult.adult_catalog.search", return_value={
            "ok": True, "configured": True, "items": list(rows), "has_more": False, "total": 2,
        }), patch.object(smart_engine, "get_profile", return_value=adult_profile()):
            response = self.client.get("/api/adult/catalog/search?q=anal&smart=1")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["smart_applied"])
        self.assertEqual(data["items"][0]["id"], "a")

    def test_catalog_search_without_signals_keeps_source_order(self):
        rows = [{"id": "b"}, {"id": "a"}]
        with patch("routes_adult.adult_catalog.search", return_value={
            "ok": True, "configured": True, "items": list(rows), "has_more": False, "total": 2,
        }), patch.object(smart_engine, "get_profile", return_value=smart_engine.build_profile([])):
            response = self.client.get("/api/adult/catalog/search?q=anal&smart=1")
        data = response.get_json()
        self.assertFalse(data["smart_applied"])
        self.assertEqual([row["id"] for row in data["items"]], ["b", "a"])

    def test_catalog_related_endpoint_delegates_safely(self):
        with patch("routes_adult.adult_catalog.related", return_value={
            "ok": True, "configured": True, "seed": {"id": "seed"}, "items": [],
        }) as related:
            response = self.client.get("/api/adult/catalog/release/1234abcd/related")
        self.assertEqual(response.status_code, 200)
        related.assert_called_once_with("1234abcd", limit=8)


class CatalogRelatedTests(unittest.TestCase):
    def test_related_uses_performer_and_tag_signals(self):
        seed = {
            "id": "seed-uuid",
            "title": "Seed",
            "tags": ["Anal"],
            "performers": ["Jane Doe"],
            "site": "Brazzers",
            "metadata_endpoint": "scenes",
        }
        other = {
            "id": "other-1", "title": "Other", "tags": ["Anal"],
            "performers": ["Jane Doe"], "site": "Brazzers", "rating": 8.0,
        }
        unrelated = {
            "id": "other-2", "title": "Nope", "tags": ["Comedy"],
            "performers": ["Someone"], "site": "Other",
        }

        def fake_search(query="", site_id="", content="all", per_page=24, order="recently_released"):
            if query == "Jane Doe":
                return {"items": [other, unrelated]}
            return {"items": [other]}

        with patch.object(adult_catalog, "detail", return_value={
            "ok": True, "configured": True, "item": seed,
        }), patch.object(adult_catalog, "search", side_effect=fake_search):
            payload = adult_catalog.related("seed-uuid")
        self.assertTrue(payload["ok"])
        self.assertEqual([row["id"] for row in payload["items"]], ["other-1"])
        self.assertIn("Pemain Jane Doe", payload["items"][0]["related_reason"])

    def test_related_degrades_when_not_configured(self):
        with patch.object(adult_catalog, "detail", return_value={
            "ok": True, "configured": False, "item": None, "message": "no key",
        }):
            payload = adult_catalog.related("seed-uuid")
        self.assertFalse(payload["configured"])
        self.assertEqual(payload["items"], [])


class IndoSmartSortTests(unittest.TestCase):
    def setUp(self):
        indo_sites.reset_state_for_tests()

    def _site_item(self, provider_id, title, tags, site_id="pornone"):
        return {
            "provider": site_id,
            "provider_id": provider_id,
            "page_url": f"https://{site_id}.com/video-{provider_id}/",
            "title": title,
            "tags": tags,
            "duration_sec": 100,
            "file_size": 1,
            "views": 1,
            "rating": 8.0,
            "site_label": "PornOne",
            "published": "",
            "source_kind": "indo_site",
            "webdl": "ok",
        }

    def _site_payload(self, items):
        return {
            "ok": True,
            "items": items,
            "page": 1,
            "sites": [{"id": "pornone", "label": "PornOne", "status": "ok", "count": len(items), "ms": 1}],
            "warnings": [],
            "has_more": False,
        }

    def test_indonesian_finder_smart_sort_uses_adult_profile(self):
        payload = self._site_payload([
            self._site_item("b", "Bokep Indo Biasa", ["indonesia"]),
            self._site_item("a", "Bokep Indo Anal", ["indonesia", "anal"]),
        ])
        with patch.object(indo_sites, "search", return_value=payload), patch.object(
            smart_engine, "get_profile", return_value=adult_profile()
        ):
            result = finder.find(sort="smart")
        self.assertTrue(result["smart_applied"])
        self.assertEqual([row["provider_id"] for row in result["items"]], ["a", "b"])

    def test_smart_sort_without_signals_falls_back_to_relevance(self):
        payload = self._site_payload([self._site_item("a", "Bokep Indo", [])])
        with patch.object(indo_sites, "search", return_value=payload), patch.object(
            smart_engine, "get_profile", return_value=smart_engine.build_profile([])
        ):
            result = finder.find(sort="smart")
        self.assertFalse(result["smart_applied"])
        self.assertIn("Not enough adult signals", result["smart_message"])


if __name__ == "__main__":
    unittest.main()