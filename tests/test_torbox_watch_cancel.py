"""User-controlled monitoring: transient TorBox states are not failures, and a
not-yet-finished download can be cancelled while finished downloads auto-import.

Regression for the race where a usenet item polled during TorBox's "processing"
phase (``download_finished=True`` with ``download_present=False``) was marked
failed permanently and dropped from the watchlist before the files appeared.
"""

import time
import unittest
from unittest.mock import MagicMock, patch

import app as tbh
import routes_discovery
import torbox_monitor
from task_state import BackgroundTaskManager


def _entry(key="usenet:3583973", kind="usenet", item_id="3583973", **extra):
    entry = {
        "key": key,
        "kind": kind,
        "item_id": item_id,
        "title": "Sample",
        "library_stage": "",
        "stages": [],
        "progress": 0.0,
        "download_state": "queued",
        "finished": False,
        "added_at": time.time(),
    }
    entry.update(extra)
    return entry


class MonitorLoopTests(unittest.TestCase):
    def setUp(self):
        self.manager = BackgroundTaskManager()
        self.monitor = torbox_monitor.TorboxDownloadMonitor()
        self.addCleanup(self._drain)

    def _drain(self):
        for task in self.manager.active_tasks():
            self.manager.mark_cancelled(task["task_id"])

    def _one_pass(self, state):
        with patch.object(torbox_monitor.time, "sleep", side_effect=[None, StopIteration]), \
                patch.object(torbox_monitor, "TASK_MGR", self.manager), \
                patch.object(torbox_monitor.db, "get_settings", return_value={"torbox_api_key": "k"}), \
                patch.object(torbox_monitor, "_fetch_monitored_states", return_value=state), \
                patch.object(self.monitor, "_dispatch_auto_import", return_value=True) as dispatch:
            with self.assertRaises(StopIteration):
                self.monitor._loop()
        return dispatch

    def test_processing_transient_state_is_not_marked_failed(self):
        key = "usenet:3583973"
        self.monitor.watched_items[key] = _entry()
        state = {
            key: {
                "id": "3583973",
                "download_state": "processing",
                "progress": 1.0,
                "download_finished": True,
                "download_present": False,
            }
        }
        dispatch = self._one_pass(state)
        self.assertIn(key, self.monitor.watched_items)
        entry = self.monitor.watched_items[key]
        self.assertEqual(entry["download_state"], "processing")
        self.assertFalse(entry["finished"])
        self.assertNotEqual(entry.get("library_stage"), "failed")
        self.assertEqual(self.monitor.recently_imported, [])
        dispatch.assert_not_called()

    def test_processing_state_keeps_real_progress(self):
        key = "usenet:3583973"
        self.monitor.watched_items[key] = _entry()
        state = {
            key: {
                "id": "3583973",
                "download_state": "downloading",
                "progress": 0.43,
                "download_finished": False,
                "download_present": False,
            }
        }
        self._one_pass(state)
        self.assertAlmostEqual(self.monitor.watched_items[key]["progress"], 43.0, places=1)

    def test_terminal_error_state_is_still_reported_failed(self):
        key = "usenet:3583973"
        self.monitor.watched_items[key] = _entry()
        state = {
            key: {
                "id": "3583973",
                "download_state": "error",
                "progress": 0.0,
                "download_finished": False,
                "download_present": False,
            }
        }
        self._one_pass(state)
        self.assertNotIn(key, self.monitor.watched_items)
        self.assertTrue(self.monitor.recently_imported)
        self.assertEqual(self.monitor.recently_imported[-1]["library_stage"], "failed")
        self.assertIn("error", self.monitor.recently_imported[-1]["library_message"])

    def test_active_entry_is_not_expired_by_age(self):
        key = "usenet:3583973"
        self.monitor.watched_items[key] = _entry(added_at=time.time() - 7 * 24 * 3600)
        state = {
            key: {
                "id": "3583973",
                "download_state": "processing",
                "progress": 0.0,
                "download_finished": False,
                "download_present": False,
            }
        }
        self._one_pass(state)
        self.assertIn(key, self.monitor.watched_items)

    def test_done_state_dispatches_auto_import(self):
        key = "usenet:3583973"
        self.monitor.watched_items[key] = _entry()
        state = {
            key: {
                "id": "3583973",
                "download_state": "completed",
                "progress": 1.0,
                "download_finished": True,
                "download_present": True,
                "files": [{"id": 1, "short_name": "movie.mp4", "size": 1}],
            }
        }
        dispatch = self._one_pass(state)
        self.assertNotIn(key, self.monitor.watched_items)
        self.assertEqual(dispatch.call_count, 1)
        completed = dispatch.call_args.args[0]
        self.assertEqual(completed[0]["key"], key)
        self.assertIn("_remote", completed[0])


class MonitorCancelTests(unittest.TestCase):
    def test_cancel_unfinished_entry_removes_it_and_forgets_hint(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        monitor.watched_items["usenet:1"] = _entry(key="usenet:1", item_id="1")
        with patch.object(torbox_monitor, "_forget_import_hints") as forget:
            result = monitor.cancel("usenet", "1")
        self.assertTrue(result["ok"])
        self.assertTrue(result["found"])
        self.assertNotIn("usenet:1", monitor.watched_items)
        forget.assert_called_once_with("usenet:1")

    def test_cancel_finished_entry_is_rejected(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        monitor.watched_items["usenet:1"] = _entry(
            key="usenet:1", item_id="1", finished=True, library_stage="queued"
        )
        result = monitor.cancel("usenet", "1")
        self.assertFalse(result["ok"])
        self.assertTrue(result["finished"])
        self.assertIn("usenet:1", monitor.watched_items)

    def test_cancel_missing_entry_reports_not_found(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        result = monitor.cancel("usenet", "999")
        self.assertFalse(result["found"])


class WatchCancelRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def _with_monitor(self, monitor, settings=None, deletion=None):
        return (
            patch.object(routes_discovery, "TORBOX_MONITOR", monitor),
            patch.object(
                routes_discovery,
                "db",
                MagicMock(
                    get_settings=MagicMock(
                        return_value=({"torbox_api_key": "k"} if settings is None else settings)
                    )
                ),
            ),
            patch.object(
                routes_discovery,
                "delete_torbox_cloud_item",
                return_value=deletion or {"ok": True, "deleted": True, "already_missing": False, "error": ""},
            ),
        )

    def test_unknown_kind_is_rejected(self):
        response = self.client.post("/api/torbox/watch/teleport/1/cancel")
        self.assertEqual(response.status_code, 400)

    def test_missing_entry_returns_404(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        p1, p2, p3 = self._with_monitor(monitor)
        with p1, p2, p3:
            response = self.client.post("/api/torbox/watch/usenet/999/cancel")
        self.assertEqual(response.status_code, 404)

    def test_finished_entry_returns_409_and_keeps_watch(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        monitor.watched_items["usenet:1"] = _entry(
            key="usenet:1", item_id="1", finished=True, library_stage="queued"
        )
        p1, p2, p3 = self._with_monitor(monitor)
        with p1, p2, p3 as delete:
            response = self.client.post("/api/torbox/watch/usenet/1/cancel")
        self.assertEqual(response.status_code, 409)
        self.assertIn("usenet:1", monitor.watched_items)
        delete.assert_not_called()

    def test_cancel_unfinished_deletes_cloud_and_drops_watch(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        monitor.watched_items["usenet:1"] = _entry(key="usenet:1", item_id="1")
        p1, p2, p3 = self._with_monitor(monitor)
        with p1, p2, p3 as delete, patch.object(torbox_monitor, "_forget_import_hints"):
            response = self.client.post("/api/torbox/watch/usenet/1/cancel")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["cancelled"])
        self.assertTrue(body["torbox_deleted"])
        delete.assert_called_once_with("k", "usenet", "1")
        self.assertNotIn("usenet:1", monitor.watched_items)

    def test_delete_failure_keeps_watch_for_retry(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        monitor.watched_items["usenet:1"] = _entry(key="usenet:1", item_id="1")
        p1, p2, p3 = self._with_monitor(
            monitor, deletion={"ok": False, "deleted": False, "already_missing": False, "error": "rejected"}
        )
        with p1, p2, p3:
            response = self.client.post("/api/torbox/watch/usenet/1/cancel")
        self.assertEqual(response.status_code, 502)
        self.assertIn("usenet:1", monitor.watched_items)

    def test_missing_api_key_returns_400_and_keeps_watch(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        monitor.watched_items["usenet:1"] = _entry(key="usenet:1", item_id="1")
        p1, p2, p3 = self._with_monitor(monitor, settings={})
        with p1, p2, p3:
            response = self.client.post("/api/torbox/watch/usenet/1/cancel")
        self.assertEqual(response.status_code, 400)
        self.assertIn("usenet:1", monitor.watched_items)

    def test_syncing_entry_returns_409_finished(self):
        monitor = torbox_monitor.TorboxDownloadMonitor()
        monitor.syncing_items.append(_entry(key="usenet:1", item_id="1"))
        p1, p2, p3 = self._with_monitor(monitor)
        with p1, p2, p3 as delete:
            response = self.client.post("/api/torbox/watch/usenet/1/cancel")
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.get_json().get("finished"))
        delete.assert_not_called()

    def test_downloads_view_exposes_cancel_control(self):
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        source = (root / "static" / "ui" / "views" / "downloads-entry.js").read_text(encoding="utf-8")
        self.assertIn("/api/torbox/watch/", source)
        self.assertIn("/cancel", source)
        self.assertIn("Preparing files", source)
        self.assertIn('text: "Cancel", disabled: true', source)


if __name__ == "__main__":
    unittest.main()
