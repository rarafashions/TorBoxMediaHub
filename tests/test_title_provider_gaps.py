"""Regression coverage for the title/provider research gaps (PR-01..PR-08, JF-07)."""

import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import builtin_inspection
import database_manager as db
import metadata_engine as meta


class FakeResponse:
    def __init__(self, payload=None, status_code=200, text=""):
        self._payload = payload if payload is not None else {}
        self.status_code = status_code
        self.text = text

    def json(self):
        return self._payload


class TmdbLanguageAndAliasTests(unittest.TestCase):
    @patch.object(meta.HTTP_SESSION, "get")
    def test_language_param_and_aliases_are_used(self, mock_get):
        calls = []

        def fake_get(url, params=None, **kwargs):
            calls.append((url, dict(params or {})))
            if url.endswith("/search/movie"):
                return FakeResponse({"results": [{
                    "id": 99, "title": "Parasite", "original_title": "기생충",
                    "release_date": "2019-05-30", "poster_path": "/p.jpg",
                    "genre_ids": [18], "original_language": "ko",
                }]})
            if url.endswith("/search/tv"):
                return FakeResponse({"results": []})
            if url.endswith("/movie/99"):
                return FakeResponse({
                    "id": 99, "title": "Parasite", "original_title": "기생충",
                    "release_date": "2019-05-30", "poster_path": "/p.jpg",
                    "runtime": 132, "genres": [{"id": 18, "name": "Drama"}],
                    "production_companies": [], "credits": {"cast": [], "crew": []},
                    "overview": "Plot.",
                    "alternative_titles": {"titles": [
                        {"iso_3166_1": "US", "title": "Parasite"},
                        {"iso_3166_1": "ID", "title": "Parasit"},
                        {"iso_3166_1": "FR", "title": "Parasite (VOSTFR)"},
                    ]},
                    "translations": {"translations": [
                        {"iso_639_1": "id", "data": {"title": "Parasit"}},
                        {"iso_639_1": "es", "data": {"title": "Parásitos"}},
                    ]},
                })
            raise AssertionError(f"Unexpected URL: {url}")

        mock_get.side_effect = fake_get
        result = meta._fetch_tmdb_metadata("Parasite", "test-key", year=2019, language="id-ID")
        self.assertIsNotNone(result)
        search_params = next(p for u, p in calls if u.endswith("/search/movie"))
        detail_params = next(p for u, p in calls if u.endswith("/movie/99"))
        self.assertEqual(search_params.get("language"), "id-ID")
        self.assertEqual(detail_params.get("language"), "id-ID")
        self.assertIn("alternative_titles", detail_params.get("append_to_response", ""))
        self.assertIn("translations", detail_params.get("append_to_response", ""))
        self.assertEqual(result["aliases"], ["Parasit", "Parasite (VOSTFR)", "Parásitos"])

    @patch.object(meta.HTTP_SESSION, "get")
    def test_default_tmdb_language_remains_en_us(self, mock_get):
        calls = []

        def fake_get(url, params=None, **kwargs):
            calls.append(dict(params or {}))
            return FakeResponse({"results": []})

        mock_get.side_effect = fake_get
        self.assertIsNone(meta._fetch_tmdb_metadata("Nothing", "test-key"))
        self.assertTrue(calls)
        self.assertEqual(calls[0].get("language"), "en-US")

    @patch.object(meta, "download_poster_image_result", return_value={
        "local_poster_path": None, "poster_status": "missing", "poster_error": "No URL",
    })
    @patch.object(meta, "_fetch_tmdb_metadata", return_value=None)
    def test_enrich_passes_tmdb_language_setting(self, mock_tmdb, _poster):
        item = {
            "unique_key": "movie-language", "file_name": "Some Movie 2024.mkv",
            "content_category": "general_movie",
        }
        meta.enrich_media_item(item, {"tmdb_api_key": "test-key", "tmdb_language": "id-ID"})
        self.assertTrue(mock_tmdb.call_args_list)
        self.assertEqual(mock_tmdb.call_args.kwargs.get("language"), "id-ID")


class AnilistTitleFieldsTests(unittest.TestCase):
    @patch.object(meta.HTTP_SESSION, "post")
    def test_synonyms_user_preferred_format_and_status_are_requested(self, mock_post):
        def fake_post(url, json=None, headers=None, timeout=None):
            query = ((json or {}).get("query") or "")
            self.assertIn("synonyms", query)
            self.assertIn("userPreferred", query)
            self.assertIn("format", query)
            self.assertIn("status", query)
            return FakeResponse({"data": {"Media": {
                "id": 1, "countryOfOrigin": "JP", "episodes": 12,
                "title": {
                    "romaji": "Tenki no Ko", "english": "Weathering with You",
                    "native": "天気の子", "userPreferred": "Weathering With You",
                },
                "synonyms": ["Weathering With You", "Tenki no Ko Movie"],
                "format": "MOVIE", "status": "FINISHED",
                "seasonYear": 2019, "duration": 112, "description": "desc",
                "averageScore": 80, "genres": ["Drama"],
                "studios": {"nodes": [{"name": "CoMix Wave"}]},
                "coverImage": {"extraLarge": "https://cdn.example/tenki.jpg"},
            }}})

        mock_post.side_effect = fake_post
        result = meta._fetch_anilist_metadata("Weathering with You")
        self.assertIsNotNone(result)
        self.assertEqual(result["title"], "Weathering with You")
        self.assertIn("Tenki no Ko Movie", result["aliases"])
        self.assertNotIn("Weathering with You", result["aliases"])
        self.assertEqual(result["anilist_format"], "MOVIE")
        self.assertEqual(result["anilist_status"], "FINISHED")


class TvmazeOriginalTitleTests(unittest.TestCase):
    @patch.object(meta.HTTP_SESSION, "get")
    def test_tvmaze_does_not_duplicate_name_as_original_title(self, mock_get):
        mock_get.return_value = FakeResponse({
            "name": "Dark", "premiered": "2017-12-01", "language": "English",
            "genres": ["Drama"], "runtime": 60, "network": {"name": "Netflix"},
            "image": {"original": "https://cdn.example/dark.jpg"},
            "summary": "<p>Summary</p>", "rating": {"average": 8.8},
        })
        result = meta._fetch_tvmaze_fallback("Dark")
        self.assertIsNotNone(result)
        self.assertEqual(result["title"], "Dark")
        self.assertEqual(result["series_title"], "Dark")
        self.assertEqual(result["original_title"], "")


class ThePornDbSimilarityTests(unittest.TestCase):
    @patch.object(meta.HTTP_SESSION, "get")
    def test_best_matching_row_is_selected_and_original_title_is_empty(self, mock_get):
        matching = {
            "title": "Summer Fun Scene", "site": {"name": "ExampleSite"},
            "performers": [{"name": "Actor A"}], "tags": [{"name": "Tag"}],
            "date": "2024-06-01", "duration": 1800,
            "poster": "https://cdn.example/good.jpg", "rating": 7.5,
        }
        unrelated = {
            "title": "Completely Different Movie", "site": {"name": "OtherSite"},
            "performers": [], "tags": [], "date": "2020-01-01",
            "poster": "https://cdn.example/bad.jpg",
        }

        def fake_get(url, params=None, **kwargs):
            if url.endswith("/scenes"):
                return FakeResponse({"data": [unrelated, matching]})
            return FakeResponse({"data": []})

        mock_get.side_effect = fake_get
        diagnostics = []
        result = meta._fetch_tpdb_metadata("Summer Fun", "key", diagnostics=diagnostics)
        self.assertIsNotNone(result)
        self.assertEqual(result["title"], "Summer Fun Scene")
        self.assertEqual(result["poster_url"], "https://cdn.example/good.jpg")
        self.assertEqual(result["original_title"], "")
        self.assertTrue(any(d.get("status") == "matched" for d in diagnostics))

    @patch.object(meta.HTTP_SESSION, "get")
    def test_low_confidence_match_is_rejected(self, mock_get):
        def fake_get(url, params=None, **kwargs):
            if url.endswith("/scenes"):
                return FakeResponse({"data": [{
                    "title": "Completely Different Movie", "site": {"name": "OtherSite"},
                    "poster": "https://cdn.example/bad.jpg",
                }]})
            return FakeResponse({"data": []})

        mock_get.side_effect = fake_get
        diagnostics = []
        result = meta._fetch_tpdb_metadata("Summer Fun", "key", diagnostics=diagnostics)
        self.assertIsNone(result)
        self.assertTrue(any(d.get("status") == "low_confidence" for d in diagnostics))


class JavTitleNormalizationTests(unittest.TestCase):
    def test_javdatabase_h1_code_is_stripped_and_original_title_kept(self):
        html = (
            '<html><head><meta property="og:image" content="https://cdn.example/ssis.jpg"></head>'
            '<body><h1 class="entry-title">SSIS-001 Some Title</h1>'
            '<div>Release Date: 2024-02-03 Runtime: 120 min</div></body></html>'
        )
        with patch("javword_catalog_service.get_local_jav_metadata", return_value=None), \
                patch("javword_catalog_service.fetch_and_cache_javword_movie", return_value=None), \
                patch.object(meta.HTTP_SESSION, "get", return_value=FakeResponse(text=html)):
            result = meta._fetch_jav_metadata("SSIS-001")
        self.assertEqual(result["metadata_source"], "javdatabase")
        self.assertEqual(result["title"], "Some Title")
        self.assertEqual(result["series_title"], "Some Title")
        self.assertEqual(result["original_title"], "SSIS-001 Some Title")

    def test_javword_title_with_code_prefix_is_normalized(self):
        local = {
            "code_id": "MIDE-123", "title": "MIDE-123 Local Title",
            "series_title": "MIDE-123 Local Title", "original_title": "MIDE-123 Local Title",
            "poster_url": "https://cdn.example/mide.jpg", "content_category": "jav",
            "is_adult": 1, "has_metadata": 1, "metadata_source": "javword_local",
        }
        with patch("javword_catalog_service.get_local_jav_metadata", return_value=local):
            result = meta._fetch_jav_metadata("MIDE-123")
        self.assertEqual(result["title"], "Local Title")
        self.assertEqual(result["series_title"], "Local Title")
        self.assertEqual(result["original_title"], "MIDE-123 Local Title")


class NfoHintTests(unittest.TestCase):
    def test_parse_nfo_reads_episode_fields(self):
        parsed = builtin_inspection.parse_nfo_bytes(
            b"<episodedetails><title>Episode One</title><originaltitle>Pilot</originaltitle>"
            b"<showtitle>My Great Show</showtitle><season>2</season><episode>5</episode>"
            b"<sorttitle>Great Show, My</sorttitle><year>2024</year></episodedetails>"
        )
        self.assertEqual(parsed["status"], "complete")
        metadata = parsed["metadata"]
        self.assertEqual(metadata["showtitle"], "My Great Show")
        self.assertEqual(metadata["season"], "2")
        self.assertEqual(metadata["episode"], "5")
        self.assertEqual(metadata["sorttitle"], "Great Show, My")
        self.assertEqual(metadata["originaltitle"], "Pilot")

    @patch.object(meta, "download_poster_image_result", return_value={
        "local_poster_path": None, "poster_status": "missing", "poster_error": "No URL",
    })
    @patch.object(meta, "_fetch_tmdb_metadata", return_value=None)
    @patch("builtin_inspection.read_inventory")
    def test_enrich_uses_nfo_showtitle_and_numbering(self, mock_inventory, mock_tmdb, _poster):
        mock_inventory.return_value = {
            "metadata_sidecars": [{"parsed": {
                "title": "Episode One", "showtitle": "My Great Show",
                "season": "2", "episode": "5", "sorttitle": "Great Show, My",
            }}],
        }
        item = {
            "id": 7, "unique_key": "nfo-ep", "file_name": "mystery_ep.mkv",
            "content_category": "tv_show",
        }
        result = meta.enrich_media_item(item, {"tmdb_api_key": "test-key"})
        self.assertEqual(result["season_num"], 2)
        self.assertEqual(result["episode_num"], 5)
        self.assertEqual(result["series_title"], "My Great Show")
        queries = [call.args[0] for call in mock_tmdb.call_args_list]
        self.assertIn("My Great Show", queries)


class _TempDbTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_paths = {
            "DB_DIR": db.DB_DIR, "DB_PATH": db.DB_PATH, "BACKUP_DIR": db.BACKUP_DIR,
            "CACHE_DIR": db.CACHE_DIR, "PLAYLIST_DIR": db.PLAYLIST_DIR,
            "STATIC_DIR": db.STATIC_DIR,
        }
        db.DB_DIR = os.path.join(self.temp_dir.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "test.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.STATIC_DIR = os.path.join(self.temp_dir.name, "static")
        db.init_db()
        self.client = app_module.app.test_client()

    def tearDown(self):
        for name, value in self.old_paths.items():
            setattr(db, name, value)
        self.temp_dir.cleanup()

    def _insert_media(self, unique_key, **overrides):
        values = {
            "unique_key": unique_key,
            "file_name": overrides.get("file_name", f"{unique_key}.mkv"),
            "title": overrides.get("title", unique_key),
            "content_category": overrides.get("content_category", "tv_show"),
            "series_title": overrides.get("series_title", "Old Show"),
            "season_num": overrides.get("season_num", 1),
            "episode_num": overrides.get("episode_num", 1),
            "normalized_title": overrides.get("normalized_title", unique_key),
            "created_at": "2026-01-01T00:00:00",
            "updated_at": "2026-01-01T00:00:00",
        }
        if overrides.get("tmdb_id") is not None:
            values["tmdb_id"] = overrides["tmdb_id"]
        columns = ", ".join(values.keys())
        placeholders = ", ".join("?" for _ in values)
        with db.get_connection() as conn:
            cur = conn.execute(
                f"INSERT INTO media_items ({columns}) VALUES ({placeholders})",
                tuple(values.values()),
            )
            conn.commit()
            return int(cur.lastrowid)


class SeriesAliasPersistenceTests(_TempDbTestCase):
    def test_aliases_are_merged_into_series_meta_and_reused_for_search(self):
        media_id = self._insert_media(
            "alias-ep", series_title="Known Show", title="Known Show", episode_num=1,
        )
        key = db.series_identity_key("tv_show", "Known Show", None, None)
        enriched = {
            "title": "Known Show", "series_title": "Known Show",
            "content_category": "tv_show", "aliases": ["Alias One", "alias one"],
        }
        self.assertTrue(meta.persist_enrichment_aliases(enriched))
        self.assertEqual((db.get_series_meta("tv_show", key) or {}).get("aliases"), ["Alias One"])
        self.assertTrue(meta.persist_enrichment_aliases(dict(enriched, aliases=["Alias Two", "Alias One"])))
        self.assertEqual(
            (db.get_series_meta("tv_show", key) or {}).get("aliases"),
            ["Alias One", "Alias Two"],
        )
        item = db.get_media_item(media_id)
        with patch.object(meta, "download_poster_image_result", return_value={
            "local_poster_path": None, "poster_status": "missing", "poster_error": "No URL",
        }), patch.object(meta, "_fetch_tmdb_metadata", return_value=None) as mock_tmdb:
            meta.enrich_media_item(item, {"tmdb_api_key": "test-key"})
        queries = [call.args[0] for call in mock_tmdb.call_args_list]
        self.assertIn("Alias One", queries)


class SeriesRenameMetaTests(_TempDbTestCase):
    def _seed(self, **overrides):
        return [
            self._insert_media(f"old-{episode}", title=f"Original title {episode}", **overrides)
            for episode in range(1, 4)
        ]

    def _old_meta(self, series_key):
        return db.upsert_series_meta(
            "tv_show", series_key, display_title="Old Show", aliases=["Legacy Alias"],
            year=2020, poster_url="https://cdn.example/old.jpg",
        )

    def test_partial_rename_keeps_old_meta_and_creates_new_meta(self):
        ids = self._seed()
        old_key = db.series_identity_key("tv_show", "Old Show", None, None)
        new_key = db.series_identity_key("tv_show", "New Show", None, None)
        self._old_meta(old_key)

        original_update = db.update_media_series_title

        def partial_update(media_id, new_title):
            if int(media_id) == int(ids[0]):
                return original_update(media_id, new_title)
            return False

        with patch.object(db, "update_media_series_title", side_effect=partial_update):
            response = self.client.post("/api/series/manage", json={
                "action": "rename_series", "series_title": "Old Show",
                "category": "tv_show", "new_series_title": "New Show",
            })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["updated"], 1)
        self.assertEqual(payload["failed"], 2)
        self.assertEqual(payload["series"]["series_title"], "New Show")
        self.assertEqual(db.get_media_item(ids[0])["series_title"], "New Show")
        self.assertEqual(db.get_media_item(ids[1])["series_title"], "Old Show")
        self.assertIsNotNone(db.get_series_meta("tv_show", old_key))
        new_meta = db.get_series_meta("tv_show", new_key) or {}
        self.assertEqual(new_meta.get("display_title"), "New Show")
        self.assertIn("Old Show", new_meta.get("aliases") or [])
        self.assertEqual(new_meta.get("year"), 2020)

    def test_failed_rename_with_no_updated_rows_does_not_create_orphan_meta(self):
        ids = self._seed()
        old_key = db.series_identity_key("tv_show", "Old Show", None, None)
        new_key = db.series_identity_key("tv_show", "New Show", None, None)
        self._old_meta(old_key)
        with patch.object(db, "update_media_series_title", return_value=False):
            response = self.client.post("/api/series/manage", json={
                "action": "rename_series", "series_title": "Old Show",
                "category": "tv_show", "new_series_title": "New Show",
            })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["updated"], 0)
        self.assertEqual(payload["failed"], 3)
        self.assertEqual(payload["series"]["series_title"], "Old Show")
        self.assertEqual(payload["series"]["series_key"], old_key)
        self.assertIsNone(db.get_series_meta("tv_show", new_key))
        self.assertIsNotNone(db.get_series_meta("tv_show", old_key))
        for media_id in ids:
            self.assertEqual(db.get_media_item(media_id)["series_title"], "Old Show")

    def test_provider_key_rename_keeps_old_title_as_alias(self):
        ids = self._seed(tmdb_id=4321)
        key = db.series_identity_key("tv_show", "Old Show", 4321, None)
        self._old_meta(key)
        response = self.client.post("/api/series/manage", json={
            "action": "rename_series", "series_title": "Old Show",
            "category": "tv_show", "new_series_title": "New Show",
        })
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["updated"], 3)
        meta_row = db.get_series_meta("tv_show", key) or {}
        self.assertEqual(meta_row.get("display_title"), "New Show")
        self.assertIn("Old Show", meta_row.get("aliases") or [])
        self.assertEqual(db.get_media_item(ids[0])["series_title"], "New Show")


if __name__ == "__main__":
    unittest.main()
