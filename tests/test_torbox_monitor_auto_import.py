"""NC-06: TorBox auto-import runs as a tracked background job, not inline."""

import threading
import time
import unittest
from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import job_registry
import torbox_monitor
from task_state import BackgroundTaskManager


class AutoImportDispatchTests(unittest.TestCase):
    def setUp(self):
        self.manager = BackgroundTaskManager()
        self.monitor = torbox_monitor.TorboxDownloadMonitor()
        self.addCleanup(self._drain)

    def _drain(self):
        for task in self.manager.active_tasks():
            self.manager.mark_cancelled(task["task_id"])

    def _entry(self, key="torrent:1", rep_id=None):
        entry = {
            "key": key,
            "kind": "torrent",
            "item_id": "1",
            "title": "Sample",
            "library_stage": "queued",
            "stages": [],
        }
        if rep_id:
            entry["replace_media_id"] = rep_id
            entry["delete_remote_on_replace"] = False
        return entry

    @contextmanager
    def _runtime(self, sync_worker, delete=None):
        delete = delete or MagicMock()
        with patch.object(torbox_monitor, "_sync_worker", sync_worker), \
                patch.object(torbox_monitor, "_delete_media_physical", delete), \
                patch.object(torbox_monitor, "TASK_MGR", self.manager), \
                patch.object(job_registry, "TASK_MGR", self.manager), \
                patch.object(torbox_monitor, "invalidate_library_index") as invalidate, \
                patch.object(torbox_monitor, "_forget_import_hints") as forget:
            yield {
                "delete": delete,
                "invalidate": invalidate,
                "forget": forget,
            }

    def _wait_for_recent(self, timeout=5.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            recent = self.manager.recent_tasks()
            if recent and not recent[0]["running"]:
                return recent[0]
            time.sleep(0.02)
        self.fail("auto-import task did not finish in time")

    def test_dispatch_runs_sync_worker_in_tracked_job_thread(self):
        gate = threading.Event()
        seen = {}

        def sync_worker(**kwargs):
            seen["kwargs"] = kwargs
            seen["thread"] = threading.current_thread().name
            gate.wait(5)
            return {"skipped": {}}

        entry = self._entry()
        entry["_remote"] = {"id": "1"}
        completed_entries = [entry]
        self.monitor.syncing_items.append(
            {key: value for key, value in entry.items() if key != "_remote"}
        )
        with self._runtime(sync_worker) as helpers:
            started_at = time.time()
            started = self.monitor._dispatch_auto_import(completed_entries)
            elapsed = time.time() - started_at
            self.assertTrue(started)
            self.assertLess(elapsed, 1.0)

            active = self.manager.active_tasks()
            self.assertEqual(len(active), 1)
            self.assertEqual(active[0]["task_type"], "auto_import_torbox")
            self.assertEqual(active[0]["label"], "Auto-import TorBox downloads")
            self.assertTrue(active[0]["cancellable"])
            jobs = job_registry.job_summary()["jobs"]
            self.assertTrue(
                any(
                    job["name"] == "auto_import_torbox"
                    and job["task_id"] == active[0]["task_id"]
                    for job in jobs
                )
            )

            deadline = time.time() + 5
            while "thread" not in seen and time.time() < deadline:
                time.sleep(0.01)
            self.assertEqual(seen["thread"], "auto_import_torbox")
            self.assertIs(seen["kwargs"]["incremental_entries"], completed_entries)
            self.assertEqual(set(seen["kwargs"]), {"incremental_entries"})

            gate.set()
            finished = self._wait_for_recent()
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(finished["label"], "Auto-import TorBox downloads")
        self.assertEqual(finished["result"], {"imported": 1, "skipped": []})
        self.assertIn("Auto-import finished", finished["message"])
        self.assertEqual(self.monitor.syncing_items, [])
        stored = self.monitor.recently_imported[-1]
        self.assertNotIn("_remote", stored)
        self.assertIn("imported_at", stored)
        helpers["delete"].assert_not_called()
        helpers["invalidate"].assert_called_once_with()
        helpers["forget"].assert_called_once_with({"torrent:1"})

    def test_auto_import_skips_unsupported_files_and_keeps_replaced_media(self):
        entry = self._entry(rep_id=77)
        entry["_remote"] = {"id": "1"}
        self.monitor.syncing_items.append(
            {key: value for key, value in entry.items() if key != "_remote"}
        )
        sync_worker = MagicMock(
            return_value={"skipped": {"torrent:1": {"message": "No supported video files."}}}
        )
        delete = MagicMock()
        with self._runtime(sync_worker, delete) as helpers:
            self.assertTrue(self.monitor._dispatch_auto_import([entry]))
            finished = self._wait_for_recent()
        self.assertEqual(finished["status"], "completed")
        # AA-01: a skipped entry must not delete the old media item it was meant
        # to replace.
        delete.assert_not_called()
        stored = self.monitor.recently_imported[-1]
        self.assertTrue(stored["skipped"])
        self.assertEqual(stored["library_stage"], "skipped")
        self.assertEqual(stored["library_message"], "No supported video files.")
        self.assertNotIn("_remote", stored)
        helpers["invalidate"].assert_not_called()

    def test_auto_import_deletes_replaced_media_only_when_imported(self):
        entry = self._entry(rep_id=77)
        entry["_remote"] = {"id": "1"}
        self.monitor.syncing_items.append(
            {key: value for key, value in entry.items() if key != "_remote"}
        )
        sync_worker = MagicMock(return_value={"skipped": {}})
        delete = MagicMock()
        with self._runtime(sync_worker, delete):
            self.assertTrue(self.monitor._dispatch_auto_import([entry]))
            finished = self._wait_for_recent()
        self.assertEqual(finished["status"], "completed")
        delete.assert_called_once_with(
            77, delete_local=True, delete_remote=False, require_physical=False
        )

    def test_dispatch_requeues_when_another_task_blocks_start(self):
        self.assertTrue(self.manager.start("scan_local", "Scan"))
        entry = self._entry()
        entry["_remote"] = {"id": "1"}
        self.monitor.syncing_items.append(
            {key: value for key, value in entry.items() if key != "_remote"}
        )
        with patch.object(torbox_monitor, "TASK_MGR", self.manager), patch.object(
            job_registry, "TASK_MGR", self.manager
        ), patch.object(job_registry, "spawn") as spawn:
            started = self.monitor._dispatch_auto_import([entry])
        self.assertFalse(started)
        spawn.assert_not_called()
        self.assertEqual(self.monitor.syncing_items, [])
        self.assertIn("torrent:1", self.monitor.watched_items)
        self.assertNotIn("_remote", self.monitor.watched_items["torrent:1"])

    def test_dispatch_requeue_sets_backoff_schedule(self):
        self.assertTrue(self.manager.start("scan_local", "Scan"))
        entry = self._entry()
        entry["_remote"] = {"id": "1"}
        self.monitor.syncing_items.append(dict(entry))
        with patch.object(torbox_monitor, "TASK_MGR", self.manager), patch.object(
            job_registry, "TASK_MGR", self.manager
        ), patch.object(job_registry, "spawn") as spawn:
            self.assertFalse(self.monitor._dispatch_auto_import([entry]))
            requeued = self.monitor.watched_items["torrent:1"]
            self.assertNotIn("_remote", requeued)
            self.assertEqual(requeued["retry_attempts"], 1)
            first_delay = requeued["next_attempt_at"] - time.time()
            self.assertGreater(first_delay, torbox_monitor.TORBOX_IMPORT_BACKOFF_SECONDS - 5)
            self.assertLessEqual(
                first_delay,
                torbox_monitor.TORBOX_IMPORT_BACKOFF_MAX_SECONDS,
            )
            # Simulate the dispatched entry coming back for another failed try:
            # the delay grows until it is capped, and no thread is spawned.
            retry_entry = dict(requeued)
            retry_entry["_remote"] = {"id": "1"}
            self.monitor.syncing_items.append(dict(retry_entry))
            self.assertFalse(self.monitor._dispatch_auto_import([retry_entry]))
            second = self.monitor.watched_items["torrent:1"]
            self.assertEqual(second["retry_attempts"], 2)
            self.assertGreater(second["next_attempt_at"], requeued["next_attempt_at"])
            spawn.assert_not_called()
        self.assertEqual(
            torbox_monitor._auto_import_retry_delay(50),
            torbox_monitor.TORBOX_IMPORT_BACKOFF_MAX_SECONDS,
        )

    def test_dispatch_requeues_when_spawn_fails(self):
        entry = self._entry()
        self.monitor.syncing_items.append(dict(entry))
        with patch.object(torbox_monitor, "TASK_MGR", self.manager), patch.object(
            job_registry, "TASK_MGR", self.manager
        ), patch.object(job_registry, "spawn", side_effect=RuntimeError("no threads")):
            started = self.monitor._dispatch_auto_import([entry])
        self.assertFalse(started)
        self.assertIn("torrent:1", self.monitor.watched_items)
        self.assertEqual(self.monitor.watched_items["torrent:1"]["retry_attempts"], 1)
        self.assertEqual(self.monitor.syncing_items, [])
        recent = self.manager.recent_tasks()
        self.assertTrue(recent)
        self.assertEqual(recent[0]["status"], "failed")
        self.assertIn("Failed to start automatic import", recent[0]["message"])

    def test_worker_failure_marks_task_failed_and_clears_syncing(self):
        entry = self._entry()
        self.monitor.syncing_items.append(dict(entry))
        sync_worker = MagicMock(side_effect=RuntimeError("boom"))
        with self._runtime(sync_worker):
            self.assertTrue(self.monitor._dispatch_auto_import([entry]))
            finished = self._wait_for_recent()
        self.assertEqual(finished["status"], "failed")
        self.assertIn("RuntimeError", finished["error"])
        self.assertEqual(self.monitor.syncing_items, [])
        self.assertEqual(self.monitor.recently_imported, [])
        requeued = self.monitor.watched_items["torrent:1"]
        self.assertNotIn("_remote", requeued)
        self.assertEqual(requeued["retry_attempts"], 1)
        self.assertGreater(requeued["next_attempt_at"], time.time())

    def test_worker_cancel_requeues_with_backoff(self):
        entry = self._entry()
        self.monitor.syncing_items.append(dict(entry))
        sync_worker = MagicMock(side_effect=torbox_monitor.TaskCancelled("cancelled"))
        with self._runtime(sync_worker):
            self.assertTrue(self.monitor._dispatch_auto_import([entry]))
            finished = self._wait_for_recent()
        self.assertEqual(finished["status"], "cancelled")
        self.assertEqual(self.monitor.syncing_items, [])
        requeued = self.monitor.watched_items["torrent:1"]
        self.assertNotIn("_remote", requeued)
        self.assertEqual(requeued["retry_attempts"], 1)

    def _run_one_loop_pass(self, monkeypatch_sleep):
        with patch.object(torbox_monitor.time, "sleep", side_effect=monkeypatch_sleep):
            with self.assertRaises(StopIteration):
                self.monitor._loop()

    def test_loop_skips_fetch_while_heavy_task_is_active(self):
        self.monitor.watched_items["torrent:1"] = self._entry()
        self.assertTrue(self.manager.start("scan_local", "Scan"))
        with patch.object(torbox_monitor, "TASK_MGR", self.manager), patch.object(
            torbox_monitor, "_fetch_monitored_states"
        ) as fetch:
            self._run_one_loop_pass([None, StopIteration()])
        fetch.assert_not_called()

    def test_loop_respects_next_attempt_backoff(self):
        entry = self._entry()
        entry["next_attempt_at"] = time.time() + 300
        self.monitor.watched_items["torrent:1"] = entry
        with patch.object(torbox_monitor, "TASK_MGR", self.manager), patch.object(
            torbox_monitor, "_fetch_monitored_states"
        ) as fetch:
            self._run_one_loop_pass([None, StopIteration()])
        fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
