import os
import importlib.util
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import database_manager as db
import metadata_engine as meta


class PosterDatabaseFixture(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_db_dir, self.old_db_path = db.DB_DIR, db.DB_PATH
        db.DB_DIR = self.temp_dir.name
        db.DB_PATH = os.path.join(self.temp_dir.name, "poster_test.db")
        conn = sqlite3.connect(db.DB_PATH)
        conn.row_factory = sqlite3.Row
        conn.executescript(
            """
            CREATE TABLE playlists (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                file_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE playlist_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                playlist_id INTEGER NOT NULL,
                media_id INTEGER NOT NULL,
                sort_order INTEGER DEFAULT 0,
                added_at TEXT NOT NULL
            );
            CREATE TABLE media_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unique_key TEXT UNIQUE NOT NULL,
                file_name TEXT NOT NULL,
                title TEXT NOT NULL,
                content_category TEXT NOT NULL DEFAULT 'uncategorized',
                is_adult INTEGER DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                poster_url TEXT,
                local_poster_path TEXT
            );
            INSERT INTO media_items (unique_key, file_name, title, created_at, updated_at)
            VALUES ('poster-key', 'Movie.2024.mkv', 'Movie', '2026-01-01', '2026-01-01');
            """
        )
        conn.commit()
        conn.close()
        db.migrate_classification_schema()
        db.migrate_poster_schema()
        self.valid_poster_path = os.path.join(self.temp_dir.name, "manual-valid.jpg")
        with open(self.valid_poster_path, "wb") as poster_file:
            poster_file.write(b"\xff\xd8\xff" + (b"x" * 3000))

    def tearDown(self):
        db.DB_DIR, db.DB_PATH = self.old_db_dir, self.old_db_path
        self.temp_dir.cleanup()

    def test_poster_migration_additive_and_idempotent(self):
        with db.get_connection() as conn:
            before = conn.execute("SELECT id, unique_key, content_category FROM media_items").fetchall()
            db.migrate_poster_schema(conn)
            db.migrate_poster_schema(conn)
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(media_items)")}
            after = conn.execute("SELECT id, unique_key, content_category FROM media_items").fetchall()
        self.assertTrue({"poster_status", "poster_checked_at", "poster_error", "poster_source", "poster_is_manual"}.issubset(columns))
        self.assertEqual([tuple(x) for x in before], [tuple(x) for x in after])

    def test_manual_poster_is_protected_from_automatic_update(self):
        self.assertTrue(db.update_media_poster_state(
            1, poster_url="https://images.example/manual.jpg", local_poster_path=self.valid_poster_path,
            status="manual", source="manual", is_manual=True, allow_manual_overwrite=True,
        ))
        db.update_media_poster_state(
            1, poster_url="https://images.example/automatic.jpg", local_poster_path="automatic.jpg",
            status="found", source="tmdb",
        )
        item = db.get_media_item(1)
        self.assertEqual(item["poster_url"], "https://images.example/manual.jpg")
        self.assertEqual(item["local_poster_path"], self.valid_poster_path)
        self.assertEqual(item["poster_status"], "manual")
        self.assertEqual(item["poster_is_manual"], 1)

    def test_manual_poster_load_error_does_not_clear_selection(self):
        db.update_media_poster_state(
            1, poster_url="https://images.example/manual.jpg", local_poster_path="manual.jpg",
            status="manual", source="manual", is_manual=True, allow_manual_overwrite=True,
        )
        db.update_media_poster_state(1, status="load_error", error="browser error", source="browser")
        item = db.get_media_item(1)
        self.assertEqual(item["poster_url"], "https://images.example/manual.jpg")
        self.assertEqual(item["poster_status"], "load_error")
        self.assertEqual(item["poster_is_manual"], 1)

    def test_clear_manual_poster_releases_lock(self):
        db.update_media_poster_state(
            1, poster_url="https://images.example/manual.jpg", local_poster_path="manual.jpg",
            status="manual", source="manual", is_manual=True, allow_manual_overwrite=True,
        )
        self.assertTrue(db.clear_manual_poster_selection(1))
        item = db.get_media_item(1)
        self.assertIsNone(item["poster_url"])
        self.assertEqual(item["poster_is_manual"], 0)
        self.assertEqual(item["poster_status"], "not_checked")

    def test_automatic_lookup_can_clear_stale_url(self):
        with db.get_connection() as conn:
            conn.execute("UPDATE media_items SET poster_url = ? WHERE id = 1", ("https://old.example/poster.jpg",))
        db.update_media_poster_state(1, poster_url=None, status="missing", replace_url=True)
        with db.get_connection() as conn:
            row = conn.execute("SELECT poster_url, poster_status FROM media_items WHERE id = 1").fetchone()
        self.assertIsNone(row["poster_url"])
        self.assertEqual(row["poster_status"], "missing")

    def test_built_in_cover_only_saves_when_existing_choice_is_empty(self):
        db.update_media_poster_state(1, poster_url="https://example.test/chosen.jpg", status="found", source="provider")
        self.assertFalse(db.update_media_poster_state(1, local_poster_path=self.valid_poster_path,
                                                    status="found", source="built_in", only_if_missing=True))
        with db.get_connection() as conn:
            row = conn.execute("SELECT poster_url,local_poster_path FROM media_items WHERE id=1").fetchone()
            self.assertEqual(row["poster_url"], "https://example.test/chosen.jpg")
            self.assertIsNone(row["local_poster_path"])
            conn.execute("UPDATE media_items SET poster_url=NULL WHERE id=1")
        self.assertTrue(db.update_media_poster_state(1, local_poster_path=self.valid_poster_path,
                                                   status="found", source="built_in", only_if_missing=True))
        self.assertFalse(db.update_media_poster_state(1, local_poster_path="different.jpg",
                                                    status="found", source="built_in", only_if_missing=True))
        self.assertEqual(db.get_media_item(1)["local_poster_path"], self.valid_poster_path)

    def test_shared_valid_cover_is_reported_found_without_replacing_choice(self):
        with db.get_connection() as conn:
            conn.execute("UPDATE media_items SET local_poster_path=?, poster_url=?, poster_status='not_checked' WHERE id=1", (self.valid_poster_path, "https://example.test/old.jpg"))
        self.assertFalse(db.update_media_poster_state(1, local_poster_path="new.jpg", status="found", source="provider", only_if_missing=True))
        with db.get_connection() as conn:
            row=conn.execute("SELECT local_poster_path,poster_url,poster_status FROM media_items WHERE id=1").fetchone()
        self.assertEqual(tuple(row),(self.valid_poster_path,"https://example.test/old.jpg","found"))

    def test_confirmed_cover_heals_stale_load_error_for_newer_cached_file(self):
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET local_poster_path=?, poster_url=?, poster_status='load_error', "
                "poster_error='Browser failed to render the cached poster.', poster_source='browser', "
                "poster_checked_at='2020-01-01T00:00:00' WHERE id=1",
                (self.valid_poster_path, "https://example.test/cover.webp"),
            )
        self.assertFalse(db.update_media_poster_state(
            1, local_poster_path=self.valid_poster_path, status="found",
            source="roxxy", only_if_missing=True, replace_unusable=True,
        ))
        item = db.get_media_item(1)
        self.assertEqual(item["poster_status"], "found")
        self.assertIsNone(item["poster_error"])
        self.assertEqual(item["poster_source"], "roxxy")
        self.assertEqual(item["local_poster_path"], self.valid_poster_path)
        self.assertEqual(item["poster_url"], "https://example.test/cover.webp")
        self.assertNotEqual(item["poster_checked_at"], "2020-01-01T00:00:00")

    def test_confirmed_cover_keeps_load_error_recorded_after_cached_file(self):
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET local_poster_path=?, poster_url=?, poster_status='load_error', "
                "poster_error='Browser failed to render the cached poster.', poster_source='browser', "
                "poster_checked_at='2999-01-01T00:00:00' WHERE id=1",
                (self.valid_poster_path, "https://example.test/cover.webp"),
            )
        self.assertFalse(db.update_media_poster_state(
            1, local_poster_path=self.valid_poster_path, status="found",
            source="roxxy", only_if_missing=True, replace_unusable=True,
        ))
        item = db.get_media_item(1)
        self.assertEqual(item["poster_status"], "load_error")
        self.assertEqual(item["poster_error"], "Browser failed to render the cached poster.")
        self.assertEqual(item["poster_source"], "browser")
        self.assertEqual(item["poster_checked_at"], "2999-01-01T00:00:00")

    def test_fresh_incoming_cover_heals_load_error_older_than_download(self):
        old_path = os.path.join(self.temp_dir.name, "old-cover.jpg")
        with open(old_path, "wb") as poster_file:
            poster_file.write(b"\xff\xd8\xff" + (b"x" * 3000))
        os.utime(old_path, (1577836800, 1577836800))
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET local_poster_path=?, poster_url=?, poster_status='load_error', "
                "poster_error='Browser failed to render the cached poster.', poster_source='browser', "
                "poster_checked_at='2021-01-01T00:00:00' WHERE id=1",
                (old_path, "https://example.test/cover.webp"),
            )
        self.assertFalse(db.update_media_poster_state(
            1, local_poster_path=self.valid_poster_path, status="found",
            source="tmdb", only_if_missing=True, replace_unusable=True,
        ))
        item = db.get_media_item(1)
        self.assertEqual(item["poster_status"], "found")
        self.assertIsNone(item["poster_error"])
        self.assertEqual(item["poster_source"], "tmdb")
        self.assertEqual(item["local_poster_path"], old_path)
        self.assertEqual(item["poster_url"], "https://example.test/cover.webp")

    def test_missing_local_cover_is_not_reported_found(self):
        with db.get_connection() as conn:
            conn.execute("UPDATE media_items SET local_poster_path=?,poster_status='not_checked' WHERE id=1", ("missing-file.jpg",))
        self.assertFalse(db.update_media_poster_state(1, local_poster_path="new.jpg", status="found", only_if_missing=True))
        with db.get_connection() as conn:
            self.assertEqual(conn.execute("SELECT poster_status FROM media_items WHERE id=1").fetchone()[0],"not_checked")

    def test_enrichment_replaces_broken_auto_poster_with_valid_local_cover(self):
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET poster_url=?, local_poster_path=?, poster_status='found', poster_source='tmdb' WHERE id=1",
                ("https://example.test/old-broken.jpg", os.path.join(self.temp_dir.name, "missing-old.jpg")),
            )
        self.assertTrue(db.update_media_poster_state(
            1,
            poster_url="https://example.test/new.jpg",
            local_poster_path=self.valid_poster_path,
            status="found",
            source="tmdb",
            only_if_missing=True,
            replace_unusable=True,
        ))
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT poster_url, local_poster_path, poster_status, poster_source FROM media_items WHERE id=1"
            ).fetchone()
        self.assertEqual(row["poster_url"], "https://example.test/new.jpg")
        self.assertEqual(row["local_poster_path"], self.valid_poster_path)
        self.assertEqual(row["poster_status"], "found")
        self.assertEqual(row["poster_source"], "tmdb")

    def test_enrichment_replaces_legacy_poster_url_without_local_file(self):
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET poster_url=?, local_poster_path=NULL, poster_status='found' WHERE id=1",
                ("https://example.test/legacy.jpg",),
            )
        self.assertTrue(db.update_media_poster_state(
            1,
            poster_url="https://example.test/new.jpg",
            local_poster_path=self.valid_poster_path,
            status="found",
            source="tmdb",
            only_if_missing=True,
            replace_unusable=True,
        ))
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT poster_url, local_poster_path, poster_status FROM media_items WHERE id=1"
            ).fetchone()
        self.assertEqual(row["poster_url"], "https://example.test/new.jpg")
        self.assertEqual(row["local_poster_path"], self.valid_poster_path)
        self.assertEqual(row["poster_status"], "found")

    def test_enrichment_keeps_manual_and_valid_local_poster(self):
        db.update_media_poster_state(
            1, poster_url="https://example.test/chosen.jpg",
            local_poster_path=self.valid_poster_path, status="found", source="provider",
        )
        self.assertFalse(db.update_media_poster_state(
            1, poster_url="https://example.test/new.jpg", local_poster_path="different.jpg",
            status="found", source="tmdb", only_if_missing=True, replace_unusable=True,
        ))
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT poster_url, local_poster_path FROM media_items WHERE id=1"
            ).fetchone()
        self.assertEqual(row["poster_url"], "https://example.test/chosen.jpg")
        self.assertEqual(row["local_poster_path"], self.valid_poster_path)

        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET poster_is_manual=1, poster_url=?, local_poster_path=?, poster_status='manual' WHERE id=1",
                ("https://example.test/manual.jpg", "missing-manual.jpg"),
            )
        self.assertFalse(db.update_media_poster_state(
            1, poster_url="https://example.test/new.jpg", local_poster_path=self.valid_poster_path,
            status="found", source="tmdb", only_if_missing=True, replace_unusable=True,
        ))
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT poster_url, local_poster_path FROM media_items WHERE id=1"
            ).fetchone()
        self.assertEqual(row["poster_url"], "https://example.test/manual.jpg")
        self.assertEqual(row["local_poster_path"], "missing-manual.jpg")

    def test_enrichment_does_not_clear_poster_for_unusable_incoming_cover(self):
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET poster_url=?, local_poster_path=?, poster_status='found' WHERE id=1",
                ("https://example.test/old.jpg", "missing-old.jpg"),
            )
        self.assertFalse(db.update_media_poster_state(
            1, poster_url=None, local_poster_path="missing-new.jpg",
            status="missing", source="tmdb", only_if_missing=True, replace_unusable=True,
        ))
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT poster_url, local_poster_path FROM media_items WHERE id=1"
            ).fetchone()
        self.assertEqual(row["poster_url"], "https://example.test/old.jpg")
        self.assertEqual(row["local_poster_path"], "missing-old.jpg")

    def test_invalid_poster_status_is_rejected(self):
        with self.assertRaises(ValueError):
            db.update_media_poster_state(1, status="made_up")


class FakeResponse:
    def __init__(self, status_code=200, content=b"", headers=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {"Content-Type": "image/jpeg"}

    def iter_content(self, chunk_size=65536):
        for start in range(0, len(self.content), chunk_size):
            yield self.content[start:start + chunk_size]

    def close(self):
        pass


class PosterDownloadTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_cache = meta.POSTER_CACHE_DIR
        meta.POSTER_CACHE_DIR = self.temp_dir.name
        self.image = b"\xff\xd8\xff" + (b"x" * 3000)

    def tearDown(self):
        meta.POSTER_CACHE_DIR = self.old_cache
        self.temp_dir.cleanup()

    @patch.object(meta, "_poster_url_is_public", return_value=(True, ""))
    @patch.object(meta.HTTP_SESSION, "get")
    def test_valid_jpeg_downloaded_atomically(self, mock_get, _public):
        mock_get.return_value = FakeResponse(content=self.image)
        result = meta.download_poster_image_result("https://cdn.example/poster", "media-1")
        self.assertEqual(result["poster_status"], "found")
        self.assertTrue(os.path.isfile(result["local_poster_path"]))
        with open(result["local_poster_path"], "rb") as f:
            self.assertTrue(f.read(3).startswith(b"\xff\xd8\xff"))
        self.assertFalse(any(name.startswith(".poster_") for name in os.listdir(self.temp_dir.name)))

    @patch.object(meta, "_poster_url_is_public", return_value=(True, ""))
    @patch.object(meta.HTTP_SESSION, "get")
    def test_html_response_is_rejected(self, mock_get, _public):
        mock_get.return_value = FakeResponse(content=b"<html>" + (b"x" * 3000), headers={"Content-Type": "text/html"})
        result = meta.download_poster_image_result("https://cdn.example/poster", "media-2")
        self.assertEqual(result["poster_status"], "invalid_image")
        self.assertIsNone(result["local_poster_path"])
        self.assertEqual(os.listdir(self.temp_dir.name), [])

    def test_private_host_is_rejected_before_request(self):
        with patch.object(meta.HTTP_SESSION, "get") as mock_get:
            result = meta.download_poster_image_result("http://127.0.0.1/poster.jpg", "media-3")
        self.assertEqual(result["poster_status"], "invalid_url")
        mock_get.assert_not_called()

    @patch.object(meta, "_poster_url_is_public", return_value=(True, ""))
    @patch.object(meta.HTTP_SESSION, "get")
    def test_oversized_response_is_rejected(self, mock_get, _public):
        mock_get.return_value = FakeResponse(content=b"\xff\xd8\xff" + (b"x" * (15 * 1024 * 1024)))
        result = meta.download_poster_image_result("https://cdn.example/huge", "media-huge")
        self.assertEqual(result["poster_status"], "invalid_image")
        self.assertIn("15 MB", result["poster_error"])
        self.assertEqual(os.listdir(self.temp_dir.name), [])

    def test_missing_url_has_explicit_status(self):
        result = meta.download_poster_image_result(None, "media-4")
        self.assertEqual(result["poster_status"], "missing")

    @patch.object(meta, "_poster_url_is_public", side_effect=[(True, ""), (False, "blocked redirect")])
    @patch.object(meta.HTTP_SESSION, "get")
    def test_redirect_to_private_target_is_blocked(self, mock_get, _public):
        mock_get.return_value = FakeResponse(status_code=302, headers={"Location": "http://127.0.0.1/secret"})
        result = meta.download_poster_image_result("https://cdn.example/redirect", "media-5")
        self.assertEqual(result["poster_status"], "invalid_url")
        mock_get.assert_called_once()

    @patch.object(meta, "_poster_url_is_public", return_value=(True, ""))
    @patch.object(meta.HTTP_SESSION, "get")
    def test_valid_cache_is_used_without_network(self, mock_get, _public):
        mock_get.return_value = FakeResponse(content=self.image)
        first = meta.download_poster_image_result("https://cdn.example/cached", "media-cache")
        mock_get.reset_mock()
        second = meta.download_poster_image_result("https://cdn.example/cached", "media-cache")
        self.assertEqual(first["local_poster_path"], second["local_poster_path"])
        mock_get.assert_not_called()

    @patch.object(meta, "_poster_url_is_public", return_value=(True, ""))
    @patch.object(meta.HTTP_SESSION, "get")
    def test_changed_url_uses_distinct_cache_file(self, mock_get, _public):
        mock_get.return_value = FakeResponse(content=self.image)
        first = meta.download_poster_image_result("https://cdn.example/poster-a", "same-media")
        second = meta.download_poster_image_result("https://cdn.example/poster-b", "same-media")
        self.assertNotEqual(first["local_poster_path"], second["local_poster_path"])
        self.assertEqual(len(os.listdir(self.temp_dir.name)), 2)


class MetadataEnrichmentPosterIntegrationTests(unittest.TestCase):
    @patch.object(meta, "download_poster_image_result", return_value={
        "local_poster_path": None, "poster_status": "missing", "poster_error": "No poster"
    })
    @patch.object(meta, "_fetch_anilist_metadata", return_value={
        "title": "My Confirmed Anime", "series_title": "My Confirmed Anime",
        "content_category": "anime", "has_metadata": 1, "metadata_source": "anilist",
        "poster_url": None,
    })
    def test_confirmed_category_and_normalized_title_drive_metadata_lookup(self, _anilist, _poster):
        item = {
            "unique_key": "anime-1", "file_name": "random_name_2024.mkv",
            "normalized_title": "My Confirmed Anime", "content_category": "anime",
            "poster_is_manual": 0,
        }
        result = meta.enrich_media_item(item, {})
        _anilist.assert_called_once_with("My Confirmed Anime", force_donghua=False)
        self.assertEqual(result["content_category"], "anime")
        self.assertEqual(result["series_title"], "My Confirmed Anime")
        self.assertEqual(result["poster_status"], "missing")

    @patch.object(meta, "download_poster_image_result", return_value={
        "local_poster_path": None, "poster_status": "missing", "poster_error": "No poster"
    })
    @patch.object(meta, "_fetch_jav_metadata", return_value={
        "title": "Provider Returned Title", "series_title": "Provider Returned Title",
        "content_category": "jav", "has_metadata": 1, "metadata_source": "jav_provider",
        "poster_url": None,
    })
    def test_manual_title_override_remains_canonical_after_provider_lookup(self, _jav, _poster):
        item = {
            "unique_key": "jav-manual-1", "file_name": "081326-001.mp4",
            "normalized_title": "Corrected Human Title", "title_is_manual": 1,
            "code_id": "081326-001", "content_category": "jav", "poster_is_manual": 0,
        }
        result = meta.enrich_media_item(item, {})
        _jav.assert_called_once_with("081326-001", "", item={"unique_key": "jav-manual-1", "file_name": "081326-001.mp4", "normalized_title": "Corrected Human Title", "title_is_manual": 1, "code_id": "081326-001", "content_category": "jav", "poster_is_manual": 0}, diagnostics=[], stashdb_api_key="")
        self.assertEqual(result["series_title"], "Corrected Human Title")

    @patch.object(meta, "download_poster_image_result")
    @patch.object(meta, "_fetch_tmdb_metadata", return_value={
        "title": "Confirmed Show", "series_title": "Confirmed Show",
        "content_category": "tv_show", "has_metadata": 1, "metadata_source": "tmdb",
        "poster_url": "https://cdn.example/automatic.jpg",
    })
    def test_manual_poster_is_not_redownloaded_or_replaced(self, _tmdb, poster_download):
        item = {
            "unique_key": "show-1", "file_name": "unknown_file.mkv",
            "normalized_title": "Confirmed Show", "content_category": "tv_show",
            "poster_is_manual": 1, "poster_url": "https://cdn.example/manual.jpg",
            "local_poster_path": "manual-poster.jpg", "poster_error": None,
        }
        result = meta.enrich_media_item(item, {"tmdb_api_key": "test"})
        _tmdb.assert_called_once_with(
            "Confirmed Show", "test", year=None, prefer_tv=True, diagnostics=[], language="en-US",
        )
        poster_download.assert_not_called()
        self.assertEqual(result["poster_url"], "https://cdn.example/manual.jpg")
        self.assertEqual(result["local_poster_path"], "manual-poster.jpg")
        self.assertEqual(result["poster_status"], "manual")



if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(importlib.util.find_spec("flask"), "Flask is not installed in this isolated test environment")
class PosterApiTests(unittest.TestCase):
    def setUp(self):
        import app as app_module
        self.app_module = app_module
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
        self.poster_file = os.path.join(self.temp_dir.name, "api-poster.jpg")
        with open(self.poster_file, "wb") as poster_file:
            poster_file.write(b"\xff\xd8\xff" + (b"x" * 3000))
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                ("api-poster-key", "API.Test.mkv", "API Test", "2026-01-01", "2026-01-01"),
            )
        self.client = app_module.app.test_client()

    def tearDown(self):
        for name, value in self.old_paths.items():
            setattr(db, name, value)
        self.temp_dir.cleanup()

    def test_manual_poster_api_sets_manual_lock(self):
        with patch.object(meta, "download_poster_image_result", return_value={
            "local_poster_path": self.poster_file, "poster_status": "found", "poster_error": None
        }):
            response = self.client.post(
                "/api/media/1/poster/manual",
                json={"poster_url": "https://images.example/manual.jpg"},
            )
        self.assertEqual(response.status_code, 200)
        item = db.get_media_item(1)
        self.assertEqual(item["poster_status"], "manual")
        self.assertEqual(item["poster_is_manual"], 1)
        self.assertEqual(item["poster_url"], "https://images.example/manual.jpg")

    def test_retry_poster_api_updates_poster_without_metadata_upsert(self):
        with db.get_connection() as conn:
            conn.execute("UPDATE media_items SET poster_url = ? WHERE id = 1", ("https://images.example/current.jpg",))
        with patch.object(meta, "download_poster_image_result", return_value={
            "local_poster_path": self.poster_file, "poster_status": "found", "poster_error": None
        }):
            response = self.client.post("/api/media/1/poster/retry")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["ok"])
        item = db.get_media_item(1)
        self.assertEqual(item["poster_status"], "found")
        self.assertEqual(item["local_poster_path"], self.poster_file)

    def test_browser_load_error_is_recorded(self):
        response = self.client.post("/api/media/1/poster/load-error")
        self.assertEqual(response.status_code, 200)
        item = db.get_media_item(1)
        self.assertEqual(item["poster_status"], "load_error")



class PosterStartupMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.old_paths = {
            "DB_DIR": db.DB_DIR, "DB_PATH": db.DB_PATH, "BACKUP_DIR": db.BACKUP_DIR,
            "CACHE_DIR": db.CACHE_DIR, "PLAYLIST_DIR": db.PLAYLIST_DIR,
            "STATIC_DIR": db.STATIC_DIR,
        }
        db.DB_DIR = os.path.join(self.temp_dir.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.STATIC_DIR = os.path.join(self.temp_dir.name, "static")
        db.init_db()

    def tearDown(self):
        for name, value in self.old_paths.items():
            setattr(db, name, value)
        self.temp_dir.cleanup()

    def test_startup_migration_creates_pre_migration_backup(self):
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, content_category, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                ("startup-old", "Old.Movie.mkv", "Old Movie", "general_movie", "2026-01-01", "2026-01-01"),
            )
            conn.execute("DROP INDEX IF EXISTS idx_media_poster_status")
            for column in ("poster_status", "poster_checked_at", "poster_error", "poster_source", "poster_is_manual"):
                conn.execute(f"ALTER TABLE media_items DROP COLUMN {column}")
            conn.execute("DELETE FROM schema_migrations WHERE migration_id = ?", (db.POSTER_MIGRATION_ID,))
        db.init_db()
        backups = [name for name in os.listdir(db.BACKUP_DIR) if name.endswith(".db")]
        self.assertTrue(backups, "Phase 4 startup migration must create a backup first")
        backup_path = os.path.join(db.BACKUP_DIR, backups[0])
        backup_conn = sqlite3.connect(backup_path)
        try:
            old_columns = {row[1] for row in backup_conn.execute("PRAGMA table_info(media_items)")}
            old_category = backup_conn.execute("SELECT content_category FROM media_items WHERE unique_key = 'startup-old'").fetchone()[0]
        finally:
            backup_conn.close()
        self.assertNotIn("poster_status", old_columns)
        self.assertEqual(old_category, "general_movie")
        with db.get_connection() as conn:
            new_columns = {row["name"] for row in conn.execute("PRAGMA table_info(media_items)")}
            migration = conn.execute("SELECT 1 FROM schema_migrations WHERE migration_id = ?", (db.POSTER_MIGRATION_ID,)).fetchone()
        self.assertIn("poster_status", new_columns)
        self.assertIsNotNone(migration)

    def test_startup_migration_backup_runs_once_per_schema_change(self):
        # A migration that is already applied must not create another backup;
        # only a pending schema change triggers the pre-migration backup.
        with db.get_connection() as conn:
            conn.execute(
                "DELETE FROM schema_migrations WHERE migration_id = ?",
                (db.POSTER_MIGRATION_ID,),
            )
        before = set(os.listdir(db.BACKUP_DIR))
        db.init_db()
        after_first = set(os.listdir(db.BACKUP_DIR))
        self.assertGreater(len(after_first), len(before))
        db.init_db()
        self.assertEqual(set(os.listdir(db.BACKUP_DIR)), after_first)

    def test_forced_metadata_upsert_cannot_replace_manual_poster(self):
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, content_category, created_at, updated_at, poster_url, local_poster_path, poster_status, poster_is_manual) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                ("locked-poster", "Movie.mkv", "Movie", "general_movie", "2026-01-01", "2026-01-01", "https://img.example/manual.jpg", "manual-cache.jpg", "manual", 1),
            )
        db.upsert_media_item({
            "unique_key": "locked-poster", "file_name": "Movie.mkv", "title": "Updated Metadata",
            "content_category": "general_movie", "has_metadata": 1,
            "poster_url": "https://img.example/automatic.jpg", "local_poster_path": "automatic-cache.jpg",
            "_force_meta": True,
        })
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT poster_url, local_poster_path, poster_is_manual, poster_status FROM media_items WHERE unique_key = ?",
                ("locked-poster",),
            ).fetchone()
        self.assertEqual(row["poster_url"], "https://img.example/manual.jpg")
        self.assertEqual(row["local_poster_path"], "manual-cache.jpg")
        self.assertEqual(row["poster_is_manual"], 1)
        self.assertEqual(row["poster_status"], "manual")


class PosterAuditReconciliationTests(unittest.TestCase):
    """Poster audit validates cached poster files for found/manual rows."""

    SUMMARY_KEYS = {
        "dry_run", "scanned", "valid", "stale", "repaired", "skipped",
        "stale_found", "stale_manual",
    }

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._old = (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR)
        for name, value in (
            ("DB_DIR", self.temp_dir.name),
            ("DB_PATH", os.path.join(self.temp_dir.name, "torbox_media_hub.db")),
            ("CACHE_DIR", os.path.join(self.temp_dir.name, "cache")),
            ("BACKUP_DIR", os.path.join(self.temp_dir.name, "backups")),
            ("PLAYLIST_DIR", os.path.join(self.temp_dir.name, "playlists")),
        ):
            setattr(db, name, value)
        db.init_db()
        self.valid_poster = self._write_file("valid.jpg", b"\xff\xd8\xff" + (b"x" * 3000))
        self.truncated_poster = self._write_file("truncated.jpg", b"\xff\xd8\xff" + (b"x" * 10))
        self.not_image_poster = self._write_file("not-image.jpg", b"<html>" + (b"x" * 3000))
        self.missing_poster = os.path.join(self.temp_dir.name, "gone.jpg")

    def tearDown(self):
        (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR) = self._old
        self.temp_dir.cleanup()

    def _write_file(self, name, content):
        path = os.path.join(self.temp_dir.name, name)
        with open(path, "wb") as handle:
            handle.write(content)
        return path

    def _insert(
        self,
        unique_key,
        *,
        poster_status,
        local_poster_path,
        poster_url="https://img.example/cover.jpg",
        poster_source="tmdb",
        poster_is_manual=0,
        poster_error=None,
        poster_checked_at="2026-11-01T00:00:00",
        content_category="general_movie",
        classification_status="classified",
        has_metadata=1,
        updated_at="2026-01-01T00:00:00",
    ):
        with db.get_connection() as conn:
            cursor = conn.execute(
                "INSERT INTO media_items"
                " (unique_key, file_name, title, content_category, source_type,"
                "  has_metadata, classification_status, poster_status, poster_url,"
                "  local_poster_path, poster_source, poster_is_manual, poster_error,"
                "  poster_checked_at, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 'cloud', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    unique_key, f"{unique_key}.mkv", unique_key, content_category,
                    has_metadata, classification_status, poster_status, poster_url,
                    local_poster_path, poster_source, poster_is_manual, poster_error,
                    poster_checked_at, "2026-01-01T00:00:00", updated_at,
                ),
            )
            conn.commit()
            return int(cursor.lastrowid)

    def _row(self, media_id):
        with db.get_connection() as conn:
            return dict(
                conn.execute("SELECT * FROM media_items WHERE id = ?", (media_id,)).fetchone()
            )

    def test_dry_run_reports_candidates_without_writing(self):
        valid_id = self._insert("valid", poster_status="found", local_poster_path=self.valid_poster)
        stale_id = self._insert("stale", poster_status="found", local_poster_path=self.missing_poster)
        manual_id = self._insert(
            "manual-stale", poster_status="manual", local_poster_path=self.truncated_poster,
            poster_source="manual", poster_is_manual=1,
            poster_url="https://img.example/manual.jpg",
        )
        before = {media_id: self._row(media_id) for media_id in (valid_id, stale_id, manual_id)}

        result = db.reconcile_stale_poster_paths(dry_run=True)

        self.assertEqual(result, {
            "dry_run": True, "scanned": 3, "valid": 1, "stale": 2, "repaired": 0,
            "skipped": 0, "stale_found": 1, "stale_manual": 1,
        })
        self.assertEqual({media_id: self._row(media_id) for media_id in before}, before)

    def test_repair_flags_stale_found_row_and_preserves_choice(self):
        media_id = self._insert(
            "stale-found", poster_status="found", local_poster_path=self.missing_poster,
            poster_url="https://img.example/stale.jpg", poster_source="roxxy",
            poster_error=None, poster_checked_at="2026-11-01T00:00:00",
            updated_at="2026-01-01T00:00:00",
        )
        self.assertEqual(self._row(media_id)["poster_status"], "found")
        self.assertEqual(db.get_media_item(media_id)["poster_status"], "load_error")

        result = db.reconcile_stale_poster_paths(dry_run=False)

        self.assertEqual(set(result), self.SUMMARY_KEYS)
        self.assertEqual(result["scanned"], 1)
        self.assertEqual(result["stale"], 1)
        self.assertEqual(result["stale_found"], 1)
        self.assertEqual(result["repaired"], 1)
        self.assertEqual(result["skipped"], 0)
        row = self._row(media_id)
        self.assertEqual(row["poster_status"], "load_error")
        self.assertEqual(row["poster_error"], "Cached poster file is missing or invalid.")
        self.assertNotEqual(row["poster_checked_at"], "2026-11-01T00:00:00")
        self.assertEqual(row["poster_url"], "https://img.example/stale.jpg")
        self.assertEqual(row["local_poster_path"], self.missing_poster)
        self.assertEqual(row["poster_source"], "roxxy")
        self.assertEqual(row["poster_is_manual"], 0)
        self.assertEqual(row["updated_at"], "2026-01-01T00:00:00")
        item = db.get_media_item(media_id)
        self.assertFalse(item["has_poster"])
        self.assertEqual(item["poster_status"], "load_error")

    def test_repair_flags_truncated_and_unrecognized_cached_files(self):
        truncated_id = self._insert(
            "tiny", poster_status="found", local_poster_path=self.truncated_poster,
        )
        invalid_id = self._insert(
            "html", poster_status="found", local_poster_path=self.not_image_poster,
        )
        valid_id = self._insert(
            "valid", poster_status="found", local_poster_path=self.valid_poster,
        )

        result = db.reconcile_stale_poster_paths(dry_run=False)

        self.assertEqual(result["scanned"], 3)
        self.assertEqual(result["valid"], 1)
        self.assertEqual(result["stale"], 2)
        self.assertEqual(result["repaired"], 2)
        self.assertEqual(self._row(truncated_id)["poster_status"], "load_error")
        self.assertEqual(self._row(invalid_id)["poster_status"], "load_error")
        self.assertEqual(self._row(valid_id)["poster_status"], "found")

    def test_manual_stale_row_flips_status_and_keeps_manual_choice(self):
        media_id = self._insert(
            "manual-stale", poster_status="manual", local_poster_path=self.missing_poster,
            poster_url="https://img.example/manual.jpg", poster_source="manual",
            poster_is_manual=1, updated_at="2026-02-02T00:00:00",
        )

        result = db.reconcile_stale_poster_paths(dry_run=False)

        self.assertEqual(result["stale_manual"], 1)
        self.assertEqual(result["repaired"], 1)
        row = self._row(media_id)
        self.assertEqual(row["poster_status"], "load_error")
        self.assertEqual(row["poster_error"], "Cached poster file is missing or invalid.")
        self.assertEqual(row["poster_is_manual"], 1)
        self.assertEqual(row["poster_url"], "https://img.example/manual.jpg")
        self.assertEqual(row["local_poster_path"], self.missing_poster)
        self.assertEqual(row["poster_source"], "manual")
        self.assertEqual(row["updated_at"], "2026-02-02T00:00:00")
        self.assertFalse(db.get_media_item(media_id)["has_poster"])

    def test_other_statuses_and_empty_paths_are_not_touched(self):
        ids = (
            self._insert("not-checked", poster_status="not_checked",
                         local_poster_path=self.missing_poster),
            self._insert("missing", poster_status="missing",
                         local_poster_path=self.missing_poster),
            self._insert("load-error", poster_status="load_error",
                         local_poster_path=self.missing_poster,
                         poster_error="Browser failed to render the cached poster."),
            self._insert("invalid-image", poster_status="invalid_image",
                         local_poster_path=self.missing_poster),
            self._insert("no-path", poster_status="found", local_poster_path=None),
            self._insert("empty-path", poster_status="manual", local_poster_path=""),
        )
        before = {media_id: self._row(media_id) for media_id in ids}

        for dry_run in (True, False):
            result = db.reconcile_stale_poster_paths(dry_run=dry_run)
            self.assertEqual(result["scanned"], 0)
            self.assertEqual(result["stale"], 0)
            self.assertEqual(result["repaired"], 0)
        self.assertEqual({media_id: self._row(media_id) for media_id in ids}, before)

    def test_second_repair_is_idempotent(self):
        stale_id = self._insert(
            "stale", poster_status="found", local_poster_path=self.missing_poster,
        )
        first = db.reconcile_stale_poster_paths(dry_run=False)
        checked_at = self._row(stale_id)["poster_checked_at"]

        second = db.reconcile_stale_poster_paths(dry_run=False)

        self.assertEqual(first["repaired"], 1)
        self.assertEqual(second["scanned"], 0)
        self.assertEqual(second["stale"], 0)
        self.assertEqual(second["repaired"], 0)
        self.assertEqual(second["skipped"], 0)
        self.assertEqual(self._row(stale_id)["poster_checked_at"], checked_at)

        valid_id = self._insert(
            "valid", poster_status="found", local_poster_path=self.valid_poster,
        )
        third = db.reconcile_stale_poster_paths(dry_run=False)
        self.assertEqual(third, {
            "dry_run": False, "scanned": 1, "valid": 1, "stale": 0,
            "repaired": 0, "skipped": 0, "stale_found": 0, "stale_manual": 0,
        })
        self.assertEqual(self._row(valid_id)["poster_status"], "found")

    def test_row_changed_before_write_is_skipped(self):
        media_id = self._insert(
            "racing", poster_status="found", local_poster_path=self.missing_poster,
        )
        calls = {"n": 0}

        def race():
            calls["n"] += 1
            if calls["n"] == 1:
                with db.get_connection() as conn:
                    conn.execute(
                        "UPDATE media_items SET poster_status = 'missing' WHERE id = ?",
                        (media_id,),
                    )
                    conn.commit()

        result = db.reconcile_stale_poster_paths(dry_run=False, should_cancel=race)

        self.assertEqual(result["stale"], 1)
        self.assertEqual(result["repaired"], 0)
        self.assertEqual(result["skipped"], 1)
        row = self._row(media_id)
        self.assertEqual(row["poster_status"], "missing")
        self.assertIsNone(row["poster_error"])

    def test_file_valid_at_revalidation_is_not_flagged(self):
        media_id = self._insert(
            "healed", poster_status="found", local_poster_path=self.valid_poster,
        )
        with patch.object(db, "_is_valid_poster_file", side_effect=[False, True]):
            result = db.reconcile_stale_poster_paths(dry_run=False, batch_size=1)

        self.assertEqual(result["stale"], 1)
        self.assertEqual(result["repaired"], 0)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(self._row(media_id)["poster_status"], "found")

    def test_batches_paginate_and_report_progress(self):
        ids = [
            self._insert(
                f"row-{index}", poster_status="found",
                local_poster_path=self.missing_poster if index % 2 else self.valid_poster,
            )
            for index in range(5)
        ]
        events = []

        result = db.reconcile_stale_poster_paths(
            dry_run=False, batch_size=2,
            on_progress=lambda done, total: events.append((done, total)),
        )

        self.assertEqual(events, [(1, 5), (2, 5), (3, 5), (4, 5), (5, 5)])
        self.assertEqual(result["scanned"], 5)
        self.assertEqual(result["valid"], 3)
        self.assertEqual(result["stale"], 2)
        self.assertEqual(result["repaired"], 2)
        statuses = [self._row(media_id)["poster_status"] for media_id in ids]
        self.assertEqual(
            statuses,
            ["found", "load_error", "found", "load_error", "found"],
        )

    def test_cancellation_preserves_committed_batches(self):
        class StopNow(Exception):
            pass

        ids = [
            self._insert(
                f"cancel-{index}", poster_status="found",
                local_poster_path=self.missing_poster,
            )
            for index in range(3)
        ]
        calls = {"n": 0}

        def cancel_on_third():
            calls["n"] += 1
            if calls["n"] == 3:
                raise StopNow("stop")

        with self.assertRaises(StopNow):
            db.reconcile_stale_poster_paths(
                dry_run=False, batch_size=2, should_cancel=cancel_on_third,
            )

        statuses = [self._row(media_id)["poster_status"] for media_id in ids]
        self.assertEqual(statuses, ["load_error", "load_error", "found"])

    def test_summary_contains_only_counts(self):
        self._insert(
            "secret-title", poster_status="found", local_poster_path=self.missing_poster,
            poster_url="https://img.example/secret-cover.jpg",
        )

        result = db.reconcile_stale_poster_paths(dry_run=False)

        self.assertEqual(set(result), self.SUMMARY_KEYS)
        encoded = str(result)
        self.assertNotIn("secret-title", encoded)
        self.assertNotIn("secret-cover", encoded)
        self.assertNotIn(self.temp_dir.name, encoded)

    def test_telemetry_split_moves_repaired_rows_to_missing(self):
        stale_indo = self._insert(
            "stale-indo", poster_status="found", local_poster_path=self.missing_poster,
            content_category="indo", has_metadata=0,
        )
        stale_jav = self._insert(
            "stale-jav", poster_status="found", local_poster_path=self.missing_poster,
            content_category="jav", has_metadata=0,
        )
        valid_movie = self._insert(
            "valid-movie", poster_status="found", local_poster_path=self.valid_poster,
        )
        stale_manual = self._insert(
            "stale-manual", poster_status="manual", local_poster_path=self.missing_poster,
            poster_is_manual=1, poster_source="manual",
            content_category="english_adult", has_metadata=0,
        )
        already_missing = self._insert(
            "missing-indo", poster_status="missing", local_poster_path=None,
            content_category="indo", has_metadata=0,
        )

        before = db.get_telemetry_stats()
        self.assertEqual(before["has_poster_count"], 4)
        self.assertEqual(before["missing_poster_count"], 1)
        self.assertEqual(before["missing_poster_source_only_count"], 1)
        self.assertEqual(before["missing_poster_actionable_count"], 0)

        result = db.reconcile_stale_poster_paths(dry_run=False)

        self.assertEqual(result["repaired"], 3)
        self.assertEqual(result["stale_found"], 2)
        self.assertEqual(result["stale_manual"], 1)
        after = db.get_telemetry_stats()
        self.assertEqual(after["has_poster_count"], 1)
        self.assertEqual(after["missing_poster_count"], 4)
        self.assertEqual(after["missing_poster_source_only_count"], 2)
        self.assertEqual(after["missing_poster_actionable_count"], 2)
        self.assertEqual(after["missing_poster_unclassified_count"], 0)
        self.assertEqual(
            after["missing_poster_source_only_count"]
            + after["missing_poster_actionable_count"]
            + after["missing_poster_unclassified_count"],
            after["missing_poster_count"],
        )
        self.assertEqual(after["has_poster_count"] + after["missing_poster_count"], after["total"])
        self.assertTrue(db.get_media_item(valid_movie)["has_poster"])
        for media_id in (stale_indo, stale_jav, stale_manual, already_missing):
            item = db.get_media_item(media_id)
            self.assertFalse(item["has_poster"])
            self.assertIn(item["poster_status"], ("load_error", "missing"))
