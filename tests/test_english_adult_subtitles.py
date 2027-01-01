"""Tests for English Adult & non-English (Czech) subtitle providers (SubDL & SubtitleCat)."""

import io
import os
import tempfile
import unittest
import zipfile
from unittest import mock

import database_manager as db
import settings_service
import subtitle_engine as sub_eng


def _make_srt_zip(filename: str, body: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(filename, body.encode("utf-8"))
    return buf.getvalue()


class TestEnglishAdultSubtitles(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db = db.DB_PATH
        self._orig_cache = db.CACHE_DIR
        self._orig_sub_cache = sub_eng.SUBTITLE_CACHE_DIR
        db.DB_PATH = os.path.join(self._tmpdir.name, "test.db")
        db.CACHE_DIR = os.path.join(self._tmpdir.name, "cache")
        sub_eng.SUBTITLE_CACHE_DIR = os.path.join(db.CACHE_DIR, "subtitles")
        os.makedirs(sub_eng.SUBTITLE_CACHE_DIR, exist_ok=True)
        db.init_db()
        sub_eng.reset_subtitle_provider_state()

    def tearDown(self):
        db.DB_PATH = self._orig_db
        db.CACHE_DIR = self._orig_cache
        sub_eng.SUBTITLE_CACHE_DIR = self._orig_sub_cache
        self._tmpdir.cleanup()

    def test_english_adult_not_exempt_in_constants_or_timeline(self):
        constants_path = os.path.join(
            os.path.dirname(os.path.dirname(__file__)), "static", "ui", "core", "constants.js"
        )
        with open(constants_path, encoding="utf-8") as fh:
            js_text = fh.read()
        self.assertIn('SUBTITLE_EXEMPT_CATEGORIES = new Set(["indo", "indo_movie"])', js_text)

        mid = db.upsert_media_item(
            {
                "unique_key": "torbox:torrent:77:0",
                "source_type": "cloud",
                "torbox_kind": "torrent",
                "torbox_item_id": "77",
                "torbox_file_id": "0",
                "file_name": "Czech.Harem.Part.1.1080p.mp4",
                "title": "Czech Harem Part 1",
                "content_category": "english_adult",
            }
        )
        events = db.get_media_process_history(mid)
        self.assertTrue(any(ev.get("stage") == "subtitle" and ev.get("status") == "missing" for ev in events))

    def test_subdl_api_fetches_english_adult_czech_subtitle(self):
        srt_text = (
            "1\n00:00:01,000 --> 00:00:03,000\n"
            "The movie and you are here with this love for what they have.\n"
            "2\n00:00:04,000 --> 00:00:06,000\n"
            "From that moment we know your world will not be just about here.\n"
        )
        zip_bytes = _make_srt_zip("Czech.Harem.Part.1.en.srt", srt_text)

        api_resp = mock.MagicMock(
            status_code=200,
            headers={"content-type": "application/json"},
        )
        api_resp.json.return_value = {
            "status": True,
            "subtitles": [
                {"release_name": "Unrelated.Movie.2024", "url": "/subtitle/999.zip"},
                {"release_name": "Czech.Harem.Part.1.1080p", "url": "/subtitle/123.zip"},
            ],
        }
        dl_resp = mock.MagicMock(status_code=200, content=zip_bytes)
        dl_resp.iter_content = None

        item = {
            "id": 1,
            "unique_key": "torbox:torrent:88:0",
            "source_type": "cloud",
            "file_name": "Czech.Harem.Part.1.1080p.mp4",
            "normalized_title": "Czech Harem Part 1",
            "content_category": "english_adult",
        }
        with mock.patch.object(sub_eng, "_search_subtitledb", return_value=None), mock.patch.object(
            sub_eng, "_search_subtitlecat", return_value=None
        ), mock.patch.object(sub_eng.HTTP_SESSION, "get", side_effect=[api_resp, dl_resp]) as m_get, \
                mock.patch.object(sub_eng, "_provided_subtitle_url_is_public", return_value=True):
            res = sub_eng._search_external_subtitle(
                "Czech Harem Part 1",
                "sub_test_czech",
                target_language="en",
                item=item,
                subdl_api_key="subdl-test-key",
            )
        self.assertIsNotNone(res)
        self.assertEqual(res[1], "en")
        self.assertEqual(res[2], "subdl")
        self.assertTrue(os.path.isfile(res[0]))
        self.assertEqual(m_get.call_count, 2)

    def test_english_adult_uses_subtitlecat_before_keyed_providers(self):
        fake_srt = os.path.join(sub_eng.SUBTITLE_CACHE_DIR, "sc_en.srt")
        with open(fake_srt, "w", encoding="utf-8") as fh:
            fh.write("1\n00:00:01,000 --> 00:00:02,000\nHello world\n")

        item = {
            "id": 2,
            "unique_key": "torbox:torrent:89:0",
            "source_type": "cloud",
            "file_name": "Czech.Streets.100.mp4",
            "normalized_title": "Czech Streets 100",
            "content_category": "english_adult",
        }
        with mock.patch.object(sub_eng, "_search_subtitledb", return_value=None), mock.patch.object(
            sub_eng, "_search_subtitlecat", return_value=(fake_srt, "en")
        ) as m_sc:
            res = sub_eng._search_external_subtitle(
                "Czech Streets 100",
                "sub_test_sc",
                target_language="en",
                item=item,
            )
        m_sc.assert_called_once()
        self.assertEqual(res, (fake_srt, "en", "subtitlecat"))

    def test_subdl_api_key_is_secret_and_testable(self):
        self.assertIn("subdl_api_key", db.SECRET_SETTING_KEYS)
        db.save_settings({"subdl_api_key": "secret-subdl-123"})
        self.assertEqual(db.get_settings().get("subdl_api_key"), "secret-subdl-123")

        ok_resp = mock.MagicMock(status_code=200, headers={"content-type": "application/json"})
        ok_resp.json.return_value = {"status": True, "subtitles": []}
        with mock.patch("metadata_engine.HTTP_SESSION.get", return_value=ok_resp):
            verdict = settings_service._probe_api_key("subdl_api_key", "secret-subdl-123")
        self.assertTrue(verdict["valid"])


if __name__ == "__main__":
    unittest.main()
