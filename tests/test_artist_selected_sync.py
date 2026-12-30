"""Selected-artist Library reconciliation on a disposable database."""
import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import artists_service as artists
import database_manager as db


class SelectedArtistSyncTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = db.DB_PATH
        db.DB_PATH = os.path.join(self.tmp.name, "media.db")
        db.init_db()
        artists.ensure_artists_schema()
        with db.get_connection() as conn:
            self.first = artists._upsert_artist(conn, name="Fixture Actor", category="general", source_name="library")
            self.other = artists._upsert_artist(conn, name="Other Actor", category="general", source_name="library")
            artists._upsert_work(conn, self.first, title="Manual Work", source_name="manual", poster_url="https://example.invalid/manual.jpg")
            artists._upsert_work(conn, self.first, title="Stale Work", source_name="library")
            artists._upsert_work(conn, self.other, title="Other Work", source_name="library")
            conn.execute("INSERT INTO media_items (unique_key, source_type, title, file_name, content_category, is_adult, year, director, cast_json, actresses_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         ("fixture", "local", "Fixture Film", "fixture.mkv", "general_movie", 0, 2024, "", '["Fixture Actor"]', "[]", "2026-01-01", "2026-01-01"))
            conn.commit()

    def tearDown(self):
        db.DB_PATH = self.old
        self.tmp.cleanup()

    def test_only_selected_artist_is_reconciled_and_manual_work_survives(self):
        result = artists.sync_selected_artist_from_library(self.first)
        self.assertTrue(result["ok"])
        with db.get_connection() as conn:
            selected = conn.execute("SELECT title, source_name, media_id, poster_url FROM artist_works WHERE artist_id = ? ORDER BY title", (self.first,)).fetchall()
            other = conn.execute("SELECT title FROM artist_works WHERE artist_id = ?", (self.other,)).fetchall()
        self.assertEqual([r["title"] for r in selected], ["Fixture Film", "Manual Work"])
        self.assertIsNotNone(selected[0]["media_id"])
        self.assertEqual(selected[1]["poster_url"], "https://example.invalid/manual.jpg")
        self.assertEqual([r["title"] for r in other], ["Other Work"])
        artists.sync_selected_artist_from_library(self.first)
        with db.get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM artist_works WHERE artist_id = ?", (self.first,)).fetchone()[0], 2)

    def test_failed_reconciliation_rolls_back_selected_artist(self):
        with patch.object(artists, "_upsert_work", side_effect=RuntimeError("fixture failure")):
            with self.assertRaises(RuntimeError):
                artists.sync_selected_artist_from_library(self.first)
        with db.get_connection() as conn:
            names = {r[0] for r in conn.execute("SELECT title FROM artist_works WHERE artist_id = ?", (self.first,))}
        self.assertEqual(names, {"Manual Work", "Stale Work"})

    def test_post_sync_requires_valid_selected_artist(self):
        client = app_module.app.test_client()
        self.assertEqual(client.post(f"/api/artists/{self.first}/sync-library").status_code, 200)
        self.assertEqual(client.post("/api/artists/999999/sync-library").status_code, 404)


if __name__ == "__main__":
    unittest.main()
