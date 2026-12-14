"""Pack curation overrides, sync checkpoints, and startup DB safety."""

import os
import sqlite3
import tempfile
import time
import unittest

import database_manager as db


class PackCurationDbTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._old_paths = {
            name: getattr(db, name)
            for name in ("DB_DIR", "DB_PATH", "BACKUP_DIR", "CACHE_DIR", "PLAYLIST_DIR")
        }
        db.DB_DIR = self.temp_dir.name
        db.DB_PATH = os.path.join(self.temp_dir.name, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.init_db()

    def tearDown(self):
        for name, value in self._old_paths.items():
            setattr(db, name, value)
        self.temp_dir.cleanup()

    def test_pack_settings_roundtrip_and_reset(self):
        saved = db.pack_settings_set(
            "torrent", "9001", "manual", "Massage Files", 101
        )
        self.assertEqual(saved["numbering_mode"], "manual")
        self.assertEqual(saved["series_title"], "Massage Files")
        self.assertEqual(saved["episode_start"], 101)
        self.assertEqual(len(db.pack_settings_list()), 1)
        # Returning to auto with no title removes the override entirely.
        db.pack_settings_set("torrent", "9001", "auto")
        self.assertEqual(db.pack_settings_get("torrent", "9001"), {})
        self.assertEqual(db.pack_settings_list(), [])

    def test_pack_settings_rejects_unknown_mode(self):
        with self.assertRaises(ValueError):
            db.pack_settings_set("torrent", "9001", "shuffle")
        with self.assertRaises(ValueError):
            db.pack_settings_set("", "9001", "auto")

    def test_sync_checkpoint_roundtrip_and_clear(self):
        self.assertIsNone(db.sync_checkpoint_get("torrent"))
        db.sync_checkpoint_save("torrent", 2000)
        checkpoint = db.sync_checkpoint_get("torrent")
        self.assertEqual(checkpoint["offset"], 2000)
        db.sync_checkpoint_done("torrent")
        self.assertEqual(db.sync_checkpoint_get("torrent")["offset"], -1)
        db.sync_checkpoint_save("usenet", 1000)
        db.sync_checkpoint_clear()
        self.assertIsNone(db.sync_checkpoint_get("torrent"))
        self.assertIsNone(db.sync_checkpoint_get("usenet"))

    def test_expired_checkpoint_is_ignored(self):
        db.sync_checkpoint_save("torrent", 2000)
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE sync_checkpoints SET updated_at = ? WHERE kind = 'torrent'",
                ("2020-01-01T00:00:00",),
            )
            conn.commit()
        self.assertIsNone(db.sync_checkpoint_get("torrent"))

    def test_pending_entries_roundtrip_and_expiry(self):
        entries = [
            {"kind": "torrent", "item_id": "1", "file_id": "10", "file_name": "a.mp4"},
            {
                "kind": "usenet", "item_id": "2", "file_id": "20",
                "file_name": "b.mkv", "hint_metadata": {"_roxxySource": "jav"},
            },
        ]
        db.sync_pending_save(entries)
        loaded = db.sync_pending_load()
        self.assertEqual(len(loaded), 2)
        by_name = {row["file_name"]: row for row in loaded}
        self.assertEqual(by_name["b.mkv"]["hint_metadata"]["_roxxySource"], "jav")

        with db.get_connection() as conn:
            conn.execute(
                "UPDATE sync_pending_entries SET created_at = ?",
                ("2020-01-01T00:00:00",),
            )
            conn.commit()
        self.assertEqual(db.sync_pending_load(), [])

    def test_startup_safety_creates_weekly_backup(self):
        # Remove the backup init_db made, then force the rolling check.
        for name in os.listdir(db.BACKUP_DIR):
            os.remove(os.path.join(db.BACKUP_DIR, name))
        result = db.ensure_startup_safety()
        self.assertTrue(result["checked"])
        self.assertEqual(result["integrity"], "ok")
        self.assertTrue(result["backup_file"])
        self.assertEqual(len(db.list_db_backups()), 1)

    def test_startup_safety_rejects_corrupt_database(self):
        corrupt = os.path.join(self.temp_dir.name, "corrupt.db")
        with open(corrupt, "wb") as handle:
            handle.write(b"this is not a sqlite database" * 40)
        old_path = db.DB_PATH
        db.DB_PATH = corrupt
        try:
            with self.assertRaises(RuntimeError):
                db.ensure_startup_safety()
        finally:
            db.DB_PATH = old_path


class SyncRunReportTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._old_paths = {
            name: getattr(db, name)
            for name in ("DB_DIR", "DB_PATH", "BACKUP_DIR", "CACHE_DIR", "PLAYLIST_DIR")
        }
        db.DB_DIR = self.temp_dir.name
        db.DB_PATH = os.path.join(self.temp_dir.name, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.init_db()

    def tearDown(self):
        for name, value in self._old_paths.items():
            setattr(db, name, value)
        self.temp_dir.cleanup()

    def test_sync_run_records_counts_and_errors(self):
        run_id = db.sync_run_start(incremental=False)
        self.assertGreater(run_id, 0)
        db.sync_run_finish(
            run_id,
            "warning",
            discovered=12,
            source_counts={"torrent": 10, "usenet": 1, "webdl": 1},
            skipped=2,
            archived=3,
            resumed=True,
            errors=["torrent: HTTP 500"],
            summary="TorBox sync completed: 12 video files processed",
        )
        runs = db.sync_run_list()
        self.assertEqual(len(runs), 1)
        run = runs[0]
        self.assertEqual(run["status"], "warning")
        self.assertEqual(run["discovered"], 12)
        self.assertEqual(run["torrent_files"], 10)
        self.assertEqual(run["skipped"], 2)
        self.assertEqual(run["archived"], 3)
        self.assertEqual(run["resumed"], 1)
        self.assertEqual(run["errors"], ["torrent: HTTP 500"])

    def test_new_run_marks_previous_running_as_interrupted(self):
        first = db.sync_run_start()
        second = db.sync_run_start()
        runs = {run["id"]: run for run in db.sync_run_list()}
        self.assertEqual(runs[first]["status"], "interrupted")
        self.assertIsNotNone(runs[first]["finished_at"])
        self.assertEqual(runs[second]["status"], "running")


class PackAuditSampleTests(unittest.TestCase):
    """Audit rows must be readable even when no pack was ever grouped."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._old_paths = {
            name: getattr(db, name)
            for name in ("DB_DIR", "DB_PATH", "BACKUP_DIR", "CACHE_DIR", "PLAYLIST_DIR")
        }
        db.DB_DIR = self.temp_dir.name
        db.DB_PATH = os.path.join(self.temp_dir.name, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.init_db()

    def tearDown(self):
        for name, value in self._old_paths.items():
            setattr(db, name, value)
        self.temp_dir.cleanup()

    def test_pack_audit_is_empty_but_readable(self):
        self.assertEqual(db.pack_audit_rows(), [])


if __name__ == "__main__":
    unittest.main()
