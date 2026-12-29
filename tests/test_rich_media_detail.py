"""Rich detail card for general_movie / tv_show.

Covers the server-side pieces that feed the v6 detail modal: TMDb cast with
portraits, age certification, trailer key, the additive database columns, and
the guarded cast-photo proxy route.
"""

import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import app as tbh
import database_manager as db
import metadata_engine as meta
import routes_media


class FakeResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class TmdbRichFieldTests(unittest.TestCase):
    def test_trailer_prefers_official_trailer_over_teaser(self):
        videos = [
            {"site": "YouTube", "type": "Teaser", "key": "teaser12345", "name": "Teaser"},
            {"site": "YouTube", "type": "Trailer", "key": "trailer12345", "name": "Main Trailer", "official": True},
        ]
        key, name = meta._tmdb_trailer(videos)
        self.assertEqual(key, "trailer12345")
        self.assertEqual(name, "Main Trailer")

    def test_trailer_rejects_non_youtube_and_malformed_keys(self):
        self.assertEqual(meta._tmdb_trailer([{"site": "Vimeo", "type": "Trailer", "key": "abc123defg"}]), ("", ""))
        self.assertEqual(meta._tmdb_trailer([{"site": "YouTube", "type": "Trailer", "key": "bad key!"}]), ("", ""))

    def test_age_rating_prefers_us_certification(self):
        detail = {"release_dates": {"results": [
            {"iso_3166_1": "GB", "release_dates": [{"certification": "15"}]},
            {"iso_3166_1": "US", "release_dates": [{"certification": "R"}]},
        ]}}
        self.assertEqual(meta._tmdb_age_rating(detail, "movie"), "R")
        tv = {"content_ratings": {"results": [{"iso_3166_1": "US", "rating": "TV-MA"}]}}
        self.assertEqual(meta._tmdb_age_rating(tv, "tv"), "TV-MA")
        self.assertIsNone(meta._tmdb_age_rating({}, "movie"))

    def test_cast_rows_expose_profile_urls(self):
        rows = meta._tmdb_cast({"cast": [
            {"name": "Actor One", "character": "Hero", "profile_path": "/one.jpg"},
            {"name": "Actor Two"},
            {"name": ""},
        ]})
        self.assertEqual(rows[0]["name"], "Actor One")
        self.assertEqual(rows[0]["character"], "Hero")
        self.assertEqual(rows[0]["profile_url"], "https://image.tmdb.org/t/p/w185/one.jpg")
        self.assertEqual(rows[1]["profile_url"], "")
        self.assertEqual(len(rows), 2)

    @patch.object(meta.HTTP_SESSION, "get")
    def test_fetch_tmdb_metadata_returns_rich_fields(self, mock_get):
        def fake_get(url, params=None, **kwargs):
            if url.endswith("/search/movie"):
                return FakeResponse({"results": [{
                    "id": 42, "title": "Example Film", "release_date": "2024-05-01",
                    "poster_path": "/p.jpg", "genre_ids": [28], "original_language": "en",
                }]})
            if url.endswith("/movie/42"):
                self.assertEqual(
                    params["append_to_response"],
                    "credits,release_dates,videos,alternative_titles,translations",
                )
                self.assertEqual(params.get("language"), "en-US")
                return FakeResponse({
                    "id": 42, "title": "Example Film", "release_date": "2024-05-01",
                    "runtime": 110, "poster_path": "/p.jpg", "overview": "Plot.",
                    "genres": [{"id": 28, "name": "Action"}],
                    "production_companies": [],
                    "credits": {
                        "cast": [{"name": "Lead Actor", "character": "Hero", "profile_path": "/lead.jpg"}],
                        "crew": [{"name": "Dir", "job": "Director"}],
                    },
                    "release_dates": {"results": [
                        {"iso_3166_1": "US", "release_dates": [{"certification": "PG-13"}]},
                    ]},
                    "videos": {"results": [
                        {"site": "YouTube", "type": "Trailer", "key": "abc123xyz", "name": "Official Trailer"},
                    ]},
                    "vote_average": 7.8,
                })
            raise AssertionError(f"Unexpected URL: {url}")

        mock_get.side_effect = fake_get
        result = meta._fetch_tmdb_metadata("Example Film", "test-key", year=2024)
        self.assertEqual(result["cast"][0]["name"], "Lead Actor")
        self.assertEqual(result["age_rating"], "PG-13")
        self.assertEqual(result["trailer_key"], "abc123xyz")
        self.assertEqual(result["trailer_name"], "Official Trailer")
        self.assertEqual(result["rating"], 7.8)

    @patch.object(meta, "download_poster_image_result",
                  return_value={"local_poster_path": None, "poster_status": "missing", "poster_error": "No URL"})
    @patch.object(meta, "_fetch_tmdb_metadata")
    def test_enrich_keeps_rich_fields_for_movie_and_strips_them_for_anime(self, mock_tmdb, _poster):
        provider = {
            "title": "Example Film", "series_title": "Example Film", "year": 2024,
            "content_category": "general_movie", "has_metadata": 1, "metadata_source": "tmdb",
            "cast": [{"name": "Lead Actor", "character": "Hero", "profile_url": ""}],
            "age_rating": "R", "trailer_key": "abc123xyz", "trailer_name": "Trailer",
            "genres": ["Action"], "_lookup": {"provider": "tmdb", "status": "metadata_found"},
        }
        mock_tmdb.return_value = dict(provider)

        movie = meta.enrich_media_item({
            "unique_key": "film-1", "file_name": "Example.Film.2024.mkv",
            "title": "Example Film", "content_category": "general_movie",
        }, {"tmdb_api_key": "test-key"})
        self.assertEqual(movie["content_category"], "general_movie")
        self.assertEqual(movie["cast"][0]["name"], "Lead Actor")
        self.assertEqual(movie["age_rating"], "R")
        self.assertEqual(movie["trailer_key"], "abc123xyz")

        # Anime/donghua shelves keep their compact card: same provider payload
        # must not leak cast/age/trailer into that category.
        mock_tmdb.return_value = dict(provider, content_category="anime")
        anime = meta.enrich_media_item({
            "unique_key": "anime-1", "file_name": "Example.Film.S01E01.mkv",
            "title": "Example Film", "content_category": "anime",
        }, {"tmdb_api_key": "test-key"})
        self.assertEqual(anime["content_category"], "anime")
        for key in ("cast", "age_rating", "trailer_key", "trailer_name"):
            self.assertNotIn(key, anime)

    def test_category_guard_drops_rich_fields_for_non_mainstream_shelves(self):
        item = {
            "content_category": "jav", "classification_locked": 1,
            "is_adult": 1, "metadata_source": "tmdb",
        }
        enriched = {
            "title": "Film", "content_category": "general_movie",
            "cast": [{"name": "Lead Actor"}], "age_rating": "R",
            "trailer_key": "abc123xyz", "trailer_name": "Trailer",
        }
        guarded = meta.apply_enrichment_category_guard(item, enriched)
        self.assertEqual(guarded["content_category"], "jav")
        for key in ("cast", "age_rating", "trailer_key", "trailer_name"):
            self.assertNotIn(key, guarded)


class RichDetailSchemaTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_dir = db.DB_DIR
        self.old_db_path = db.DB_PATH
        db.DB_DIR = self.temp_dir.name
        db.DB_PATH = os.path.join(self.temp_dir.name, "rich.db")
        os.makedirs(db.DB_DIR, exist_ok=True)
        conn = sqlite3.connect(db.DB_PATH)
        conn.executescript(
            """
            CREATE TABLE media_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unique_key TEXT UNIQUE NOT NULL,
                file_name TEXT NOT NULL,
                title TEXT NOT NULL,
                content_category TEXT NOT NULL DEFAULT 'uncategorized',
                is_adult INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE schema_migrations (
                migration_id TEXT PRIMARY KEY,
                applied_at TEXT NOT NULL
            );
            INSERT INTO media_items (unique_key, file_name, title, created_at, updated_at)
            VALUES ('rich-1', 'Film.2024.mkv', 'Film', '2026-01-01', '2026-01-01');
            """
        )
        conn.commit()
        conn.close()

    def tearDown(self):
        db.DB_DIR = self.old_db_dir
        db.DB_PATH = self.old_db_path
        self.temp_dir.cleanup()

    def test_migration_is_additive_and_idempotent(self):
        db.migrate_rich_detail_schema()
        db.migrate_rich_detail_schema()
        with db.get_connection() as conn:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(media_items)").fetchall()}
            applied = conn.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?",
                (db.RICH_DETAIL_MIGRATION_ID,),
            ).fetchone()[0]
        for name in ("cast_json", "age_rating", "trailer_key", "trailer_name"):
            self.assertIn(name, cols)
        self.assertEqual(applied, 1)
        # Existing rows must be untouched: nullable columns stay NULL, not rewritten.
        with db.get_connection() as conn:
            raw = dict(conn.execute("SELECT * FROM media_items WHERE unique_key = 'rich-1'").fetchone())
        self.assertIsNone(raw.get("age_rating"))
        self.assertEqual(db._safe_json_loads(raw.get("cast_json"), []), [])


class CastPhotoRouteTests(unittest.TestCase):
    def test_cast_photo_rejects_non_tmdb_hosts(self):
        item = {"id": 7, "unique_key": "k", "content_category": "general_movie",
                "cast": [{"name": "Actor", "profile_url": "https://evil.example/a.jpg"}]}
        with patch.object(routes_media.db, "get_media_item", return_value=item):
            response = tbh.app.test_client().get("/api/media/7/cast-photo/0")
        self.assertEqual(response.status_code, 404)

    def test_cast_photo_rejects_out_of_range_index(self):
        item = {"id": 7, "unique_key": "k", "content_category": "general_movie",
                "cast": [{"name": "Actor", "profile_url": "https://image.tmdb.org/t/p/w185/a.jpg"}]}
        with patch.object(routes_media.db, "get_media_item", return_value=item):
            response = tbh.app.test_client().get("/api/media/7/cast-photo/5")
        self.assertEqual(response.status_code, 404)

    def test_cast_photo_serves_cached_file(self):
        item = {"id": 7, "unique_key": "k", "content_category": "general_movie",
                "cast": [{"name": "Actor", "profile_url": "https://image.tmdb.org/t/p/w185/a.jpg"}]}
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as handle:
            handle.write(b"\xff\xd8\xff" + b"0" * 2000)
            cached = handle.name
        try:
            with patch.object(routes_media.db, "get_media_item", return_value=item), \
                    patch.object(routes_media.meta_eng, "download_poster_image_result",
                                 return_value={"local_poster_path": cached, "poster_status": "found"}):
                response = tbh.app.test_client().get("/api/media/7/cast-photo/0")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/jpeg")
            response.close()
        finally:
            try:
                os.unlink(cached)
            except OSError:
                pass


if __name__ == "__main__":
    unittest.main()
