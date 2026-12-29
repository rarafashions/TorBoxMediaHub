"""Regression tests for closing remaining Agent 1 audit gaps.

Covers TB-04 structured worker summaries, SL-01 scan-local cancellation and
subtitle provider/audit fixes (SS-01, SS-03, SS-05/SS-06).
"""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import library_workers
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
                patch.object(sub_eng, "_detect_lang_from_name", side_effect=lambda t: "en" if "en" in t.lower() else ""), \
                patch.object(sub_eng, "_save_subtitle_bytes", return_value="/tmp/fixture_en.srt"), \
                patch.object(sub_eng, "_downloaded_subtitle_passes_audit", return_value=True):
            self.assertEqual(
                sub_eng._search_subtitlecat("MIDV-123", "fixture", "en"),
                ("/tmp/fixture_en.srt", "en"),
            )


if __name__ == "__main__":
    unittest.main()
