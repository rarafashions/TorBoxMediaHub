"""Full Sync Cloud fast-path for unchanged existing Library rows.

Sync Cloud always walks the complete TorBox inventory so Reconcile can archive
files that disappeared from TorBox. Unchanged existing rows are still skipped
from the Import write path, while new, refreshed, replaced and drifted rows keep
the regular normalize/upsert/classify behavior.
"""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import database_manager as db
import torbox_sync


class _FakeTaskManager:
    def __init__(self):
        self.updates = []
        self.logs = []
        self.message = ""
        self.cancelled = False

    def update(self, **kwargs):
        self.updates.append(kwargs)
        if kwargs.get("log_line"):
            self.logs.append(str(kwargs["log_line"]))

    def finish(self, message):
        self.message = message

    def fail(self, message):
        self.message = message

    def raise_if_cancelled(self):
        if self.cancelled:
            raise RuntimeError("cancelled")

    def cancellation_requested(self):
        return self.cancelled

    def begin_builtin_progress(self, total):
        pass

    def record_builtin_inspection(self, probe):
        pass


class _FakeHttpResponse:
    def __init__(self, data):
        self.status_code = 200
        self._data = data
        self.text = ""

    def json(self):
        return {"success": True, "data": self._data}


_AUTO_PATH = object()


class FullSyncFastPathTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name)
        changes = {
            "DB_DIR": str(path / "database"),
            "DB_PATH": str(path / "database" / "torbox_media_hub.db"),
            "BACKUP_DIR": str(path / "backups"),
            "CACHE_DIR": str(path / "cache"),
            "PLAYLIST_DIR": str(path / "playlists"),
        }
        self._db_patches = patch.multiple(db, **changes)
        self._db_patches.start()
        self.addCleanup(self._db_patches.stop)
        os.makedirs(db.CACHE_DIR, exist_ok=True)
        db.init_db()
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO settings(key,value) VALUES('torbox_api_key','synthetic')"
            )
            conn.commit()

    def _insert_cloud_item(
        self,
        *,
        kind,
        item_id,
        file_id,
        file_name,
        parent_name,
        file_size,
        category="general_movie",
        has_metadata=0,
        cloud_relative_path=_AUTO_PATH,
    ):
        mid = db.upsert_media_item({
            "unique_key": f"torbox:{kind}:{item_id}:{file_id}",
            "source_type": "cloud",
            "torbox_kind": kind,
            "torbox_item_id": str(item_id),
            "torbox_file_id": str(file_id),
            "parent_name": parent_name,
            "file_name": file_name,
            "file_size": file_size,
            "title": Path(file_name).stem,
            "content_category": category,
            "has_metadata": has_metadata,
        })
        if cloud_relative_path is _AUTO_PATH:
            cloud_relative_path = f"{parent_name}/{file_name}"
        with db.get_connection() as conn:
            if cloud_relative_path is not None:
                conn.execute(
                    "UPDATE media_items SET cloud_relative_path=? WHERE id=?",
                    (cloud_relative_path, mid),
                )
            conn.commit()
        return int(mid)

    @staticmethod
    def _remote_parent(item_id, name, files):
        return {
            "id": item_id,
            "name": name,
            "download_finished": True,
            "download_present": True,
            "files": [
                {
                    "id": fid,
                    "short_name": file_name,
                    "name": f"{name}/{file_name}",
                    "size": size,
                }
                for fid, file_name, size in files
            ],
        }

    @staticmethod
    def _complete_inspection():
        return (
            {
                "status": "complete",
                "duration_seconds": 0,
                "streams": [],
                "subtitles": [],
                "artwork": [],
                "metadata": {},
            },
            None,
        )

    def _patch_sync_deps(self):
        return (
            patch.object(
                torbox_sync.builtin,
                "inspect_cloud",
                side_effect=lambda *args, **kwargs: self._complete_inspection(),
            ),
            patch.object(torbox_sync.sub_eng, "_get_torbox_temp_stream_url", return_value=None),
            patch.dict(torbox_sync._TORBOX_IMPORT_HINTS, {}, clear=True),
        )

    def test_full_sync_fast_path_skips_unchanged_existing_rows_without_upsert(self):
        self._insert_cloud_item(
            kind="torrent", item_id=101, file_id=1,
            file_name="Existing.Movie.2024.mkv",
            parent_name="Existing.Movie.2024",
            file_size=1000,
        )
        self._insert_cloud_item(
            kind="torrent", item_id=900, file_id=9,
            file_name="Removed.Movie.2024.mkv",
            parent_name="Removed.Movie.2024",
            file_size=900,
        )
        parents = [
            self._remote_parent(
                101, "Existing.Movie.2024",
                [(1, "Existing.Movie.2024.mkv", 1000)],
            ),
            self._remote_parent(
                102, "New.Movie.2026.1080p",
                [(2, "New.Movie.2026.1080p.mkv", 2000)],
            ),
        ]

        def fake_get(url, **_kwargs):
            if url.endswith("torrents/mylist"):
                return _FakeHttpResponse(parents)
            return _FakeHttpResponse([])

        task = _FakeTaskManager()
        inspect_patch, stream_patch, hints_patch = self._patch_sync_deps()
        with inspect_patch, stream_patch, hints_patch, \
                patch.object(torbox_sync, "TASK_MGR", task), \
                patch.object(torbox_sync, "TORBOX_MONITOR", MagicMock()), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get", side_effect=fake_get), \
                patch.object(torbox_sync, "_run_classification_pass") as classification_pass, \
                patch.object(
                    torbox_sync,
                    "_inventory_post_enrichment",
                    return_value={"summary": "", "completed": True},
                ) as auto_follow, \
                patch.object(db, "upsert_media_item", wraps=db.upsert_media_item) as upsert_spy:
            result = torbox_sync._sync_torbox_cloud_worker()

        upsert_keys = [call.args[0]["unique_key"] for call in upsert_spy.call_args_list]
        self.assertEqual(upsert_keys, ["torbox:torrent:102:2"])
        self.assertTrue(any(
            "Import skipped 1 unchanged existing Library item(s)" in line
            for line in task.logs
        ))
        self.assertIn("2 video files checked", task.message)
        self.assertIn("1 new, 1 existing skipped", task.message)
        self.assertIn("1 missing Library item(s) archived", task.message)
        self.assertEqual(result["already_done"], 0)
        classification_pass.assert_called_once_with()
        auto_follow.assert_called_once()
        self.assertEqual(len(auto_follow.call_args.args[0]), 1)

        with db.get_connection() as conn:
            rows = {
                row["unique_key"]: dict(row)
                for row in conn.execute("SELECT * FROM media_items").fetchall()
            }
        self.assertEqual(set(rows), {"torbox:torrent:101:1", "torbox:torrent:102:2"})
        existing = rows["torbox:torrent:101:1"]
        self.assertEqual(existing["title"], "Existing.Movie.2024")
        self.assertEqual(
            existing["cloud_relative_path"],
            "Existing.Movie.2024/Existing.Movie.2024.mkv",
        )
        self.assertEqual(rows["torbox:torrent:102:2"]["file_size"], 2000)
        # Only the new outside-app import is queued for automatic follow-on.
        self.assertEqual(
            db.get_inventory_followup_pending_ids(),
            [int(rows["torbox:torrent:102:2"]["id"])],
        )

    def test_refresh_existing_keeps_full_rewrite_and_classify_path(self):
        self._insert_cloud_item(
            kind="torrent", item_id=101, file_id=1,
            file_name="Existing.Movie.2024.mkv",
            parent_name="Existing.Movie.2024",
            file_size=1000,
        )
        parents = [
            self._remote_parent(
                101, "Existing.Movie.2024",
                [(1, "Existing.Movie.2024.mkv", 1000)],
            ),
        ]

        def fake_get(url, **_kwargs):
            if url.endswith("torrents/mylist"):
                return _FakeHttpResponse(parents)
            return _FakeHttpResponse([])

        task = _FakeTaskManager()
        inspect_patch, stream_patch, hints_patch = self._patch_sync_deps()
        with inspect_patch, stream_patch, hints_patch, \
                patch.object(torbox_sync, "TASK_MGR", task), \
                patch.object(torbox_sync, "TORBOX_MONITOR", MagicMock()), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get", side_effect=fake_get), \
                patch.object(torbox_sync, "_run_classification_pass") as classification_pass, \
                patch.object(
                    torbox_sync,
                    "_inventory_post_enrichment",
                    return_value={"summary": "", "completed": True},
                ) as auto_follow, \
                patch.object(db, "upsert_media_item", wraps=db.upsert_media_item) as upsert_spy:
            torbox_sync._sync_torbox_cloud_worker(refresh_existing=True)

        upsert_keys = [call.args[0]["unique_key"] for call in upsert_spy.call_args_list]
        self.assertEqual(upsert_keys, ["torbox:torrent:101:1"])
        self.assertIn("0 new, 1 existing refreshed", task.message)
        self.assertFalse(any("Import skipped" in line for line in task.logs))
        classification_pass.assert_called_once_with()
        auto_follow.assert_called_once_with([])

    def test_changed_or_non_preserved_existing_rows_still_take_import_path(self):
        self._insert_cloud_item(
            kind="torrent", item_id=201, file_id=1,
            file_name="Size.Changed.2024.mkv",
            parent_name="Size.Changed.2024",
            file_size=1000,
        )
        self._insert_cloud_item(
            kind="torrent", item_id=202, file_id=2,
            file_name="Uncategorized.2024.mkv",
            parent_name="Uncategorized.2024",
            file_size=500,
            category="uncategorized",
        )
        parents = [
            self._remote_parent(
                201, "Size.Changed.2024",
                [(1, "Size.Changed.2024.mkv", 2500)],
            ),
            self._remote_parent(
                202, "Uncategorized.2024",
                [(2, "Uncategorized.2024.mkv", 500)],
            ),
        ]

        def fake_get(url, **_kwargs):
            if url.endswith("torrents/mylist"):
                return _FakeHttpResponse(parents)
            return _FakeHttpResponse([])

        task = _FakeTaskManager()
        inspect_patch, stream_patch, hints_patch = self._patch_sync_deps()
        with inspect_patch, stream_patch, hints_patch, \
                patch.object(torbox_sync, "TASK_MGR", task), \
                patch.object(torbox_sync, "TORBOX_MONITOR", MagicMock()), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get", side_effect=fake_get), \
                patch.object(torbox_sync, "_run_classification_pass"), \
                patch.object(
                    torbox_sync,
                    "_inventory_post_enrichment",
                    return_value={"summary": "", "completed": True},
                ), \
                patch.object(db, "upsert_media_item", wraps=db.upsert_media_item) as upsert_spy:
            torbox_sync._sync_torbox_cloud_worker()

        upsert_keys = {call.args[0]["unique_key"] for call in upsert_spy.call_args_list}
        self.assertEqual(
            upsert_keys,
            {"torbox:torrent:201:1", "torbox:torrent:202:2"},
        )
        self.assertIn("0 new, 2 existing skipped", task.message)
        self.assertFalse(any("Import skipped" in line for line in task.logs))
        with db.get_connection() as conn:
            size_row = conn.execute(
                "SELECT file_size FROM media_items WHERE unique_key=?",
                ("torbox:torrent:201:1",),
            ).fetchone()
            title_row = conn.execute(
                "SELECT title FROM media_items WHERE unique_key=?",
                ("torbox:torrent:202:2",),
            ).fetchone()
        self.assertEqual(int(size_row["file_size"]), 2500)
        self.assertEqual(title_row["title"], "Uncategorized.2024")

    def test_existing_row_missing_cloud_relative_path_is_backfilled(self):
        self._insert_cloud_item(
            kind="torrent", item_id=301, file_id=1,
            file_name="Path.Missing.2024.mkv",
            parent_name="Path.Missing.2024",
            file_size=700,
            cloud_relative_path=None,
        )
        parents = [
            self._remote_parent(
                301, "Path.Missing.2024",
                [(1, "Path.Missing.2024.mkv", 700)],
            ),
        ]

        def fake_get(url, **_kwargs):
            if url.endswith("torrents/mylist"):
                return _FakeHttpResponse(parents)
            return _FakeHttpResponse([])

        task = _FakeTaskManager()
        inspect_patch, stream_patch, hints_patch = self._patch_sync_deps()
        with inspect_patch, stream_patch, hints_patch, \
                patch.object(torbox_sync, "TASK_MGR", task), \
                patch.object(torbox_sync, "TORBOX_MONITOR", MagicMock()), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get", side_effect=fake_get), \
                patch.object(torbox_sync, "_run_classification_pass"), \
                patch.object(
                    torbox_sync,
                    "_inventory_post_enrichment",
                    return_value={"summary": "", "completed": True},
                ), \
                patch.object(db, "upsert_media_item", wraps=db.upsert_media_item) as upsert_spy:
            torbox_sync._sync_torbox_cloud_worker()

        self.assertEqual(
            [call.args[0]["unique_key"] for call in upsert_spy.call_args_list],
            ["torbox:torrent:301:1"],
        )
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT cloud_relative_path FROM media_items WHERE unique_key=?",
                ("torbox:torrent:301:1",),
            ).fetchone()
        self.assertEqual(
            row["cloud_relative_path"],
            "Path.Missing.2024/Path.Missing.2024.mkv",
        )

    def test_incremental_auto_add_keeps_existing_noop_path(self):
        self._insert_cloud_item(
            kind="torrent", item_id=501, file_id=2,
            file_name="Known.Movie.2026.1080p.mp4",
            parent_name="Known.Movie.2026.1080p",
            file_size=1000,
        )
        remote = self._remote_parent(
            501, "Known.Movie.2026.1080p",
            [(2, "Known.Movie.2026.1080p.mp4", 1000)],
        )
        task = _FakeTaskManager()
        inspect_patch, stream_patch, hints_patch = self._patch_sync_deps()
        with inspect_patch, stream_patch, hints_patch, \
                patch.object(torbox_sync, "TASK_MGR", task), \
                patch.object(torbox_sync, "TORBOX_MONITOR", MagicMock()), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get") as http_get, \
                patch.object(torbox_sync, "_run_classification_pass") as classification_pass, \
                patch.object(torbox_sync, "_inventory_post_enrichment") as auto_follow, \
                patch.object(db, "upsert_media_item", wraps=db.upsert_media_item) as upsert_spy:
            result = torbox_sync._sync_torbox_cloud_worker(
                incremental_entries=[{
                    "kind": "torrent",
                    "item_id": "501",
                    "_remote": remote,
                }],
            )

        http_get.assert_not_called()
        upsert_spy.assert_not_called()
        # Naming & Classification now runs after every successful inventory,
        # including incremental Sync Cloud; it is local-only and a no-op on
        # unchanged rows, so the skip path still performs no provider work.
        classification_pass.assert_called_once_with()
        auto_follow.assert_not_called()
        self.assertEqual(result["already_done"], 1)
        self.assertIn("0 new, 1 already imported skipped", task.message)
        self.assertTrue(any(
            "Auto-import skipped 1 item(s) already in the Library" in line
            for line in task.logs
        ))
        self.assertFalse(any("Import skipped" in line for line in task.logs))


if __name__ == "__main__":
    unittest.main()
