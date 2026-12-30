"""Fase 12.1 (D5b): one canonical Discovery item/response shape.

The seven Discovery surfaces keep their legacy payloads but every row now also
carries `id`, `stable_id`, `source_key`, `source_kind`, `poster`,
`library_state`, and `capabilities` from `discovery_catalog.py`. These tests
pin the shape at the module level and at the endpoint level.
"""

import unittest
from unittest.mock import patch

import app as tbh
import discovery_catalog as catalog
import roxxy_module
import routes_adult
import routes_curated
import routes_discovery


class _FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


class PosterTests(unittest.TestCase):
    def test_key_order_matches_the_browser(self):
        item = {
            "poster": {"url": "https://cdn.example/a.jpg", "source": "tmdb"},
            "thumb": "https://cdn.example/b.jpg",
            "poster_url": "https://cdn.example/c.jpg",
        }
        self.assertEqual(
            catalog.poster_for(item),
            {"url": "https://cdn.example/a.jpg", "source": "tmdb", "status": "found"},
        )
        self.assertEqual(
            catalog.poster_for({"thumb": "https://x/thumb.jpg", "poster_url": "https://x/p.jpg"}),
            {"url": "https://x/thumb.jpg", "source": "page", "status": "found"},
        )

    def test_source_labels(self):
        self.assertEqual(catalog.poster_for({"tpdb": {"poster_url": "https://x/p.jpg"}})["source"], "tpdb")
        self.assertEqual(catalog.poster_for({"background_url": "https://x/b.jpg"})["source"], "page")
        self.assertEqual(
            catalog.poster_for({"poster_url": "https://image.tmdb.org/t/p/w342/a.jpg"})["source"],
            "tmdb",
        )
        self.assertEqual(
            catalog.poster_for({"poster_url": "https://s4.anilist.co/file/x.jpg"})["source"],
            "anilist",
        )

    def test_missing_and_pending_are_explicit(self):
        self.assertEqual(catalog.poster_for({"title": "Tanpa"})["status"], "missing")
        self.assertEqual(
            catalog.poster_for({"poster": {"status": "pending"}})["status"], "pending"
        )

    def test_non_http_values_are_ignored(self):
        self.assertEqual(catalog.poster_for({"thumb": "not-a-url", "poster_url": "https://x/p.jpg"})["url"], "https://x/p.jpg")


class CapabilityTests(unittest.TestCase):
    def test_indo_site_never_offers_torbox(self):
        item = {"source_kind": "indo_site", "page_url": "https://site/x", "webdl": "ok"}
        self.assertEqual(
            catalog.capabilities_for(item),
            {"torbox": False, "webdl": False, "stream": True, "nzb": False, "local": True},
        )

    def test_webdl_rows_mark_torbox_and_webdl(self):
        item = {"page_url": "https://provider/x", "webdl": "conditional"}
        caps = catalog.capabilities_for(item)
        self.assertTrue(caps["torbox"])
        self.assertTrue(caps["webdl"])
        self.assertTrue(caps["stream"])
        self.assertFalse(caps["nzb"])

    def test_torrent_and_usenet_rows(self):
        self.assertTrue(catalog.capabilities_for({"kind": "torrent", "page_url": "https://i/x"})["torbox"])
        self.assertTrue(catalog.capabilities_for({"kind": "usenet", "page_url": "https://i/x"})["nzb"])
        self.assertFalse(catalog.capabilities_for({"title": "x"})["torbox"])


class NormalizeItemTests(unittest.TestCase):
    def test_cli_keys_are_added_and_provider_keys_kept(self):
        raw = {
            "provider": "eporner",
            "provider_id": "abc123",
            "page_url": "https://www.eporner.com/video-abc123/",
            "thumb": "https://media.example/abc.jpg",
            "title": "Contoh",
            "duration_sec": 60,
            "source_kind": "api",
        }
        item = catalog.normalize_item(raw, source_key="eporner")
        self.assertEqual(item["id"], "eporner:abc123")
        self.assertEqual(item["stable_id"], "eporner:abc123")
        self.assertEqual(item["source_key"], "eporner")
        self.assertEqual(item["source_kind"], "api")
        self.assertEqual(item["poster"]["url"], "https://media.example/abc.jpg")
        self.assertEqual(item["library_state"], "unknown")
        # Provider fields survive untouched and are not duplicated in `raw`.
        self.assertNotIn("raw", item)
        self.assertEqual(item["provider_id"], "abc123")
        self.assertEqual(item["duration_sec"], 60)

    def test_existing_ids_are_not_recomposed(self):
        item = catalog.normalize_item(
            {"id": "tmdb:42", "title": "A", "category": "general_movie"},
            source_key="mainstream",
            source_kind="catalog",
        )
        self.assertEqual(item["id"], "tmdb:42")
        self.assertEqual(item["stable_id"], "tmdb:42")
        self.assertEqual(item["media_type"], "movie")

    def test_library_state_is_normalized(self):
        self.assertEqual(
            catalog.normalize_item({"in_library": True}, source_key="x")["library_state"],
            "in_library",
        )
        self.assertEqual(
            catalog.normalize_item({"was_in_library": True}, source_key="x")["library_state"],
            "was_in_library",
        )
        self.assertEqual(
            catalog.normalize_item({"library_state": "bogus"}, source_key="x")["library_state"],
            "unknown",
        )

    def test_normalize_items_supports_a_callable_source_key(self):
        rows = catalog.normalize_items(
            [{"provider": "a", "provider_id": "1"}, {"provider": "b", "provider_id": "2"}],
            source_key=lambda row: row["provider"],
        )
        self.assertEqual([row["id"] for row in rows], ["a:1", "b:2"])

    def test_media_type_is_derived_from_series_categories(self):
        item = catalog.normalize_item({"title": "A", "category": "anime"}, source_key="x")
        self.assertEqual(item["media_type"], "series")


class EnvelopeTests(unittest.TestCase):
    def test_response_has_every_canonical_key(self):
        payload = catalog.response([{"id": "x:1"}], page=2, has_more=True)
        for key in (
            "ok", "items", "page", "has_more", "providers",
            "warnings", "notices", "auto_add", "cache",
        ):
            with self.subTest(key=key):
                self.assertIn(key, payload)
        self.assertEqual(payload["page"], 2)
        self.assertEqual(payload["auto_add"], {"enabled": False, "category": "", "note": ""})

    def test_legacy_keys_are_preserved(self):
        payload = catalog.response([], results=[], count=0, category="general_movie")
        self.assertEqual(payload["category"], "general_movie")
        self.assertEqual(payload["results"], [])

    def test_failure_is_an_envelope(self):
        payload = catalog.failure("gagal")
        self.assertFalse(payload["ok"])
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["notices"], ["gagal"])
        self.assertEqual(payload["error"], "gagal")


class AdultFeedRouteTests(unittest.TestCase):
    def test_feed_rows_carry_id_poster_library_state(self):
        client = tbh.app.test_client()
        row = {
            "provider": "eporner",
            "provider_id": "abc123",
            "page_url": "https://www.eporner.com/video-abc123/",
            "thumb": "https://media.example/abc.jpg",
            "title": "Contoh",
            "source_kind": "api",
        }
        with patch("routes_adult.adult_disc.feed", return_value={
            "ok": True, "items": [row], "page": 1, "has_more": False,
            "providers": [], "warnings": [],
        }), patch("routes_adult.annotate_adult_library", side_effect=lambda rows: [
            {**item, "library_state": "in_library", "in_library": True} for item in rows
        ]):
            response = client.get("/api/adult/feed?provider=eporner")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        item = body["items"][0]
        self.assertEqual(item["id"], "eporner:abc123")
        self.assertEqual(item["poster"]["url"], "https://media.example/abc.jpg")
        self.assertEqual(item["library_state"], "in_library")
        self.assertTrue(item["capabilities"]["webdl"] is False)
        self.assertEqual(body["cache"]["hit"], False)


class FinderSearchRouteTests(unittest.TestCase):
    def test_finder_rows_are_normalized(self):
        client = tbh.app.test_client()
        row = {
            "provider": "xnxx",
            "provider_id": "xyz",
            "page_url": "https://www.xnxx.com/video-xyz/",
            "poster_url": "https://cdn.example/xyz.jpg",
            "title": "Contoh",
            "source_kind": "registry_site",
        }
        with patch("routes_adult.adult_site_search.search", return_value={
            "ok": True, "items": [row], "page": 1, "has_more": False,
        }), patch("routes_adult.annotate_adult_library", side_effect=lambda rows: [
            {**item, "library_state": "not_in_library"} for item in rows
        ]):
            response = client.get("/api/adult/finder/search?q=contoh")
        body = response.get_json()
        item = body["items"][0]
        self.assertEqual(item["id"], "xnxx:xyz")
        self.assertEqual(item["source_kind"], "registry_site")
        self.assertEqual(item["library_state"], "not_in_library")
        self.assertEqual(item["poster"]["status"], "found")


class ManualAvailabilityRouteTests(unittest.TestCase):
    def test_release_card_has_explicit_missing_poster(self):
        client = tbh.app.test_client()
        routes_adult._reset_manual_rate_limit()
        item = {"id": "manual-1", "title": "Contoh", "category": "jav"}
        payload = {
            "ok": True,
            "configured": True,
            "release": {
                "id": "manual-1",
                "title": "Contoh",
                "site": "",
                "poster_url": "",
            },
            "cache": {"ok": True, "checked": 0, "cached": 0},
            "torrents": {"cached": [], "uncached": [], "unknown": []},
            "nzb": [],
        }
        with patch("routes_adult.adult_availability.manual_release", return_value=item), \
                patch("routes_adult.db.get_settings", return_value={"torbox_api_key": "k"}), \
                patch("routes_adult.adult_availability.resolve_cached", return_value=payload):
            response = client.get("/api/adult/availability/search?q=contoh")
        body = response.get_json()
        release = body["release"]
        self.assertEqual(release["poster"]["status"], "missing")
        self.assertEqual(release["source_key"], "manual")
        self.assertEqual(release["id"], "manual-1")
        self.assertEqual(body["items"][0]["poster"]["status"], "missing")
        # The TorBox cache report the manual view renders is untouched.
        self.assertEqual(body["cache"], {"ok": True, "checked": 0, "cached": 0})


class DiscoverRouteTests(unittest.TestCase):
    def test_mainstream_results_are_normalized(self):
        client = tbh.app.test_client()
        routes_discovery._DISCOVER_CACHE.clear()
        fake_payload = {
            "results": [
                {
                    "id": 7,
                    "title": "Contoh",
                    "release_date": "2020-01-01",
                    "poster_path": "/p.jpg",
                    "vote_average": 7.5,
                }
            ],
            "total_pages": 1,
        }
        with patch("routes_discovery.db.get_settings", return_value={"tmdb_api_key": "k"}), \
                patch("routes_discovery.reference_discovery.search_catalog", return_value={"ok": True, "status": "ok", "items": [{"id": "rt:7", "title": "Contoh Film", "year": 2021, "category": "general_movie", "poster_url": "https://example.com/p.jpg"}]}):
            response = client.post("/api/discover?category=general_movie&query=contoh&limit=1")
        body = response.get_json()
        item = body["results"][0]
        self.assertEqual(item["id"], "rt:7")
        self.assertEqual(item["source_key"], "mainstream")
        self.assertEqual(item["source_kind"], "catalog")
        self.assertEqual(item["poster"]["status"], "found")
        self.assertEqual(item["poster"]["status"], "found")
        self.assertEqual(body["items"], body["results"])
        self.assertEqual(body["cache"]["hit"], False)

    def test_cache_hit_returns_the_same_shape(self):
        client = tbh.app.test_client()
        routes_discovery._DISCOVER_CACHE.clear()
        fake_payload = {"results": [{"id": 8, "title": "A", "release_date": "2021-01-01"}], "total_pages": 1}
        with patch("routes_discovery.db.get_settings", return_value={"tmdb_api_key": "k"}), \
                patch("routes_discovery.reference_discovery.search_catalog", return_value={"ok": True, "status": "ok", "items": [{"id": "rt:7", "title": "Contoh Film", "year": 2021, "category": "general_movie", "poster_url": "https://example.com/p.jpg"}]}):
            client.post("/api/discover?category=general_movie&query=cache&limit=1")
            response = client.post("/api/discover?category=general_movie&query=cache&limit=1")
        body = response.get_json()
        self.assertTrue(body["cache"]["hit"])
        self.assertEqual(body["items"][0]["poster"]["status"], "found")


class DiscoverLibraryStateTests(unittest.TestCase):
    """Fase 13 E2: `/api/discover` states the Library badge itself."""

    def setUp(self):
        routes_discovery._DISCOVER_CACHE.clear()

    def _library_row(self, title, category="general_movie", **extra):
        row = {
            "id": 1,
            "title": title,
            "file_name": f"{title}.mkv",
            "parent_name": "",
            "source_type": "local",
            "content_category": category,
            "has_metadata": 1,
            "has_subtitle": 0,
            "season_num": None,
            "episode_num": None,
            "code_id": "",
        }
        row.update(extra)
        return row

    def _index(self, rows=(), tombstones=()):
        index = roxxy_module._build_library_index(rows)
        index["tombstones"] = roxxy_module._build_library_index(tombstones)
        return index

    def _discover(self, library_index):
        client = tbh.app.test_client()
        fake_payload = {
            "results": [{"id": 7, "title": "Contoh Film", "release_date": "2021-01-01"}],
            "total_pages": 1,
        }
        with patch("routes_discovery.db.get_settings", return_value={"tmdb_api_key": "k"}), \
                patch("routes_discovery.reference_discovery.search_catalog", return_value={"ok": True, "status": "ok", "items": [{"id": "rt:7", "title": "Contoh Film", "year": 2021, "category": "general_movie", "poster_url": "https://example.com/p.jpg"}]}), \
                patch("roxxy_module._load_library_index", return_value=library_index):
            response = client.post("/api/discover?category=general_movie&query=contoh&limit=1")
        return response.get_json()

    def test_matching_row_marks_in_library(self):
        body = self._discover(self._index([self._library_row("Contoh Film")]))
        item = body["items"][0]
        self.assertEqual(item["library_state"], "in_library")
        self.assertTrue(item["in_library"])
        self.assertEqual(item["library_count"], 1)

    def test_tombstone_marks_was_in_library(self):
        body = self._discover(self._index(tombstones=[self._library_row(
            "Contoh Film", deleted_at="2026-12-01 10:00:00", delete_reason="user_delete",
        )]))
        item = body["items"][0]
        self.assertEqual(item["library_state"], "was_in_library")
        self.assertTrue(item["was_in_library"])
        self.assertFalse(item["in_library"])

    def test_unknown_title_is_not_in_library(self):
        item = self._discover(self._index())["items"][0]
        self.assertEqual(item["library_state"], "not_in_library")
        self.assertFalse(item["in_library"])

    def test_cache_hit_returns_the_annotated_state(self):
        body = self._discover(self._index([self._library_row("Contoh Film")]))
        self.assertFalse(body["cache"]["hit"])
        # A cache hit must not fall back to "unknown" or re-query the index.
        cached = self._discover(self._index())
        self.assertTrue(cached["cache"]["hit"])
        self.assertEqual(cached["items"][0]["library_state"], "in_library")


class CuratedRouteTests(unittest.TestCase):
    def test_curated_items_are_normalized(self):
        client = tbh.app.test_client()
        payload = {
            "ok": True,
            "items": [{
                "id": "film-1",
                "title": "Film",
                "thumb": "https://cdn.example/f.jpg",
                "category": "general_movie",
                "media_type": "movie",
            }],
            "providers": [],
            "warnings": [],
            "has_more": False,
            "result": {"page": 2, "has_more": False, "per_page": 24},
        }
        with patch("routes_curated.curated_films.feed_payload", return_value=payload), \
                patch("routes_curated.curated_films.sub_definition", return_value={"category": "general_movie"}), \
                patch("routes_curated.annotate_title_library", side_effect=lambda rows, category: [
                    {**row, "library_state": "not_in_library"} for row in rows
                ]):
            response = client.post("/api/curated/feeds/best_of_letterboxd")
        body = response.get_json()
        item = body["items"][0]
        self.assertEqual(item["source_key"], "curated:best_of_letterboxd")
        self.assertEqual(item["source_kind"], "curated")
        self.assertEqual(item["library_state"], "not_in_library")
        self.assertEqual(item["poster"]["url"], "https://cdn.example/f.jpg")
        self.assertEqual(body["page"], 2)


if __name__ == "__main__":
    unittest.main()
