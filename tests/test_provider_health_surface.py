"""Provider health must never be disguised as an empty catalog or as Adult.

TMDb/AniList can reject a key, rate-limit, or be unreachable. None of those
outcomes means "this title does not exist": Discovery has to say what happened,
the metadata engine keeps the category it cannot prove, and the row that an old
broken fallback already filed as Adult is only restored after a real match.
"""

import unittest
from unittest.mock import MagicMock, patch

import app as tbh
import database_manager as db
import metadata_engine as meta

TMDB_KEY = "a" * 32
POSTER = {"local_poster_path": None, "poster_status": "missing", "poster_error": "No URL"}

ADULT_FALLBACK_ITEM = {
    "unique_key": "spider-man-repair",
    "file_name": "Spider-Man.Brand.New.Day.2026.PLSUB.1080p.mkv",
    "content_category": "english_adult",
    "metadata_source": "unmatched_adult_fallback",
    "has_metadata": 0,
}


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


def _tmdb_match(**overrides):
    match = {
        "title": "Spider-Man: Brand New Day",
        "series_title": "Spider-Man: Brand New Day",
        "content_category": "general_movie",
        "is_adult": 0,
        "has_metadata": 1,
        "metadata_source": "tmdb",
        "_lookup": {"provider": "tmdb", "status": "metadata_found"},
        "genres": ["Action"],
    }
    match.update(overrides)
    return match


class ProviderUnavailableKeepsCategoryTests(unittest.TestCase):
    def test_rejected_key_never_files_a_new_movie_as_adult(self):
        item = {
            "unique_key": "brand-new-movie",
            "file_name": "Brand New Movie 2026 1080p.mkv",
            "content_category": "general_movie",
        }
        with patch.object(meta, "download_poster_image_result", return_value=POSTER), \
                patch.object(
                    meta.HTTP_SESSION,
                    "get",
                    return_value=FakeResponse(401, {"status_message": "Invalid API key"}),
                ):
            result = meta.enrich_media_item(item, {"tmdb_api_key": "bad-key-1234567890"})
        self.assertEqual(result["content_category"], "general_movie")
        self.assertEqual(result["is_adult"], 0)
        self.assertEqual(result["metadata_source"], "tmdb_unavailable")
        self.assertEqual(result["_lookup"]["status"], "provider_unavailable")
        self.assertEqual(result["_lookup"]["http_status"], 401)

    def test_unreachable_provider_never_files_a_new_series_as_adult(self):
        item = {
            "unique_key": "brand-new-show",
            "file_name": "Brand New Show S01E02 1080p.mkv",
            "content_category": "tv_show",
        }
        with patch.object(meta, "download_poster_image_result", return_value=POSTER), \
                patch.object(meta.HTTP_SESSION, "get", side_effect=RuntimeError("offline")):
            result = meta.enrich_media_item(item, {"tmdb_api_key": "bad-key-1234567890"})
        self.assertEqual(int(result["is_adult"]), 0)
        self.assertEqual(result["metadata_source"], "tmdb_unavailable")

    def test_healthy_provider_without_match_keeps_the_legacy_adult_fallback(self):
        item = {
            "unique_key": "obscure",
            "file_name": "Some Obscure Film 2019 720p.mkv",
            "content_category": "general_movie",
        }
        with patch.object(meta, "download_poster_image_result", return_value=POSTER), \
                patch.object(meta, "_fetch_tmdb_metadata", return_value=None):
            result = meta.enrich_media_item(item, {"tmdb_api_key": "valid-key"})
        self.assertEqual(result["content_category"], "english_adult")
        self.assertEqual(result["metadata_source"], "unmatched_adult_fallback")


class AdultFallbackRepairTests(unittest.TestCase):
    def test_real_match_restores_the_movie_category(self):
        with patch.object(meta, "download_poster_image_result", return_value=POSTER), \
                patch.object(meta, "_fetch_tmdb_metadata", return_value=_tmdb_match()):
            result = meta.enrich_media_item(ADULT_FALLBACK_ITEM, {"tmdb_api_key": "valid-key"})
        self.assertEqual(result["content_category"], "general_movie")
        self.assertEqual(result["is_adult"], 0)
        self.assertEqual(result["metadata_source"], "provider_match_repair")
        self.assertTrue(result["_lookup"].get("repair"))

    def test_still_unavailable_provider_keeps_the_adult_category(self):
        with patch.object(meta, "download_poster_image_result", return_value=POSTER), \
                patch.object(
                    meta.HTTP_SESSION,
                    "get",
                    return_value=FakeResponse(401, {"status_message": "Invalid API key"}),
                ):
            result = meta.enrich_media_item(ADULT_FALLBACK_ITEM, {"tmdb_api_key": "bad-key-1234567890"})
        self.assertEqual(result["content_category"], "english_adult")
        self.assertEqual(result["is_adult"], 1)
        self.assertEqual(result["metadata_source"], "unmatched_adult_fallback")
        self.assertEqual(result["_lookup"]["status"], "provider_unavailable")

    def test_parser_evidence_is_never_re_queried_as_a_movie(self):
        item = {
            "unique_key": "adult-scene",
            "file_name": "Massage Gone Squirt 1080p.mkv",
            "content_category": "english_adult",
            "metadata_source": "adult_scene_parser",
        }
        with patch.object(meta, "download_poster_image_result", return_value=POSTER), \
                patch.object(meta, "_fetch_tmdb_metadata") as tmdb_lookup:
            result = meta.enrich_media_item(item, {"tmdb_api_key": "valid-key"})
        self.assertEqual(result["content_category"], "english_adult")
        self.assertEqual(result["is_adult"], 1)
        tmdb_lookup.assert_not_called()

    def test_not_found_provider_status_is_not_a_hard_failure(self):
        self.assertFalse(
            meta._provider_hard_failure(
                [{"provider": "tmdb", "status": "http_error", "http_status": 404}]
            )
        )


class DiscoveryErrorSurfaceTests(unittest.TestCase):
    def setUp(self):
        cache = patch.dict(tbh._DISCOVER_CACHE, {}, clear=True)
        cache.start()
        self.addCleanup(cache.stop)

    def test_rejected_tmdb_key_is_reported_and_not_cached(self):
        client = tbh.app.test_client()
        with patch.object(db, "get_settings", return_value={"tmdb_api_key": TMDB_KEY}), \
                patch.object(
                    meta.HTTP_SESSION,
                    "get",
                    return_value=FakeResponse(401, {"status_message": "Invalid API key"}),
                ):
            body = client.get(
                "/api/discover?category=general_movie&feed=trending&limit=5"
            ).get_json()
        self.assertFalse(body["ok"])
        self.assertIn("401", body["error"])
        self.assertIn("TMDb", body["error"])
        self.assertEqual(body["count"], 0)
        self.assertEqual(body["results"], [])
        self.assertEqual(tbh._DISCOVER_CACHE, {})

    def test_rate_limited_anilist_is_reported(self):
        client = tbh.app.test_client()
        with patch.object(db, "get_settings", return_value={"tmdb_api_key": TMDB_KEY}), \
                patch.object(meta.HTTP_SESSION, "post", return_value=FakeResponse(429)):
            body = client.get(
                "/api/discover?category=anime&feed=trending&limit=5"
            ).get_json()
        self.assertFalse(body["ok"])
        self.assertIn("429", body["error"])

    def test_missing_tmdb_key_is_explained_in_indonesian(self):
        client = tbh.app.test_client()
        with patch.object(db, "get_settings", return_value={}):
            resp = client.get("/api/discover?category=general_movie&limit=5")
        body = resp.get_json()
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(body["ok"])
        self.assertIn("belum diatur", body["error"])


class SettingsKeyValidationTests(unittest.TestCase):
    def test_short_tmdb_key_is_rejected_before_saving(self):
        client = tbh.app.test_client()
        save = MagicMock(return_value={"ok": True})
        with patch.object(db, "save_settings", save):
            resp = client.post("/api/settings", json={"tmdb_api_key": "short"})
        self.assertEqual(resp.status_code, 400)
        body = resp.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("terlalu pendek", body["error"])
        save.assert_not_called()

    def test_rejected_torbox_key_is_not_saved(self):
        client = tbh.app.test_client()
        save = MagicMock(return_value={"ok": True})
        with patch.object(db, "save_settings", save), \
                patch.object(
                    meta.HTTP_SESSION, "get", return_value=FakeResponse(401, {"error": "bad key"})
                ):
            resp = client.post("/api/settings", json={"torbox_api_key": "b" * 36})
        self.assertEqual(resp.status_code, 400)
        self.assertFalse(resp.get_json()["ok"])
        save.assert_not_called()

    def test_valid_key_is_saved_without_warning(self):
        client = tbh.app.test_client()
        with patch.object(db, "save_settings", return_value={"ok": True}) as save, \
                patch.object(db, "get_subtitle_preferences", return_value={}), \
                patch.object(db, "get_connection") as conn, \
                patch.object(meta.HTTP_SESSION, "get", return_value=FakeResponse(200, {})):
            conn.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = (0,)
            resp = client.post("/api/settings", json={"tmdb_api_key": TMDB_KEY})
        body = resp.get_json()
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["warnings"], [])
        self.assertEqual(body["repair_hint"], "")
        save.assert_called_once()

    def test_valid_key_reports_pending_fallback_rows(self):
        client = tbh.app.test_client()
        with patch.object(db, "save_settings", return_value={"ok": True}), \
                patch.object(db, "get_subtitle_preferences", return_value={}), \
                patch.object(db, "get_connection") as conn, \
                patch.object(meta.HTTP_SESSION, "get", return_value=FakeResponse(200, {})):
            conn.return_value.__enter__.return_value.execute.return_value.fetchone.return_value = (101,)
            body = client.post("/api/settings", json={"tmdb_api_key": TMDB_KEY}).get_json()
        self.assertIn("101", body["repair_hint"])
        self.assertIn("Enrich", body["repair_hint"])

    def test_probe_endpoint_reports_rejected_key(self):
        client = tbh.app.test_client()
        with patch.object(meta.HTTP_SESSION, "get", return_value=FakeResponse(401)):
            body = client.post(
                "/api/settings/test-key",
                json={"setting": "tmdb_api_key", "value": "x" * 32},
            ).get_json()
        self.assertTrue(body["ok"])
        self.assertFalse(body["valid"])
        self.assertIn("401", body["message"])

    def test_probe_endpoint_accepts_a_working_torbox_key(self):
        client = tbh.app.test_client()
        with patch.object(meta.HTTP_SESSION, "get", return_value=FakeResponse(200, {})):
            body = client.post(
                "/api/settings/test-key",
                json={"setting": "torbox_api_key", "value": "c" * 36},
            ).get_json()
        self.assertTrue(body["valid"])

    def test_masked_settings_exposes_only_key_length(self):
        with patch.object(db, "get_settings", return_value={"tmdb_api_key": TMDB_KEY}):
            masked = db.get_masked_settings()
        self.assertEqual(masked["tmdb_api_key_length"], len(TMDB_KEY))
        self.assertNotIn(TMDB_KEY, str(masked))


if __name__ == "__main__":
    unittest.main()