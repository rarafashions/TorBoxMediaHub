"""Task registry v2: multi-task policy, thread binding, cancel, compatibility."""

import threading
import time
import unittest
from unittest.mock import patch

import job_registry
from task_state import (
    BackgroundTaskManager,
    CANCELLABLE_TASK_TYPES,
    HEAVY_TASK_TYPES,
    LIGHT_TASK_TYPES,
    TASK_LABELS,
    TaskCancelled,
    task_label,
)


class TaskRegistryTests(unittest.TestCase):
    def setUp(self):
        self.mgr = BackgroundTaskManager()
        self.addCleanup(self._drain)

    def _drain(self):
        for task in self.mgr.active_tasks():
            self.mgr.mark_cancelled(task["task_id"])

    def test_duplicate_task_type_is_rejected(self):
        self.assertTrue(self.mgr.start("batch_enrich", "Running"))
        self.assertFalse(self.mgr.start("batch_enrich", "Duplicate"))
        self.assertEqual(self.mgr.active_conflict("batch_enrich")["task_type"], "batch_enrich")

    def test_heavy_tasks_are_mutually_exclusive(self):
        self.assertTrue(self.mgr.start("scan_local", "Scan"))
        self.assertFalse(self.mgr.start("sync_torbox", "Sync"))

    def test_legacy_classify_pending_alias_is_canonicalized(self):
        self.assertTrue(self.mgr.start("classify_pending", "Reclassify"))
        active = self.mgr.active_tasks()[0]
        self.assertEqual(active["task_type"], "naming_classification")
        self.assertEqual(active["label"], "Reclassify pending")
        self.assertFalse(self.mgr.start("naming_classification", "Duplicate"))
        conflict = self.mgr.active_conflict("classify_pending")
        self.assertEqual(conflict["task_type"], "naming_classification")

    def test_batch_reclassify_is_not_in_the_task_catalog(self):
        self.assertNotIn("batch_reclassify", HEAVY_TASK_TYPES)
        self.assertNotIn("batch_reclassify", CANCELLABLE_TASK_TYPES)
        self.assertNotIn("batch_reclassify", TASK_LABELS)

    def test_fail_finalizes_the_active_task_as_failed(self):
        self.assertTrue(self.mgr.start("naming_classification", "Reclassify"))
        self.mgr.fail("Classification failed: boom")
        self.assertFalse(self.mgr.running)
        recent = self.mgr.recent_tasks()[0]
        self.assertEqual(recent["status"], "failed")
        self.assertIn("Classification failed: boom", recent["error"])
        self.assertEqual(recent["message"], "Classification failed: boom")

    def test_light_task_runs_alongside_heavy_task(self):
        self.assertTrue(self.mgr.start("scan_local", "Scan"))
        self.assertTrue(self.mgr.start("news_refresh", "Refresh feed"))
        types = {task["task_type"] for task in self.mgr.active_tasks()}
        self.assertEqual(types, {"scan_local", "news_refresh"})

    def test_status_keeps_legacy_top_level_keys(self):
        self.mgr.start("sync_torbox", "Starting", total=10)
        status = self.mgr.status()
        for key in (
            "cancel_requested", "builtin_progress", "running", "task_type",
            "message", "current", "total", "logs", "cloud_sync_options",
        ):
            self.assertIn(key, status)
        self.assertEqual(status["task_type"], "sync_torbox")
        self.assertTrue(status["running"])
        self.assertIn("status", status)
        self.assertIn("tasks", status)
        self.assertIn("recent", status)

    def test_cancel_marks_cancelled_and_preserves_message(self):
        self.mgr.start("batch_enrich", "Enriching")
        self.assertTrue(self.mgr.request_cancel())
        self.assertTrue(self.mgr.cancellation_requested())
        with self.assertRaises(TaskCancelled):
            self.mgr.raise_if_cancelled()
        self.mgr.finish("Cancelled by user.")
        task = self.mgr.recent_tasks()[0]
        self.assertEqual(task["status"], "cancelled")
        self.assertTrue(task["cancel_requested"])

    def test_uncancellable_task_refuses_cancel(self):
        self.mgr.start("library_maintenance", "Maintenance")
        self.assertFalse(self.mgr.request_cancel())

    def test_compat_write_without_start_is_not_running(self):
        self.mgr.update(stage="Inspecting", total=2)
        self.mgr.begin_builtin_progress(2)
        self.mgr.record_builtin_inspection({"status": "complete", "artwork": []})
        status = self.mgr.status()
        self.assertFalse(status["running"])
        self.assertEqual(status["builtin_progress"]["cover"]["checked"], 1)

    def test_result_is_stored_and_bounded(self):
        self.mgr.start("news_refresh", "Refresh")
        self.mgr.set_result({"items": [1, 2, 3]})
        self.mgr.finish("Done")
        task = self.mgr.recent_tasks()[0]
        self.assertEqual(task["result"], {"items": [1, 2, 3]})

        self.mgr.start("news_refresh", "Refresh")
        self.mgr.set_result({"blob": "x" * 300_000})
        self.mgr.finish("Done")
        task = self.mgr.recent_tasks()[0]
        self.assertTrue(task["result"]["truncated"])


class TaskLabelCatalogTests(unittest.TestCase):
    def test_policy_task_types_have_canonical_labels(self):
        for task_type in LIGHT_TASK_TYPES | HEAVY_TASK_TYPES | CANCELLABLE_TASK_TYPES:
            with self.subTest(task_type=task_type):
                label = task_label(task_type)
                self.assertIn(task_type, TASK_LABELS)
                self.assertEqual(label, TASK_LABELS[task_type])
                self.assertTrue(label.strip())
                self.assertNotIn("Torbox", label)

    def test_known_labels_match_gui_and_routes(self):
        self.assertEqual(task_label("sync_torbox"), "Sync TorBox Cloud")
        self.assertEqual(task_label("retry_builtin_cloud"), "Retry cloud inspection")
        self.assertEqual(task_label("batch_subtitle"), "Search subtitles")
        self.assertEqual(task_label("append_playlist"), "Add to playlist")

    def test_unknown_task_type_fallback_keeps_brand_casing(self):
        self.assertEqual(task_label("custom_torbox_task"), "Custom TorBox Task")
        self.assertEqual(task_label(""), "Background task")

    def test_auto_import_task_is_cancellable(self):
        self.assertIn("auto_import_torbox", CANCELLABLE_TASK_TYPES)


class JobRegistryTaskBindingTests(unittest.TestCase):
    def test_spawn_binds_task_and_records_result(self):
        manager = BackgroundTaskManager()
        gate = threading.Event()

        def work():
            manager.update(message="Working")
            gate.wait(5)
            return {"finished": True}

        manager.start("news_refresh", "Refresh")
        with patch("job_registry.TASK_MGR", manager), patch("task_state.TASK_MGR", manager):
            job_registry.spawn("unit-bound-task", work)
            deadline = time.time() + 5
            task = None
            while time.time() < deadline:
                task = (manager.active_tasks() or [None])[0]
                if task and task.get("message") == "Working":
                    break
                time.sleep(0.02)
            self.assertIsNotNone(task)
            self.assertTrue(task["running"])
            gate.set()
            while time.time() < deadline:
                recent = manager.recent_tasks()
                if recent and recent[0]["status"] == "completed":
                    break
                time.sleep(0.02)
        finished = manager.recent_tasks()[0]
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["result"], {"finished": True})

    def test_worker_exception_marks_task_failed(self):
        manager = BackgroundTaskManager()

        def boom():
            raise RuntimeError("nope")

        manager.start("news_refresh", "Refresh")
        with patch("job_registry.TASK_MGR", manager), patch("task_state.TASK_MGR", manager):
            job_registry.spawn("unit-boom-task", boom)
            deadline = time.time() + 5
            while time.time() < deadline:
                recent = manager.recent_tasks()
                if recent and not recent[0]["running"]:
                    break
                time.sleep(0.02)
        finished = manager.recent_tasks()[0]
        self.assertEqual(finished["status"], "failed")
        self.assertIn("RuntimeError", finished["error"])

    def test_spawn_start_failure_marks_task_failed(self):
        manager = BackgroundTaskManager()
        manager.start("news_refresh", "Refresh")
        with patch("job_registry.TASK_MGR", manager), patch("task_state.TASK_MGR", manager), \
                patch.object(threading.Thread, "start", side_effect=RuntimeError("no thread")):
            with self.assertRaises(RuntimeError):
                job_registry.spawn("unit-fail-start", lambda: None)
        self.assertFalse(manager.running)
        failed = manager.recent_tasks()[0]
        self.assertEqual(failed["status"], "failed")
        self.assertIn("RuntimeError", failed["error"])
        self.assertNotIn(
            "unit-fail-start",
            [job["name"] for job in job_registry.active_jobs()],
        )


if __name__ == "__main__":
    unittest.main()
