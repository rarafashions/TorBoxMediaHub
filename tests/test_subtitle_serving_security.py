"""SUB-08 regressions: subtitle HTTP serving rejects unsafe paths and extensions."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

import database_manager as db
import dual_subtitle_engine as dual
import media_payloads
import routes_media

SRT_BODY = "1\n00:00:01,000 --> 00:00:02,000\nHello world\n"


class SubtitleServingPathTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.library = self.root / "library"
        self.library.mkdir()
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.media = self.library / "Movie.mkv"
        self.media.write_bytes(b"video")

    def tearDown(self):
        self.temp.cleanup()

    def _write(self, relative):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(SRT_BODY, encoding="utf-8")
        return str(path)

    def test_serves_sidecar_next_to_local_media(self):
        sidecar = self._write("library/Movie.en.srt")
        resolved = dual.resolve_servable_subtitle_path(
            sidecar, str(self.cache), media_file_path=str(self.media)
        )
        self.assertEqual(os.path.realpath(resolved), os.path.realpath(sidecar))

    def test_serves_file_inside_active_cache(self):
        cached = self._write("cache/subtitles/example.en.srt")
        resolved = dual.resolve_servable_subtitle_path(cached, str(self.cache))
        self.assertEqual(os.path.realpath(resolved), os.path.realpath(cached))

    def test_serves_legacy_cache_from_previous_data_root(self):
        legacy = self._write("old-checkout/cache/subtitles/sub_abc123_en.srt")
        resolved = dual.resolve_servable_subtitle_path(legacy, str(self.cache))
        self.assertEqual(os.path.realpath(resolved), os.path.realpath(legacy))

    def test_rejects_file_outside_cache_and_media_folder(self):
        outside = self._write("outside/secret.srt")
        self.assertEqual(
            dual.resolve_servable_subtitle_path(
                outside, str(self.cache), media_file_path=str(self.media)
            ),
            "",
        )

    def test_rejects_non_subtitle_extension_inside_cache(self):
        bad = self._write("cache/subtitles/secret.txt")
        self.assertEqual(dual.resolve_servable_subtitle_path(bad, str(self.cache)), "")

    def test_rejects_legacy_cache_layout_with_unrelated_filename(self):
        bad = self._write("old-checkout/cache/subtitles/secret.srt")
        self.assertEqual(dual.resolve_servable_subtitle_path(bad, str(self.cache)), "")

    def test_rejects_path_traversal_outside_cache(self):
        self._write("outside/secret.srt")
        traversal = str(self.cache / "subtitles" / ".." / ".." / "outside" / "secret.srt")
        self.assertEqual(dual.resolve_servable_subtitle_path(traversal, str(self.cache)), "")


class SubtitleServingRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self._old = {
            k: getattr(db, k)
            for k in ("DB_DIR", "DB_PATH", "CACHE_DIR", "BACKUP_DIR", "PLAYLIST_DIR")
        }
        db.DB_DIR = str(self.root / "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = str(self.root / "backups")
        db.CACHE_DIR = str(self.root / "cache")
        db.PLAYLIST_DIR = str(self.root / "playlists")
        os.makedirs(db.CACHE_DIR, exist_ok=True)
        db.init_db()
        self.library = self.root / "library"
        self.library.mkdir()
        self.video = self.library / "Movie.mkv"
        self.video.write_bytes(b"video")
        self.media_id = db.upsert_media_item({
            "unique_key": "subtitle-serving-test",
            "file_name": "Movie.mkv",
            "file_path": str(self.video),
            "title": "Movie",
            "source_type": "local",
            "content_category": "general_movie",
            "classification_status": "classified",
        })
        app = Flask(__name__)
        app.register_blueprint(routes_media.bp)
        self.client = app.test_client()

    def tearDown(self):
        for key, value in self._old.items():
            setattr(db, key, value)
        self.temp.cleanup()

    def _write(self, relative, body=SRT_BODY):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return str(path)

    def _set_legacy_subtitle(self, path):
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET has_subtitle=1, subtitle_path=?, subtitle_lang='en',"
                " subtitle_source='local_sidecar' WHERE id=?",
                (str(path), self.media_id),
            )
            conn.commit()

    def test_legacy_subtitle_file_serves_sidecar(self):
        sidecar = self._write("library/Movie.en.srt")
        self._set_legacy_subtitle(sidecar)
        res = self.client.get(f"/api/media/{self.media_id}/subtitle-file")
        try:
            self.assertEqual(res.status_code, 200)
            self.assertIn("Hello world", res.get_data(as_text=True))
        finally:
            res.close()

    def test_legacy_subtitle_file_serves_cache(self):
        cached = self._write("cache/subtitles/sub_abc123_en.srt")
        self._set_legacy_subtitle(cached)
        res = self.client.get(f"/api/media/{self.media_id}/subtitle-file")
        try:
            self.assertEqual(res.status_code, 200)
        finally:
            res.close()

    def test_legacy_subtitle_file_rejects_outside_file(self):
        outside = self._write("outside/secret.srt")
        self._set_legacy_subtitle(outside)
        res = self.client.get(f"/api/media/{self.media_id}/subtitle-file")
        self.assertEqual(res.status_code, 404)

    def test_legacy_subtitle_file_rejects_non_subtitle_extension(self):
        bad = self._write("library/Movie.en.txt")
        self._set_legacy_subtitle(bad)
        res = self.client.get(f"/api/media/{self.media_id}/subtitle-file")
        self.assertEqual(res.status_code, 404)

    def test_verified_routes_reject_unsafe_track_path(self):
        outside = self._write("outside/secret.srt")
        db.upsert_media_subtitle(
            self.media_id, "en", outside, "subtitledb", verified=True, track_kind="full"
        )
        self.assertEqual(
            self.client.get(f"/api/media/{self.media_id}/subtitle-file/en").status_code, 404
        )
        self.assertEqual(
            self.client.get(f"/api/media/{self.media_id}/subtitle-vtt/en").status_code, 404
        )
        payload = self.client.get(f"/api/media/{self.media_id}/web-stream-url").get_json()
        self.assertEqual(payload["subtitles"], [])

    def test_verified_routes_reject_non_subtitle_extension_in_cache(self):
        bad = self._write("cache/subtitles/sub_abc123_en.txt")
        db.upsert_media_subtitle(
            self.media_id, "en", bad, "subtitledb", verified=True, track_kind="full"
        )
        self.assertEqual(
            self.client.get(f"/api/media/{self.media_id}/subtitle-file/en").status_code, 404
        )
        self.assertEqual(
            self.client.get(f"/api/media/{self.media_id}/subtitle-vtt/en").status_code, 404
        )

    def test_verified_routes_serve_sidecar_and_cache_tracks(self):
        sidecar = self._write("library/Movie.en.srt")
        cached = self._write(
            "cache/subtitles/sub_abc123_id.srt",
            body="1\n00:00:01,000 --> 00:00:02,000\nHalo dunia\n",
        )
        db.upsert_media_subtitle(
            self.media_id, "en", sidecar, "local_sidecar", verified=True, track_kind="full"
        )
        db.upsert_media_subtitle(
            self.media_id, "id", cached, "subtitledb", verified=True, track_kind="full"
        )
        res = self.client.get(f"/api/media/{self.media_id}/subtitle-file/en")
        try:
            self.assertEqual(res.status_code, 200)
            self.assertIn("Hello world", res.get_data(as_text=True))
        finally:
            res.close()
        with patch.object(
            routes_media, "_srt_text_to_webvtt", media_payloads._srt_text_to_webvtt, create=True
        ):
            vtt = self.client.get(f"/api/media/{self.media_id}/subtitle-vtt/id")
        self.assertEqual(vtt.status_code, 200)
        self.assertIn("Halo dunia", vtt.get_data(as_text=True))
        payload = self.client.get(f"/api/media/{self.media_id}/web-stream-url").get_json()
        self.assertEqual({row["language"] for row in payload["subtitles"]}, {"en", "id"})


if __name__ == "__main__":
    unittest.main()
