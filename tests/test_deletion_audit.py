"""Durable deletion audit and tombstone identity fallbacks.

A physical delete must leave a report row even when the source file is gone or
the tombstone cannot be written. Short titles such as "Binor" used to produce
an empty tombstone identity, so the audit trail and the hash fallback are both
verified here.
"""

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

import app as app_module
import database_manager as db
import media_actions


def _insert_media(**overrides):
    now = datetime.now().isoformat(timespec="seconds")
    payload = {
        "unique_key": "test:deletion-audit:1",
        "source_type": "local",
        "torbox_kind": "",
        "torbox_item_id": "",
        "file_name": "Clip One.mp4",
        "file_path": "",
        "file_size": 1024,
        "title": "Clip One",
        "content_category": "general_movie",
        "created_at": now,
        "updated_at": now,
    }
    payload.update(overrides)
    columns = ", ".join(payload)
    placeholders = ", ".join("?" for _ in payload)
    with db.get_connection() as conn:
        cursor = conn.execute(
            f"INSERT INTO media_items ({columns}) VALUES ({placeholders})",
            tuple(payload.values()),
        )
        conn.commit()
        return int(cursor.lastrowid)


class DeletionAuditTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._saved_paths = (
            db.DB_DIR,
            db.DB_PATH,
            db.BACKUP_DIR,
            db.CACHE_DIR,
            db.PLAYLIST_DIR,
        )
        db.DB_DIR = os.path.join(self.temp_dir.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.init_db()
        self.client = app_module.app.test_client()

    def tearDown(self):
        (
            db.DB_DIR,
            db.DB_PATH,
            db.BACKUP_DIR,
            db.CACHE_DIR,
            db.PLAYLIST_DIR,
        ) = self._saved_paths
        self.temp_dir.cleanup()

    def _local_item(self, name: str, unique_key: str, title: str = ""):
        path = os.path.join(self.temp_dir.name, name)
        with open(path, "wb") as handle:
            handle.write(b"video")
        return _insert_media(
            unique_key=unique_key,
            title=title or name,
            file_name=name,
            file_path=path,
        )

    def _report(self, days: int = 7):
        response = self.client.get(f"/api/library-intelligence/deletions?days={days}")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        return body

    def test_short_title_uses_unique_key_identity_for_tombstone(self):
        media_id = _insert_media(title="Binor", file_name="Binor.mp4")
        item = db.get_media_item(media_id)

        identity = db._media_tombstone_identity(item)
        self.assertTrue(identity.startswith("unique:"))

        self.assertEqual(db.add_media_tombstone(item, reason="physical_delete"), 1)
        rows = db.query_media_tombstones(search="Binor", limit=5)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "Binor")
        self.assertEqual(rows[0]["delete_reason"], "physical_delete")

    def test_tombstone_retries_a_transient_database_lock(self):
        media_id = _insert_media(title="Locked Title", file_name="Locked Title.mp4")
        item = db.get_media_item(media_id)

        with patch.object(
            db,
            "_insert_media_tombstone",
            side_effect=[sqlite3.OperationalError("database is locked")] * 2 + [1],
        ) as insert, patch.object(db.time, "sleep"):
            self.assertEqual(db.add_media_tombstone(item), 1)
        self.assertEqual(insert.call_count, 3)

    def test_successful_delete_is_reported(self):
        media_id = self._local_item(
            "Binor.mp4", "test:deletion-audit:short", title="Binor"
        )
        source_path = db.get_media_item(media_id)["file_path"]

        response = self.client.post(
            f"/api/media/{media_id}/delete-physical",
            json={"delete_local": True, "delete_remote": False},
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["ok"])
        self.assertFalse(os.path.exists(source_path))
        self.assertIsNone(db.get_media_item(media_id))

        report = self._report()
        self.assertEqual(report["totals"]["deleted"], 1)
        self.assertEqual(report["totals"]["failed"], 0)
        self.assertEqual(report["tombstones"]["total"], 1)
        self.assertEqual(report["tombstone_recent"][0]["title"], "Binor")
        self.assertEqual(report["tombstone_recent"][0]["source_type"], "local")
        self.assertEqual(report["by_source"][0]["source"], "local")
        self.assertEqual(report["recent"][0]["status"], "deleted")
        self.assertEqual(report["recent"][0]["tombstoned"], 1)

    def test_failed_delete_keeps_row_and_records_the_reason(self):
        media_id = _insert_media(title="No Path Clip", file_name="No Path Clip.mp4")

        response = self.client.post(
            f"/api/media/{media_id}/delete-physical",
            json={"delete_local": True, "delete_remote": False},
        )

        self.assertEqual(response.status_code, 409)
        self.assertIsNotNone(db.get_media_item(media_id))

        report = self._report()
        self.assertEqual(report["totals"]["failed"], 1)
        self.assertEqual(report["totals"]["tombstone_failed"], 0)
        self.assertIn("Local file path is empty", report["recent"][0]["error"])
        self.assertEqual(report["tombstones"]["total"], 0)

    def test_tombstone_failure_is_reported_separately(self):
        media_id = self._local_item("Broken History.mp4", "test:deletion-audit:tombstone")
        source_path = db.get_media_item(media_id)["file_path"]

        with patch.object(db, "add_media_tombstone", return_value=0):
            response = self.client.post(
                f"/api/media/{media_id}/delete-physical",
                json={"delete_local": True, "delete_remote": False},
            )

        self.assertEqual(response.status_code, 409)
        self.assertFalse(os.path.exists(source_path))
        self.assertIsNotNone(db.get_media_item(media_id))

        report = self._report()
        self.assertEqual(report["totals"]["failed"], 1)
        self.assertEqual(report["totals"]["tombstone_failed"], 1)
        self.assertEqual(len(report["tombstone_failures"]), 1)
        self.assertEqual(report["tombstone_failures"][0]["tombstone_failed"], 1)

    def test_playlist_batch_records_skipped_and_deleted_items(self):
        local_id = self._local_item("Local Clip.mp4", "test:deletion-audit:local")
        cloud_id = _insert_media(
            unique_key="test:deletion-audit:cloud",
            source_type="cloud",
            torbox_kind="webdl",
            torbox_item_id="987654",
            title="Cloud Clip",
            file_name="Cloud Clip.mp4",
        )
        playlist = db.create_playlist_record(
            "Audit Mix",
            "Audit Mix.m3u",
            os.path.join(db.PLAYLIST_DIR, "Audit Mix.m3u"),
            [local_id, cloud_id],
        )

        response = self.client.post(
            f"/api/playlists/{playlist['id']}/delete-physical",
            json={"media_ids": [local_id, cloud_id], "delete_local": True, "delete_remote": False},
        )

        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertEqual(body["deleted_count"], 1)
        self.assertEqual(body["skipped_count"], 1)

        report = self._report()
        self.assertEqual(report["totals"]["deleted"], 1)
        self.assertEqual(report["totals"]["skipped"], 1)
        by_status = {entry["status"]: entry for entry in report["recent"]}
        self.assertEqual(by_status["skipped"]["playlist_id"], playlist["id"])
        self.assertEqual(by_status["skipped"]["source_type"], "cloud")
        self.assertIn("TorBox Cloud option was not selected", by_status["skipped"]["error"])


if __name__ == "__main__":
    unittest.main()