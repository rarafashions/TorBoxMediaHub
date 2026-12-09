"""GUI v6 bulk physical delete from a playlist.

The playlist modal selects several items and asks the backend to remove their
physical files from Local Disk and/or TorBox Cloud. The endpoint must stay scoped
to the playlist, skip items whose storage was not chosen, and keep the Library
row whenever the physical delete fails.
"""

import os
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
        "unique_key": "test:playlist-delete:1",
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


def _media_exists(media_id: int) -> bool:
    with db.get_connection() as conn:
        row = conn.execute("SELECT 1 FROM media_items WHERE id = ?", (media_id,)).fetchone()
    return row is not None


def _playlist_member(playlist_id: int, media_id: int) -> bool:
    with db.get_connection() as conn:
        row = conn.execute(
            "SELECT 1 FROM playlist_items WHERE playlist_id = ? AND media_id = ?",
            (playlist_id, media_id),
        ).fetchone()
    return row is not None


class PlaylistPhysicalDeleteTests(unittest.TestCase):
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

    def _local_item(self, name: str, unique_key: str):
        path = os.path.join(self.temp_dir.name, name)
        with open(path, "wb") as handle:
            handle.write(b"video")
        return _insert_media(unique_key=unique_key, title=name, file_name=name, file_path=path)

    def _cloud_item(self, name: str, unique_key: str, item_id: str):
        return _insert_media(
            unique_key=unique_key,
            source_type="cloud",
            torbox_kind="webdl",
            torbox_item_id=item_id,
            title=name,
            file_name=name,
        )

    def _playlist(self, name: str, media_ids):
        file_path = os.path.join(db.PLAYLIST_DIR, f"{name}.m3u")
        return db.create_playlist_record(name, f"{name}.m3u", file_path, media_ids)

    def test_delete_selected_local_and_cloud_files(self):
        local_id = self._local_item("Local Clip.mp4", "test:playlist-delete:local")
        local_path = db.get_media_item(local_id)["file_path"]
        cloud_id = self._cloud_item("Cloud Clip", "test:playlist-delete:cloud", "555")
        pl = self._playlist("Mixed", [local_id, cloud_id])
        db.save_settings({"torbox_api_key": "test-key"})

        class _Response:
            status_code = 200
            text = ""

        with patch.object(media_actions.meta_eng.HTTP_SESSION, "post", return_value=_Response()) as post:
            response = self.client.post(
                f"/api/playlists/{pl['id']}/delete-physical",
                json={
                    "media_ids": [local_id, cloud_id],
                    "delete_local": True,
                    "delete_remote": True,
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["deleted_count"], 2)
        self.assertEqual(body["failed_count"], 0)
        self.assertEqual(body["skipped_count"], 0)
        self.assertTrue(body["m3u_regenerated"])
        self.assertEqual(post.call_count, 1)

        self.assertFalse(os.path.exists(local_path))
        self.assertFalse(_media_exists(local_id))
        self.assertFalse(_media_exists(cloud_id))
        self.assertFalse(_playlist_member(pl["id"], local_id))
        self.assertFalse(_playlist_member(pl["id"], cloud_id))
        self.assertEqual(body["playlist"]["item_count"], 0)
        with db.get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM media_tombstones").fetchone()[0], 2)

        with open(pl["file_path"], encoding="utf-8") as handle:
            m3u = handle.read()
        self.assertIn("#PLAYLIST:Mixed", m3u)
        self.assertNotIn("Local Clip", m3u)
        self.assertNotIn("Cloud Clip", m3u)

    def test_storage_toggle_skips_the_other_source(self):
        local_id = self._local_item("Local Clip.mp4", "test:playlist-delete:local")
        local_path = db.get_media_item(local_id)["file_path"]
        cloud_id = self._cloud_item("Cloud Clip", "test:playlist-delete:cloud", "556")
        pl = self._playlist("Scoped", [local_id, cloud_id])
        db.save_settings({"torbox_api_key": "test-key"})

        with patch.object(media_actions.meta_eng.HTTP_SESSION, "post") as post:
            response = self.client.post(
                f"/api/playlists/{pl['id']}/delete-physical",
                json={
                    "media_ids": [local_id, cloud_id],
                    "delete_local": True,
                    "delete_remote": False,
                },
            )

        body = response.get_json()
        self.assertEqual(body["deleted_count"], 1)
        self.assertEqual(body["skipped_count"], 1)
        self.assertEqual(body["failed_count"], 0)
        self.assertEqual(post.call_count, 0)
        self.assertFalse(os.path.exists(local_path))
        self.assertFalse(_media_exists(local_id))
        self.assertTrue(_media_exists(cloud_id))
        self.assertTrue(_playlist_member(pl["id"], cloud_id))
        skipped = [entry for entry in body["results"] if entry.get("skipped")]
        self.assertEqual(skipped[0]["media_id"], cloud_id)

    def test_preserved_source_never_calls_the_other_deleter(self):
        local_id = self._local_item("Local Clip.mp4", "test:playlist-delete:local")
        local_path = db.get_media_item(local_id)["file_path"]
        cloud_id = self._cloud_item("Cloud Clip", "test:playlist-delete:cloud", "557")
        pl = self._playlist("Cloud Only", [local_id, cloud_id])
        db.save_settings({"torbox_api_key": "test-key"})

        class _Response:
            status_code = 200
            text = ""

        with patch.object(media_actions.meta_eng.HTTP_SESSION, "post", return_value=_Response()) as post:
            response = self.client.post(
                f"/api/playlists/{pl['id']}/delete-physical",
                json={
                    "media_ids": [local_id, cloud_id],
                    "delete_local": False,
                    "delete_remote": True,
                },
            )

        body = response.get_json()
        self.assertEqual(body["deleted_count"], 1)
        self.assertEqual(body["skipped_count"], 1)
        self.assertEqual(post.call_count, 1)
        self.assertTrue(os.path.exists(local_path))
        self.assertTrue(_media_exists(local_id))
        self.assertFalse(_media_exists(cloud_id))
        self.assertTrue(_playlist_member(pl["id"], local_id))

    def test_media_outside_the_playlist_is_never_deleted(self):
        inside_id = self._local_item("Inside.mp4", "test:playlist-delete:inside")
        outside_id = self._local_item("Outside.mp4", "test:playlist-delete:outside")
        outside_path = db.get_media_item(outside_id)["file_path"]
        pl = self._playlist("Guarded", [inside_id])

        response = self.client.post(
            f"/api/playlists/{pl['id']}/delete-physical",
            json={"media_ids": [outside_id], "delete_local": True, "delete_remote": True},
        )

        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["partial"])
        self.assertEqual(body["deleted_count"], 0)
        self.assertEqual(body["skipped_count"], 1)
        self.assertTrue(os.path.exists(outside_path))
        self.assertTrue(_media_exists(outside_id))

    def test_request_validation(self):
        pl = self._playlist("Empty", [])

        missing = self.client.post(
            "/api/playlists/9999/delete-physical",
            json={"media_ids": [1]},
        )
        self.assertEqual(missing.status_code, 404)

        empty = self.client.post(
            f"/api/playlists/{pl['id']}/delete-physical",
            json={"media_ids": []},
        )
        self.assertEqual(empty.status_code, 400)

        no_target = self.client.post(
            f"/api/playlists/{pl['id']}/delete-physical",
            json={"media_ids": [1], "delete_local": False, "delete_remote": False},
        )
        self.assertEqual(no_target.status_code, 400)


if __name__ == "__main__":
    unittest.main()