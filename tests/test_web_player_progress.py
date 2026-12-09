"""Tests for HTML5 web player stream URL, VTT subtitle conversion, and watch progress."""
import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import database_manager as db
import routes_media


class WebPlayerAndProgressTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._saved_paths = (db.DB_DIR, db.DB_PATH, db.BACKUP_DIR, db.CACHE_DIR, db.PLAYLIST_DIR)
        db.DB_DIR = os.path.join(self.temp_dir.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.init_db()
        self.client = app_module.app.test_client()

        self.video_path = os.path.join(self.temp_dir.name, "movie.mp4")
        with open(self.video_path, "wb") as f:
            f.write(b"\x00\x00\x00\x20ftypmp42")
        self.srt_path = os.path.join(self.temp_dir.name, "movie.id.srt")
        with open(self.srt_path, "w", encoding="utf-8") as f:
            f.write("1\n00:00:01,500 --> 00:00:03,750\nHalo dunia\n")

        with db.get_connection() as conn:
            cur = conn.execute(
                """INSERT INTO media_items (
                    unique_key, source_type, file_name, file_path, title,
                    content_category, created_at, updated_at
                ) VALUES ('test:wp:1', 'local', 'movie.mp4', ?, 'Test Movie', 'general_movie', '2026-01-01', '2026-01-01')""",
                (self.video_path,),
            )
            self.local_id = int(cur.lastrowid)
            cur2 = conn.execute(
                """INSERT INTO media_items (
                    unique_key, source_type, torbox_kind, torbox_item_id, torbox_file_id,
                    file_name, title, content_category, created_at, updated_at
                ) VALUES ('test:wp:2', 'cloud', 'torrent', '77', '1', 'cloud.mp4', 'Cloud Movie', 'general_movie', '2026-01-01', '2026-01-01')"""
            )
            self.cloud_id = int(cur2.lastrowid)
            conn.execute(
                """INSERT INTO media_subtitles (media_id, language, subtitle_path, subtitle_source, is_embedded, verified, created_at, updated_at)
                   VALUES (?, 'id', ?, 'local_sidecar', 0, 1, '2026-01-01', '2026-01-01')""",
                (self.local_id, self.srt_path),
            )
            conn.commit()

    def tearDown(self):
        (db.DB_DIR, db.DB_PATH, db.BACKUP_DIR, db.CACHE_DIR, db.PLAYLIST_DIR) = self._saved_paths
        self.temp_dir.cleanup()

    def test_progress_persists_and_auto_marks_watched_at_90_percent(self):
        r1 = self.client.post(f"/api/media/{self.local_id}/progress", json={"position_sec": 300, "duration_sec": 1000})
        self.assertEqual(r1.status_code, 200)
        d1 = r1.get_json()
        self.assertEqual(d1["watch_position_sec"], 300)
        self.assertFalse(d1["is_watched"])

        r2 = self.client.post(f"/api/media/{self.local_id}/progress", json={"position_sec": 920, "duration_sec": 1000})
        self.assertEqual(r2.status_code, 200)
        d2 = r2.get_json()
        self.assertEqual(d2["watch_position_sec"], 920)
        self.assertTrue(d2["is_watched"])

    def test_web_stream_url_and_vtt_conversion(self):
        resp = self.client.get(f"/api/media/{self.local_id}/web-stream-url")
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertEqual(data["url"], f"/api/media/{self.local_id}/stream")
        self.assertEqual(len(data["subtitles"]), 1)
        self.assertEqual(data["subtitles"][0]["language"], "id")

        vtt = self.client.get(data["subtitles"][0]["vtt_url"])
        self.assertEqual(vtt.status_code, 200)
        body = vtt.get_data(as_text=True)
        self.assertTrue(body.startswith("WEBVTT"))
        self.assertIn("00:00:01.500 --> 00:00:03.750", body)

        with patch.object(app_module.db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(routes_media, "_request_torbox_stream_url", return_value="https://cdn.torbox.example/video.mp4"):
            c_resp = self.client.get(f"/api/media/{self.cloud_id}/web-stream-url")
        self.assertEqual(c_resp.status_code, 200)
        self.assertEqual(c_resp.get_json()["url"], "https://cdn.torbox.example/video.mp4")


if __name__ == "__main__":
    unittest.main()
