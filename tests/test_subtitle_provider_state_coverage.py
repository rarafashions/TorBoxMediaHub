"""SUB-10: SubtitleCat/SubDL provider state, labels, and failure diagnostics."""

import unittest
from unittest.mock import patch

import requests

import app as tbh
import dual_subtitle_engine as dual_subs
import routes_media
import subtitle_engine as sub_eng
from task_state import BackgroundTaskManager


class _FakeResponse:
    def __init__(self, status_code=200, text="", headers=None, payload=None):
        self.status_code = status_code
        self.text = text
        self.headers = headers or {}
        self._payload = payload if payload is not None else {}

    def json(self):
        return self._payload


class SubtitleProviderStateCoverageTests(unittest.TestCase):
    def setUp(self):
        sub_eng.reset_subtitle_provider_state()
        self.addCleanup(sub_eng.reset_subtitle_provider_state)

    def _state(self, provider):
        rows = {row["provider"]: row for row in sub_eng.subtitle_provider_states()}
        return rows.get(provider)

    def test_provider_labels_cover_every_subtitle_provider(self):
        for name in ("SubtitleDB", "OpenSubtitles", "SubDL", "SubtitleCat"):
            self.assertEqual(sub_eng.SUBTITLE_PROVIDER_LABELS.get(name), name)
        sub_eng.record_subtitle_provider_ok("SubDL")
        sub_eng.record_subtitle_provider_failure("SubtitleCat", status=500, message="HTTP 500")
        self.assertEqual(self._state("SubDL")["label"], "SubDL")
        self.assertEqual(self._state("SubtitleCat")["label"], "SubtitleCat")
        self.assertEqual(dual_subs.subtitle_source_label("subdl"), "SubDL")
        self.assertEqual(dual_subs.subtitle_source_label("subtitlecat"), "SubtitleCat")

    def test_subtitlecat_no_match_records_ok_state(self):
        response = _FakeResponse(status_code=200, text="<html><body>No results</body></html>")
        diagnostics = []
        item = {"content_category": "english_adult", "file_name": "Scene.mkv"}
        with patch.object(sub_eng, "_search_subtitledb", return_value=None), \
                patch.object(sub_eng.HTTP_SESSION, "get", return_value=response) as get:
            result = sub_eng._search_external_subtitle(
                "Scene", "fixture", target_language="en", item=item,
                diagnostics=diagnostics,
            )
            row = self._state("SubtitleCat")
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 1)
        self.assertIn("subtitlecat_no_match", diagnostics)
        self.assertEqual(row["status"], "ok")
        self.assertEqual(row["label"], "SubtitleCat")
        self.assertEqual(row["http_status"], 200)

    def test_subtitlecat_429_starts_cooldown_and_skips_next_request(self):
        response = _FakeResponse(status_code=429, headers={"Retry-After": "45"})
        diagnostics = []
        with patch.object(sub_eng.HTTP_SESSION, "get", return_value=response) as get:
            result = sub_eng._search_subtitlecat(
                "MIDV-123", "fixture", "en", diagnostics=diagnostics
            )
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 1)
        self.assertIn("subtitlecat_rate_limited", diagnostics)
        row = self._state("SubtitleCat")
        self.assertEqual(row["status"], "cooling_down")
        self.assertEqual(row["http_status"], 429)
        self.assertGreater(row["retry_after_seconds"], 0)
        self.assertLessEqual(row["retry_after_seconds"], 45)

        diagnostics_again = []
        with patch.object(sub_eng.HTTP_SESSION, "get") as get_again:
            result = sub_eng._search_subtitlecat(
                "MIDV-123", "fixture", "en", diagnostics=diagnostics_again
            )
        self.assertIsNone(result)
        get_again.assert_not_called()
        self.assertIn("subtitlecat_cooling_down", diagnostics_again)

    def test_subtitlecat_http_error_and_exception_record_error_state(self):
        diagnostics = []
        with patch.object(
            sub_eng.HTTP_SESSION, "get",
            return_value=_FakeResponse(status_code=503, text="unavailable"),
        ):
            result = sub_eng._search_subtitlecat(
                "MIDV-123", "fixture", "en", diagnostics=diagnostics
            )
        self.assertIsNone(result)
        self.assertIn("subtitlecat_error", diagnostics)
        row = self._state("SubtitleCat")
        self.assertEqual(row["status"], "error")
        self.assertEqual(row["http_status"], 503)

        sub_eng.reset_subtitle_provider_state()
        diagnostics = []
        with patch.object(
            sub_eng.HTTP_SESSION, "get",
            side_effect=requests.ConnectionError("offline"),
        ):
            result = sub_eng._search_subtitlecat(
                "MIDV-123", "fixture", "en", diagnostics=diagnostics
            )
        self.assertIsNone(result)
        self.assertIn("subtitlecat_error", diagnostics)
        row = self._state("SubtitleCat")
        self.assertEqual(row["status"], "error")
        self.assertIn("ConnectionError", row["message"])

    def test_external_search_reports_subtitlecat_failure_as_provider_error(self):
        response = _FakeResponse(status_code=429, headers={"Retry-After": "30"})
        diagnostics = []
        item = {"content_category": "english_adult", "file_name": "Scene.mkv"}
        with patch.object(sub_eng, "_search_subtitledb", return_value=None), \
                patch.object(sub_eng.HTTP_SESSION, "get", return_value=response):
            with self.assertRaises(sub_eng.SubtitleProviderError):
                sub_eng._search_external_subtitle(
                    "Scene", "fixture", target_language="en", item=item,
                    diagnostics=diagnostics,
                )
        self.assertIn("subtitlecat_rate_limited", diagnostics)
        self.assertNotIn("subtitlecat_no_match", diagnostics)

    def test_jav_fetch_raises_when_subtitlecat_rate_limited(self):
        item = {
            "id": 1, "unique_key": "jav:state-coverage", "source_type": "remote",
            "content_category": "jav", "code_id": "MIDV-123", "title": "Fixture",
        }
        response = _FakeResponse(status_code=429, headers={"Retry-After": "30"})
        diagnostics = []
        with patch.object(sub_eng.HTTP_SESSION, "get", return_value=response), \
                patch.object(sub_eng, "_search_external_subtitle", return_value=None):
            with self.assertRaises(sub_eng.SubtitleProviderError):
                sub_eng.fetch_subtitle_for_language(
                    item, "en", available_tracks=[], diagnostics=diagnostics
                )
        self.assertIn("subtitlecat_rate_limited", diagnostics)
        self.assertIn("provider_error", diagnostics)
        self.assertNotIn("subtitlecat_no_match", diagnostics)
        self.assertEqual(self._state("SubtitleCat")["status"], "cooling_down")

    def test_jav_fetch_raises_without_caller_diagnostics(self):
        item = {
            "id": 2, "unique_key": "jav:state-coverage-2", "source_type": "remote",
            "content_category": "jav", "code_id": "MIDV-456", "title": "Fixture",
        }
        response = _FakeResponse(status_code=500, text="error")
        with patch.object(sub_eng.HTTP_SESSION, "get", return_value=response), \
                patch.object(sub_eng, "_search_external_subtitle", return_value=None):
            with self.assertRaises(sub_eng.SubtitleProviderError):
                sub_eng.fetch_subtitle_for_language(item, "en", available_tracks=[])
        self.assertEqual(self._state("SubtitleCat")["status"], "error")

    def test_legacy_jav_fetch_raises_when_subtitlecat_fails(self):
        item = {
            "id": 3, "unique_key": "jav:state-coverage-3", "source_type": "remote",
            "content_category": "jav", "code_id": "MIDV-789", "title": "Fixture",
        }
        response = _FakeResponse(status_code=429, headers={"Retry-After": "30"})
        diagnostics = []
        with patch.object(sub_eng, "check_embedded_subtitle", return_value=None), \
                patch.object(sub_eng.HTTP_SESSION, "get", return_value=response) as get, \
                patch.object(sub_eng, "_search_external_subtitle", return_value=None):
            with self.assertRaises(sub_eng.SubtitleProviderError):
                sub_eng.fetch_subtitle_for_item(item, diagnostics=diagnostics)
        self.assertEqual(get.call_count, 1)
        self.assertIn("subtitlecat_rate_limited", diagnostics)
        self.assertIn("provider_error", diagnostics)

    def test_subdl_cooling_down_reports_diagnostic_and_skips_request(self):
        sub_eng.record_subtitle_provider_failure("SubDL", status=429, retry_after=120)
        diagnostics = []
        with patch.object(sub_eng.HTTP_SESSION, "get") as get:
            result = sub_eng._search_subdl_api(
                "Fixture", "fixture", target_language="en",
                subdl_api_key="key", diagnostics=diagnostics,
            )
        self.assertIsNone(result)
        get.assert_not_called()
        self.assertIn("subdl_cooling_down", diagnostics)
        row = self._state("SubDL")
        self.assertEqual(row["status"], "cooling_down")
        self.assertEqual(row["label"], "SubDL")

        external_diagnostics = []
        with patch.object(sub_eng, "_search_subtitledb", return_value=None), \
                patch.object(sub_eng.HTTP_SESSION, "get") as get_again:
            with self.assertRaises(sub_eng.SubtitleProviderError):
                sub_eng._search_external_subtitle(
                    "Fixture", "fixture", target_language="en",
                    item={"content_category": "general_movie"},
                    subdl_api_key="key", diagnostics=external_diagnostics,
                )
        get_again.assert_not_called()
        self.assertIn("subdl_cooling_down", external_diagnostics)

    def test_subdl_exception_records_error_state(self):
        diagnostics = []
        with patch.object(
            sub_eng.HTTP_SESSION, "get",
            side_effect=requests.ConnectionError("offline"),
        ):
            result = sub_eng._search_subdl_api(
                "Fixture", "fixture", target_language="en",
                subdl_api_key="key", diagnostics=diagnostics,
            )
        self.assertIsNone(result)
        self.assertIn("subdl_error", diagnostics)
        row = self._state("SubDL")
        self.assertEqual(row["status"], "error")
        self.assertIn("ConnectionError", row["message"])

    def test_failed_route_payload_includes_subtitlecat_provider_state(self):
        manager = BackgroundTaskManager()
        client = tbh.app.test_client()
        item = {
            "id": 1,
            "unique_key": "torbox:torrent:1:0",
            "file_name": "MIDV-123.mkv",
            "title": "Fixture",
            "source_type": "cloud",
            "content_category": "jav",
            "code_id": "MIDV-123",
            "classification_status": "classified",
        }

        def fake_fetch(_item, _language, **kwargs):
            sub_eng.record_subtitle_provider_failure(
                "SubtitleCat", status=429, message="Rate limited", retry_after=30
            )
            if kwargs.get("diagnostics") is not None:
                kwargs["diagnostics"].append("subtitlecat_rate_limited")
            raise sub_eng.SubtitleProviderError(
                "A subtitle provider is temporarily unavailable; try again later."
            )

        with patch.object(routes_media, "TASK_MGR", manager), \
                patch.object(routes_media.db, "get_media_item", return_value=dict(item)), \
                patch.object(routes_media.db, "get_media_subtitles", return_value=[]), \
                patch.object(routes_media, "_restore_roxxy_manifest_provenance", side_effect=lambda it: it), \
                patch.object(routes_media.db, "get_settings", return_value={}), \
                patch.object(routes_media.sub_eng, "fetch_subtitle_for_language", side_effect=fake_fetch), \
                patch.object(routes_media.db, "record_media_process_event"):
            response = client.post("/api/media/1/subtitle/en")
        self.assertEqual(response.status_code, 503)
        body = response.get_json()
        rows = {row["provider"]: row for row in body["providers"]}
        self.assertEqual(rows["SubtitleCat"]["status"], "cooling_down")
        self.assertEqual(rows["SubtitleCat"]["label"], "SubtitleCat")


if __name__ == "__main__":
    unittest.main()
