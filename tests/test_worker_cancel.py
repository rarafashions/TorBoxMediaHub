"""Worker loop boundaries honour Task Monitor cancellation.

Each worker calls ``TASK_MGR.raise_if_cancelled()`` between pages, sites, items
or futures. Saving work stops, already committed rows are kept, and the task is
marked cancelled instead of failed.
"""

import json
import unittest
from unittest.mock import patch

import adult_ds_catalog
import adult_registry
import adult_selected_catalog
import adult_selected
import builtin_retry
import builtin_inspection as builtin
import routes_subtitle_quality
from task_state import TASK_MGR, TaskCancelled


class _CancelledBeforeLoop(unittest.TestCase):
    def setUp(self):
        self.addCleanup(self._drain)

    def _drain(self):
        for task in TASK_MGR.active_tasks():
            TASK_MGR.mark_cancelled(task["task_id"])

    def _start(self, task_type, message):
        self.assertTrue(TASK_MGR.start(task_type, message))
        return TASK_MGR.active_tasks()[0]["task_id"]


class DrunkenSlugCatalogCancelTests(_CancelledBeforeLoop):
    def test_catalog_sync_stops_between_sites_after_cancel(self):
        task_id = self._start("sync_ds_catalog", "Catalog sync")
        synced = []

        def fake_sync_site(site_id, **_kwargs):
            synced.append(site_id)
            TASK_MGR.request_cancel(task_id)
            return {"ok": True, "stored": 1, "added": 1}

        with patch.object(adult_ds_catalog, "_settings_key", return_value="KEY"), \
                patch.object(adult_registry, "SITES", [{"id": "alpha"}, {"id": "beta"}]), \
                patch.object(adult_ds_catalog, "sync_site", side_effect=fake_sync_site), \
                patch.object(adult_ds_catalog.time, "sleep", return_value=None):
            with self.assertRaises(TaskCancelled):
                adult_ds_catalog.sync_all()

        self.assertEqual(synced, ["alpha"])
        self.assertFalse(adult_ds_catalog.sync_status()["running"])
        # The per-module lock is released even on cancellation, so a retry can
        # start immediately instead of waiting for a dead task.
        self.assertTrue(adult_ds_catalog._SYNC_LOCK.acquire(blocking=False))
        adult_ds_catalog._SYNC_LOCK.release()

    def test_selected_keyword_sync_stops_between_cards_after_cancel(self):
        task_id = self._start("sync_selected_keywords", "Selected keyword sync")
        synced = []

        def fake_sync_card(card_id, **_kwargs):
            synced.append(card_id)
            TASK_MGR.request_cancel(task_id)
            return {"ok": True, "stored": 1, "added": 1}

        with patch.object(adult_selected_catalog, "_settings_key", return_value="KEY"), \
                patch.object(adult_selected, "SELECTED_KEYWORDS", [{"id": "one", "keyword": "one"}, {"id": "two", "keyword": "two"}]), \
                patch.object(adult_selected_catalog, "sync_card", side_effect=fake_sync_card):
            with self.assertRaises(TaskCancelled):
                adult_selected_catalog.sync_all()

        self.assertEqual(synced, ["one"])
        self.assertFalse(adult_selected_catalog.sync_status()["running"])


class SubtitleAuditCancelTests(_CancelledBeforeLoop):
    def test_audit_worker_stops_before_the_next_item(self):
        task_id = self._start("subtitle_quality_audit", "Subtitle audit")
        checked = []

        def fake_audit(media_id):
            checked.append(media_id)
            TASK_MGR.request_cancel(task_id)
            return {
                "status": "healthy",
                "verified_track_count": 1,
                "db_has_subtitle": True,
                "title": f"Media {media_id}",
            }

        with patch.object(routes_subtitle_quality, "_audit_one_media_item", side_effect=fake_audit):
            with self.assertRaises(TaskCancelled):
                routes_subtitle_quality._subtitle_quality_audit_worker([11, 12, 13])

        self.assertTrue(checked)
        recent = TASK_MGR.recent_tasks()[0]
        self.assertEqual(recent["task_type"], "subtitle_quality_audit")
        self.assertEqual(recent["status"], "cancelled")


class _FakeRetryConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, *_args, **_kwargs):
        return self

    def fetchall(self):
        return [{
            "id": 7,
            "result_json": json.dumps({"status": "partial", "metadata_sidecars": []}),
        }]


class BuiltinRetryCancelTests(_CancelledBeforeLoop):
    def test_retry_worker_marks_task_cancelled_before_inspection(self):
        task_id = self._start("retry_builtin_cloud", "Retry cloud inspections")
        self.assertTrue(TASK_MGR.request_cancel(task_id))

        with patch.object(builtin_retry.db, "get_connection", return_value=_FakeRetryConnection()), \
                patch.object(builtin_retry.db, "get_settings", return_value={"torbox_api_key": "KEY"}), \
                patch.object(builtin_retry.db, "get_media_item", return_value={"id": 7}), \
                patch.object(builtin, "inspect_cloud", side_effect=AssertionError("inspection must not start")):
            with self.assertRaises(TaskCancelled):
                builtin_retry.retry_failed_cloud_inspections()

        recent = TASK_MGR.recent_tasks()[0]
        self.assertEqual(recent["task_type"], "retry_builtin_cloud")
        self.assertEqual(recent["status"], "cancelled")
        self.assertIn("cancelled", recent["message"].lower())


class WorkerFailureStatusTests(_CancelledBeforeLoop):
    """TB-02: caught worker errors finish as failed, not completed."""

    def test_subtitle_audit_worker_error_marks_task_failed(self):
        self._start("subtitle_quality_audit", "Subtitle audit")
        with patch.object(
            routes_subtitle_quality,
            "_audit_one_media_item",
            side_effect=RuntimeError("audit boom"),
        ):
            routes_subtitle_quality._subtitle_quality_audit_worker([11])
        recent = TASK_MGR.recent_tasks()[0]
        self.assertEqual(recent["status"], "failed")
        self.assertIn("audit boom", recent["error"])
        self.assertIn("Subtitle Quality Audit failed", recent["message"])

    def test_builtin_retry_without_api_key_marks_task_failed(self):
        self._start("retry_builtin_cloud", "Retry cloud inspections")
        with patch.object(builtin_retry.db, "get_connection", return_value=_FakeRetryConnection()), \
                patch.object(builtin_retry.db, "get_settings", return_value={}):
            builtin_retry.retry_failed_cloud_inspections()
        recent = TASK_MGR.recent_tasks()[0]
        self.assertEqual(recent["status"], "failed")
        self.assertIn("TorBox API key is not configured", recent["message"])
        self.assertEqual(TASK_MGR.status().get("running"), False)


if __name__ == "__main__":
    unittest.main()
