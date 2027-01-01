"""Regression tests for closing remaining Agent 1 audit gaps.

Covers TB-04 structured worker summaries, SL-01 scan-local cancellation and
subtitle provider/audit fixes (SS-01, SS-03, SS-05/SS-06).
"""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import database_manager as db
import library_workers
import metadata_engine as meta_eng
import routes_subtitle_quality
import subtitle_engine as sub_eng
from task_state import TASK_MGR, TaskCancelled


class _FakeResp:
    def __init__(self, status_code=200, text="", content=b"", headers=None):
        self.status_code = status_code
        self.text = text
        self.content = content
        self.headers = headers or {}


class WorkerSummaryTests(unittest.TestCase):
    def test_scan_local_without_folders_returns_summary(self):
        manager = MagicMock()
        manager.cancellation_requested.return_value = False
        with patch.object(library_workers, "TASK_MGR", manager), \
                patch.object(library_workers.db, "get_settings", return_value={"local_scan_paths": "[]"}):
            result = library_workers._scan_local_folders_worker()
        self.assertEqual(result["task"], "scan_local")
        self.assertEqual(result["processed"], 0)
        self.assertIn("summary", result)
        manager.finish.assert_called_once()

    def test_naming_classification_worker_returns_summary(self):
        manager = MagicMock()
        counted = {"classified": 2, "review": 1, "skipped": 3}
        with patch.object(library_workers, "TASK_MGR", manager), \
                patch.object(library_workers, "_run_classification_pass", return_value=counted):
            result = library_workers._naming_classification_worker()
        self.assertEqual(result["task"], "naming_classification")
        self.assertEqual(result["classified"], 2)
        self.assertEqual(result["skipped"], 3)
        self.assertIn("summary", result)
        manager.finish.assert_called_once()

    def test_batch_enrich_worker_returns_summary(self):
        manager = MagicMock()
        manager.cancellation_requested.return_value = False
        with patch.object(library_workers, "TASK_MGR", manager), \
                patch.object(library_workers, "_enrich_ids_internal", return_value=2) as enrich, \
                patch("artists_service.sync_artists_safe"):
            result = library_workers._batch_enrich_worker(force=False, media_ids=[1, 2])
        enrich.assert_called_once_with([1, 2], force=False)
        self.assertEqual(result["task"], "batch_enrich")
        self.assertEqual(result["processed"], 2)
        self.assertEqual(result["total"], 2)
        self.assertFalse(result["cancelled"])
        self.assertIn("summary", result)

    def test_batch_subtitle_worker_returns_summary(self):
        manager = MagicMock()
        with patch.object(library_workers, "TASK_MGR", manager), \
                patch.object(
                    library_workers,
                    "_execute_subtitle_batch",
                    return_value={"processed": 1, "total": 2, "summary": "Subtitle done."},
                ):
            result = library_workers._batch_subtitle_worker(media_ids=[1])
        self.assertEqual(result["task"], "batch_subtitle")
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["summary"], "Subtitle done.")
        manager.finish.assert_called_once_with("Subtitle done.")

    def test_subtitle_quality_worker_returns_summary(self):
        manager = MagicMock()
        audited = {
            "status": "healthy",
            "verified_track_count": 1,
            "db_has_subtitle": True,
            "title": "Fixture",
        }
        with patch.object(routes_subtitle_quality, "TASK_MGR", manager), \
                patch.object(routes_subtitle_quality, "_audit_one_media_item", return_value=audited):
            result = routes_subtitle_quality._subtitle_quality_audit_worker([1])
        self.assertEqual(result["task"], "subtitle_quality_audit")
        self.assertTrue(result["ok"])
        self.assertEqual(result["audited"], 1)
        self.assertEqual(result["counts"]["healthy"], 1)


class ScanLocalCancelTests(unittest.TestCase):
    def test_scan_local_raises_when_cancelled_during_walk(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "fixture.mp4"), "wb") as handle:
                handle.write(b"x")
            started = TASK_MGR.start("scan_local", "Scan")
            self.assertTrue(started)
            task_id = TASK_MGR.active_tasks()[0]["task_id"]
            TASK_MGR.request_cancel(task_id)
            try:
                with patch.object(
                    library_workers.db,
                    "get_settings",
                    return_value={"local_scan_paths": f'["{tmp.replace(chr(92), "/")}"]'},
                ):
                    with self.assertRaises(TaskCancelled):
                        library_workers._scan_local_folders_worker()
            finally:
                for task in TASK_MGR.active_tasks():
                    TASK_MGR.mark_cancelled(task["task_id"])


class SubtitleCacheDirTests(unittest.TestCase):
    def test_cache_dir_follows_db_cache_dir_and_creates_lazily(self):
        with tempfile.TemporaryDirectory() as tmp:
            old_cache = db.CACHE_DIR
            old_sub = sub_eng.SUBTITLE_CACHE_DIR
            try:
                db.CACHE_DIR = tmp
                sub_eng.SUBTITLE_CACHE_DIR = sub_eng._DEFAULT_SUBTITLE_CACHE_DIR
                expected = os.path.join(tmp, "subtitles")
                self.assertEqual(sub_eng.subtitle_cache_dir(), expected)
                self.assertFalse(os.path.exists(expected))
                saved = sub_eng._save_subtitle_bytes(
                    b"1\n00:00:01,000 --> 00:00:02,000\nHello world.\n",
                    "fixture_en",
                )
                self.assertTrue(saved)
                self.assertEqual(os.path.dirname(saved), expected)
                self.assertTrue(os.path.isfile(saved))
            finally:
                db.CACHE_DIR = old_cache
                sub_eng.SUBTITLE_CACHE_DIR = old_sub


class _FakeHttpResp:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload


class TmdbRateGateTests(unittest.TestCase):
    def setUp(self):
        meta_eng._tmdb_rate_gate.reset()
        self.addCleanup(meta_eng._tmdb_rate_gate.reset)

    def test_429_sets_global_cooldown_and_skips_further_calls(self):
        diagnostics = []
        first_get = MagicMock(
            return_value=_FakeHttpResp(429, headers={"Retry-After": "30"})
        )
        with patch.object(meta_eng.HTTP_SESSION, "get", first_get):
            result = meta_eng._fetch_tmdb_metadata(
                "Fixture Film", "key", diagnostics=diagnostics
            )
        self.assertIsNone(result)
        self.assertTrue(
            any(
                d.get("status") == "rate_limited" and d.get("http_status") == 429
                for d in diagnostics
            )
        )
        second_get = MagicMock(return_value=_FakeHttpResp(200, {"results": []}))
        diagnostics2 = []
        with patch.object(meta_eng.HTTP_SESSION, "get", second_get):
            result2 = meta_eng._fetch_tmdb_metadata(
                "Another Film", "key", diagnostics=diagnostics2
            )
        self.assertIsNone(result2)
        second_get.assert_not_called()
        self.assertTrue(
            any(
                d.get("status") == "rate_limited"
                and int(d.get("retry_after_seconds") or 0) > 0
                for d in diagnostics2
            )
        )

    def test_successful_tmdb_fetch_still_works_after_reset(self):
        search_item = {
            "id": 55,
            "title": "Fixture Film",
            "release_date": "2025-01-01",
            "poster_path": "/p.jpg",
            "vote_average": 7.0,
        }
        detail = _FakeHttpResp(
            200,
            {
                "id": 55,
                "title": "Fixture Film",
                "release_date": "2025-01-01",
                "runtime": 100,
                "overview": "x",
                "poster_path": "/p.jpg",
                "vote_average": 7.0,
                "credits": {"crew": [], "cast": []},
                "release_dates": {"results": []},
                "videos": {"results": []},
                "production_companies": [],
                "genres": [],
            },
        )

        def fake_get(url, **_kwargs):
            if "/search/" in url:
                return _FakeHttpResp(200, {"results": [search_item]})
            return detail

        diagnostics = []
        with patch.object(meta_eng.HTTP_SESSION, "get", side_effect=fake_get) as get:
            result = meta_eng._fetch_tmdb_metadata(
                "Fixture Film", "key", year=2025, diagnostics=diagnostics
            )
        self.assertIsNotNone(result)
        self.assertEqual(result.get("tmdb_id"), 55)
        self.assertGreaterEqual(get.call_count, 2)
        self.assertFalse(
            any(d.get("status") == "rate_limited" for d in diagnostics)
        )


class ScanLocalRootValidationTests(unittest.TestCase):
    def test_normalize_scan_roots_dedupes_and_rejects_unsafe_roots(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryDirectory() as data_root:
            old_data = db.DATA_DIR
            old_backup = db.BACKUP_DIR
            old_cache = db.CACHE_DIR
            old_playlist = db.PLAYLIST_DIR
            try:
                db.DATA_DIR = data_root
                db.CACHE_DIR = os.path.join(data_root, "cache")
                db.BACKUP_DIR = os.path.join(data_root, "backups")
                db.PLAYLIST_DIR = os.path.join(data_root, "playlists")
                drive_root = "C:\\" if os.name == "nt" else "/"
                raw_paths = [
                    tmp,
                    tmp + os.sep,
                    os.path.normcase(tmp),
                    data_root,
                    os.path.join(data_root, "cache"),
                    os.path.join(tmp, "missing"),
                    "   ",
                    "",
                    123,
                    drive_root,
                ]
                valid, warnings = library_workers._normalize_scan_roots(raw_paths)
                self.assertEqual(valid, [os.path.abspath(os.path.normpath(tmp))])
                self.assertTrue(any("rejected" in w for w in warnings))
                self.assertTrue(any("unavailable" in w for w in warnings))
            finally:
                db.DATA_DIR = old_data
                db.BACKUP_DIR = old_backup
                db.CACHE_DIR = old_cache
                db.PLAYLIST_DIR = old_playlist


class SubtitleFixTests(unittest.TestCase):
    def test_downloaded_audit_is_fail_closed_for_missing_or_broken_audit(self):
        self.assertFalse(sub_eng._downloaded_subtitle_passes_audit("", "en"))
        self.assertFalse(
            sub_eng._downloaded_subtitle_passes_audit(os.path.join(tempfile.gettempdir(), "missing-xyz.srt"), "en")
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "sample.srt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write("1\n00:00:01,000 --> 00:00:02,000\nHello world.\n")
            with patch("subtitle_quality_audit.audit_subtitle_file", side_effect=RuntimeError("boom")):
                self.assertFalse(sub_eng._downloaded_subtitle_passes_audit(path, "en"))

    def test_subdl_failure_uses_supported_kwargs(self):
        response = _FakeResp(status_code=429, headers={"Retry-After": "30"})
        with patch.object(sub_eng, "_provider_cooldown_remaining", return_value=0), \
                patch.object(sub_eng.HTTP_SESSION, "get", return_value=response), \
                patch.object(sub_eng, "record_subtitle_provider_failure") as record:
            result = sub_eng._search_subdl_api("Fixture", "Fixture", subdl_api_key="key")
        self.assertIsNone(result)
        record.assert_called_once()
        kwargs = record.call_args.kwargs
        self.assertEqual(kwargs.get("status"), 429)
        self.assertIn("message", kwargs)
        self.assertIn("retry_after", kwargs)
        self.assertNotIn("detail", kwargs)
        self.assertNotIn("cooldown", kwargs)

    def test_subtitlecat_result_must_pass_download_audit(self):
        search_html = (
            '<table class="sub-table"><tbody><tr><td>'
            '<a href="/sub/fixture">MIDV-123 Release</a></td></tr></tbody></table>'
        )
        detail_html = '<a class="green-link" href="/dl/fixture_en.srt">English</a>'
        responses = [
            _FakeResp(status_code=200, text=search_html),
            _FakeResp(status_code=200, text=detail_html),
            _FakeResp(status_code=200, content=b"1\n00:00:01,000 --> 00:00:02,000\nHello\n"),
        ]
        with patch.object(sub_eng.HTTP_SESSION, "get", side_effect=responses), \
                patch.object(sub_eng, "_provided_subtitle_url_is_public", return_value=True), \
                patch.object(sub_eng, "_detect_lang_from_name", side_effect=lambda t: "en" if "en" in t.lower() else ""), \
                patch.object(sub_eng, "_save_subtitle_bytes", return_value="/tmp/fixture_en.srt"), \
                patch.object(sub_eng, "_downloaded_subtitle_passes_audit", return_value=False):
            self.assertIsNone(sub_eng._search_subtitlecat("MIDV-123", "fixture", "en"))
        responses = [
            _FakeResp(status_code=200, text=search_html),
            _FakeResp(status_code=200, text=detail_html),
            _FakeResp(status_code=200, content=b"1\n00:00:01,000 --> 00:00:02,000\nHello\n"),
        ]
        with patch.object(sub_eng.HTTP_SESSION, "get", side_effect=responses), \
                patch.object(sub_eng, "_provided_subtitle_url_is_public", return_value=True), \
                patch.object(sub_eng, "_detect_lang_from_name", side_effect=lambda t: "en" if "en" in t.lower() else ""), \
                patch.object(sub_eng, "_save_subtitle_bytes", return_value="/tmp/fixture_en.srt"), \
                patch.object(sub_eng, "_downloaded_subtitle_passes_audit", return_value=True):
            self.assertEqual(
                sub_eng._search_subtitlecat("MIDV-123", "fixture", "en"),
                ("/tmp/fixture_en.srt", "en"),
            )


if __name__ == "__main__":
    unittest.main()
