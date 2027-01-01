"""Pack lock summary and explicit lock override helpers."""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime

import database_manager as db


class PackLockOverrideTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tbh-pack-lock-")
        self.old = {
            name: getattr(db, name)
            for name in (
                "DATA_DIR",
                "DB_DIR",
                "DB_PATH",
                "BACKUP_DIR",
                "CACHE_DIR",
                "PLAYLIST_DIR",
            )
        }
        root = self.tmp.name
        db.DATA_DIR = root
        db.DB_DIR = os.path.join(root, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(root, "backups")
        db.CACHE_DIR = os.path.join(root, "cache")
        db.PLAYLIST_DIR = os.path.join(root, "playlists")
        for path in (db.DB_DIR, db.BACKUP_DIR, db.CACHE_DIR, db.PLAYLIST_DIR):
            os.makedirs(path, exist_ok=True)
        db.init_db()
        now = datetime.now().isoformat(timespec="seconds")
        with db.get_connection() as conn:
            # Pack A: three eligible videos, all classification-locked, plus
            # one manually classified JAV child that must not be touched.
            for index in range(3):
                conn.execute(
                    """INSERT INTO media_items (
                         unique_key, source_type, torbox_kind, torbox_item_id,
                         parent_name, file_name, title, content_category,
                         classification_status, classification_method,
                         classification_locked, title_is_manual, is_adult,
                         created_at, updated_at
                       ) VALUES (?, 'cloud', 'torrent', '9001', ?, ?, ?,
                                 'english_adult', 'manually_classified', 'manual',
                                 1, 0, 1, ?, ?)""",
                    (
                        f"locked-{index}",
                        "ShoplyfterMYLF 1080p Site Rip - Current as of 2nd Jan 2024",
                        f"ShoplyfterMYLF.19.11.08.Scene.{index + 1}.1080p.mp4",
                        f"ShoplyfterMYLF Scene {index + 1}",
                        now,
                        now,
                    ),
                )
            conn.execute(
                """INSERT INTO media_items (
                     unique_key, source_type, torbox_kind, torbox_item_id,
                     parent_name, file_name, title, content_category,
                     classification_status, classification_method,
                     classification_locked, title_is_manual, is_adult,
                     created_at, updated_at
                   ) VALUES ('locked-jav', 'cloud', 'torrent', '9001', ?,
                             'SKY-1080.mp4', 'SKY-1080', 'jav',
                             'manually_classified', 'manual', 1, 0, 1, ?, ?)""",
                (
                    "ShoplyfterMYLF 1080p Site Rip - Current as of 2nd Jan 2024",
                    now,
                    now,
                ),
            )
            # Pack B: manual title protection remains a separate guard.
            for index in range(3):
                conn.execute(
                    """INSERT INTO media_items (
                         unique_key, source_type, torbox_kind, torbox_item_id,
                         parent_name, file_name, title, content_category,
                         classification_status, classification_method,
                         classification_locked, title_is_manual, is_adult,
                         created_at, updated_at
                       ) VALUES (?, 'cloud', 'torrent', '9002', ?, ?, ?,
                                 'general_movie', 'manually_classified', 'manual',
                                 1, ?, 0, ?, ?)""",
                    (
                        f"manual-{index}",
                        "Other Pack Site Rip",
                        f"Other Pack Scene {index + 1}.mp4",
                        f"Other Pack Scene {index + 1}",
                        1 if index == 0 else 0,
                        now,
                        now,
                    ),
                )
            conn.commit()

    def tearDown(self):
        for name, value in self.old.items():
            setattr(db, name, value)
        self.tmp.cleanup()

    def _summary(self, item_id, parent):
        return db.pack_lock_summaries().get(db.pack_key("torrent", item_id), {})

    def test_summary_counts_only_pack_videos_and_unlock_preserves_title_lock(self):
        summary_a = self._summary("9001", "ShoplyfterMYLF 1080p Site Rip - Current as of 2nd Jan 2024")
        self.assertEqual(summary_a["classification_locked_files"], 3)
        self.assertEqual(summary_a["manual_title_files"], 0)
        self.assertEqual(summary_a["video_files"], 3)
        summary_b = self._summary("9002", "Other Pack Site Rip")
        self.assertEqual(summary_b["manual_title_files"], 1)
        self.assertEqual(summary_b["classification_locked_files"], 3)

        self.assertEqual(db.unlock_pack_classification_locks("torrent", "9001"), 3)
        with db.get_connection() as conn:
            rows = {
                row["unique_key"]: dict(row)
                for row in conn.execute("SELECT * FROM media_items").fetchall()
            }
            history = conn.execute(
                "SELECT media_id, previous_locked, new_locked, changed_by "
                "FROM media_classification_history ORDER BY id"
            ).fetchall()
        self.assertTrue(all(rows[f"locked-{i}"]["classification_locked"] == 0 for i in range(3)))
        self.assertEqual(rows["locked-jav"]["classification_locked"], 1)
        self.assertEqual(rows["manual-0"]["title_is_manual"], 1)
        self.assertEqual(rows["manual-0"]["classification_locked"], 1)
        self.assertEqual(len(history), 3)
        self.assertTrue(all(row["previous_locked"] == 1 and row["new_locked"] == 0 for row in history))
        self.assertTrue(all(row["changed_by"] == "pack_override" for row in history))

    def test_unlock_allows_previously_locked_pack_to_group(self):
        with db.get_connection() as conn:
            db.consolidate_series_groups(conn)
            conn.commit()
        before = self._summary("9001", "ShoplyfterMYLF 1080p Site Rip - Current as of 2nd Jan 2024")
        self.assertEqual(before["classification_locked_files"], 3)
        with db.get_connection() as conn:
            audit = conn.execute(
                "SELECT decision, reason FROM pack_audit WHERE torbox_item_id='9001'"
            ).fetchone()
        self.assertEqual(audit["decision"], "skipped")
        self.assertEqual(audit["reason"], "classification_locked")

        db.unlock_pack_classification_locks("torrent", "9001")
        with db.get_connection() as conn:
            db.consolidate_series_groups(conn)
            conn.commit()
            rows = conn.execute(
                "SELECT content_category, episode_num, series_title FROM media_items "
                "WHERE torbox_item_id='9001' AND content_category='english_adult' ORDER BY id"
            ).fetchall()
            audit = conn.execute(
                "SELECT decision, reason, video_files FROM pack_audit WHERE torbox_item_id='9001'"
            ).fetchone()
        self.assertEqual([row["episode_num"] for row in rows], [1, 2, 3])
        self.assertEqual({row["content_category"] for row in rows}, {"english_adult"})
        self.assertEqual({row["series_title"] for row in rows}, {"ShoplyfterMYLF"})
        self.assertEqual(audit["decision"], "grouped")
        self.assertEqual(audit["reason"], "auto")
        self.assertEqual(audit["video_files"], 3)


if __name__ == "__main__":
    unittest.main()
