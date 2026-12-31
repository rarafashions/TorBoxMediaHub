"""Skip reporting for completed TorBox downloads with no playable video."""

import unittest
from unittest.mock import MagicMock, patch

import torbox_sync
from torbox_sync import _unsupported_video_message


class _FakeCursor:
    def __init__(self, sql=""):
        self.sql = sql

    def fetchall(self):
        return []

    def fetchone(self):
        if "WHERE unique_key" in self.sql:
            return (42,)
        if "COUNT(*)" in self.sql:
            return {"cnt": 0}
        return None


class _FakeConnection:
    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def execute(self, sql, *_args, **_kwargs):
        return _FakeCursor(str(sql))

    def commit(self):
        pass


class _FakeTaskManager:
    def __init__(self):
        self.logs = []
        self.message = ""

    def update(self, **kwargs):
        if kwargs.get("log_line"):
            self.logs.append(kwargs["log_line"])

    def finish(self, message):
        self.message = message

    def raise_if_cancelled(self):
        pass

    def cancellation_requested(self):
        return False


class _FakeHttpResponse:
    def __init__(self, data):
        self.status_code = 200
        self._data = data

    def json(self):
        return {"success": True, "data": self._data}


class TorboxSyncSkipTests(unittest.TestCase):
    def test_executable_only_download_is_named_as_executable(self):
        message = _unsupported_video_message(
            "Avengers Doomsday (2026) 1080p AMZN WEB-DL DDP5 1 H 264-FLUX",
            [{"short_name": "Avengers Doomsday (2026) 1080p AMZN WEB-DL DDP5 1 H 264-FLUX.exe"}],
        )
        self.assertIn(".exe", message)
        self.assertIn("Not imported", message)
        self.assertIn("Avengers Doomsday", message)

    def test_archive_download_lists_the_unsupported_extensions(self):
        message = _unsupported_video_message(
            "Some Movie Pack",
            [{"short_name": "movie.rar"}, {"short_name": "readme.nfo"}],
        )
        self.assertIn(".rar", message)
        self.assertIn(".nfo", message)
        self.assertIn("Some Movie Pack", message)

    def test_no_extension_is_still_explained(self):
        message = _unsupported_video_message("", [{"short_name": "payload"}])
        self.assertIn("no extension", message)
        self.assertIn("TorBox item", message)


class TorboxSyncWorkerSkipTests(unittest.TestCase):
    def test_completed_executable_torrent_is_reported_as_skipped(self):
        title = "Avengers Doomsday (2026) 1080p AMZN WEB-DL DDP5 1 H 264-FLUX"
        torrent = {
            "id": 161610939,
            "name": title,
            "download_finished": True,
            "download_present": True,
            "files": [{"id": 0, "short_name": f"{title}.exe", "size": 1311606784}],
        }

        def fake_get(url, **_kwargs):
            if url.endswith("torrents/mylist"):
                return _FakeHttpResponse([torrent])
            return _FakeHttpResponse([])

        task_manager = _FakeTaskManager()
        monitor = MagicMock()
        with patch.object(torbox_sync.db, "get_settings", return_value={"torbox_api_key": "KEY"}), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get", side_effect=fake_get), \
                patch.object(torbox_sync.db, "get_connection", return_value=_FakeConnection()), \
                patch.object(torbox_sync.db, "archive_media_items", return_value=0), \
                patch.object(torbox_sync.db, "upsert_media_item") as upsert, \
                patch.object(torbox_sync, "TASK_MGR", task_manager), \
                patch.object(torbox_sync, "TORBOX_MONITOR", monitor):
            result = torbox_sync._sync_torbox_cloud_worker()

        self.assertIn("torrent:161610939", result["skipped"])
        self.assertIn(".exe", result["skipped"]["torrent:161610939"]["message"])
        upsert.assert_not_called()
        monitor.set_library_progress.assert_called_once()
        self.assertIn("skipped", task_manager.message)
        self.assertIn("Avengers Doomsday", task_manager.message)

    def test_incremental_completed_parent_skips_full_inventory_scan(self):
        title = "New Movie 2026 1080p"
        remote = {
            "id": 987,
            "name": title,
            "download_finished": True,
            "download_present": True,
            "files": [{"id": 4, "short_name": f"{title}.exe", "size": 100}],
        }
        task_manager = _FakeTaskManager()
        monitor = MagicMock()
        with patch.object(torbox_sync.db, "get_settings", return_value={"torbox_api_key": "KEY"}), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get") as http_get, \
                patch.object(torbox_sync.db, "get_connection", return_value=_FakeConnection()), \
                patch.object(torbox_sync.db, "archive_media_items", return_value=0), \
                patch.object(torbox_sync.db, "upsert_media_item") as upsert, \
                patch.object(torbox_sync, "TASK_MGR", task_manager), \
                patch.object(torbox_sync, "TORBOX_MONITOR", monitor):
            result = torbox_sync._sync_torbox_cloud_worker(
                incremental_entries=[{
                    "kind": "torrent",
                    "item_id": "987",
                    "_remote": remote,
                }],
            )

        http_get.assert_not_called()
        self.assertIn("torrent:987", result["skipped"])
        upsert.assert_not_called()

    def test_incremental_entry_already_in_library_is_a_noop(self):
        title = "Known Movie 2026 1080p"
        remote = {
            "id": 501,
            "name": title,
            "download_finished": True,
            "download_present": True,
            "files": [{"id": 2, "short_name": f"{title}.mp4", "size": 1000}],
        }
        task_manager = _FakeTaskManager()
        monitor = MagicMock()
        with patch.object(torbox_sync.db, "get_settings", return_value={"torbox_api_key": "KEY"}), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get") as http_get, \
                patch.object(torbox_sync.db, "get_connection", return_value=_FakeConnection()), \
                patch.object(torbox_sync.db, "archive_media_items", return_value=0), \
                patch.object(torbox_sync.db, "upsert_media_item") as upsert, \
                patch.object(torbox_sync.db, "consolidate_series_groups") as consolidate, \
                patch.object(torbox_sync, "_run_classification_pass"), \
                patch.object(torbox_sync, "TASK_MGR", task_manager), \
                patch.object(torbox_sync, "TORBOX_MONITOR", monitor):
            result = torbox_sync._sync_torbox_cloud_worker(
                incremental_entries=[{
                    "kind": "torrent",
                    "item_id": "501",
                    "_remote": remote,
                }],
            )

        http_get.assert_not_called()
        upsert.assert_not_called()
        consolidate.assert_called_once()
        self.assertEqual(result["already_done"], 1)
        self.assertEqual(result["skipped"], {})
        self.assertIn("1 already imported skipped", task_manager.message)
        self.assertIn("0 new", task_manager.message)
        self.assertTrue(
            any("no upsert or provider work" in line for line in task_manager.logs)
        )
        self.assertTrue(
            any(
                call.args == (
                    "torrent:501",
                    "auto_add",
                    "Already imported by an earlier sync; skipped.",
                    "ok",
                )
                for call in monitor.set_library_progress.call_args_list
            )
        )


if __name__ == "__main__":
    unittest.main()
