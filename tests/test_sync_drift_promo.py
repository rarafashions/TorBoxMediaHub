"""Sync drift reporting, refresh_existing, promo upsert stability, and bootstrap count."""

import os
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import app as app_module
import classification_engine as classifier
import database_manager as db
import routes_tasks
import torbox_sync


class _SyncDriftDbMixin:
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._old = {
            "DATA_DIR": db.DATA_DIR,
            "DB_DIR": db.DB_DIR,
            "DB_PATH": db.DB_PATH,
            "BACKUP_DIR": db.BACKUP_DIR,
            "CACHE_DIR": db.CACHE_DIR,
            "PLAYLIST_DIR": db.PLAYLIST_DIR,
        }
        root = self.tmp.name
        db.DATA_DIR = root
        db.DB_DIR = os.path.join(root, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(root, "backups")
        db.CACHE_DIR = os.path.join(root, "cache")
        db.PLAYLIST_DIR = os.path.join(root, "playlists")
        os.makedirs(db.DB_DIR, exist_ok=True)
        db.init_db()

    def tearDown(self):
        for key, value in self._old.items():
            setattr(db, key, value)
        self.tmp.cleanup()

    def _insert_media(self, unique_key, *, status, version, locked=0):
        with db.get_connection() as conn:
            cur = conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, content_category, "
                "classification_status, classification_locked, classifier_version, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    unique_key, "Dune.2021.mkv", "Dune", "general_movie",
                    status, locked, version, "2026-01-01", "2026-01-01",
                ),
            )
            return int(cur.lastrowid)


class SyncDriftTests(_SyncDriftDbMixin, unittest.TestCase):
    def test_drift_count_covers_only_unlocked_stale_rows(self):
        self._insert_media("stale", status="classified", version="old-classifier")
        self._insert_media("current", status="classified", version=classifier.CLASSIFIER_VERSION)
        self._insert_media("pending-current", status="pending", version=classifier.CLASSIFIER_VERSION)
        self._insert_media("manual", status="manually_classified", version="old-classifier")
        self._insert_media("stale-but-locked", status="classified", version="old-classifier", locked=1)

        self.assertEqual(db.count_needs_reclassify(), 2)
        stats = db.get_telemetry_stats()
        self.assertEqual(stats["needs_reclassify_count"], 2)
        candidates = [row["unique_key"] for row in db.get_reclassify_candidates()]
        self.assertIn("stale", candidates)
        self.assertIn("pending-current", candidates)
        self.assertNotIn("current", candidates)
        self.assertNotIn("manual", candidates)
        self.assertNotIn("stale-but-locked", candidates)

    def test_saving_a_verdict_clears_the_drift(self):
        media_id = self._insert_media("stale-2", status="classified", version="old-classifier")
        self.assertEqual(db.count_needs_reclassify(), 1)
        db.save_classification_result(
            media_id,
            {
                "classification_status": "classified",
                "detected_category": "general_movie",
                "normalized_title": "Dune",
                "classification_method": "title_plus_year",
                "category_confidence": 90,
                "signals": [],
            },
            apply_category=False,
            apply_title=False,
        )
        self.assertEqual(db.count_needs_reclassify(), 0)
        self.assertNotIn("stale-2", [row["unique_key"] for row in db.get_reclassify_candidates()])

    def test_sync_route_passes_refresh_existing_and_preserve_missing(self):
        client = app_module.app.test_client()
        task_mgr = MagicMock()
        task_mgr.start.return_value = True
        task_mgr.status.return_value = {"running": True}
        with patch.object(routes_tasks, "TASK_MGR", task_mgr), \
             patch.object(routes_tasks.job_registry, "spawn") as spawn:
            resp = client.post(
                "/api/tasks/sync-torbox",
                json={"refresh_existing": True, "preserve_missing": True},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["ok"])
        self.assertEqual(spawn.call_args.kwargs["kwargs"]["refresh_existing"], True)
        self.assertEqual(spawn.call_args.kwargs["kwargs"]["preserve_missing"], True)

    def test_sync_route_defaults_refresh_existing_to_false(self):
        client = app_module.app.test_client()
        task_mgr = MagicMock()
        task_mgr.start.return_value = True
        task_mgr.status.return_value = {"running": True}
        with patch.object(routes_tasks, "TASK_MGR", task_mgr), \
             patch.object(routes_tasks.job_registry, "spawn") as spawn:
            client.post("/api/tasks/sync-torbox", json={})
        self.assertEqual(spawn.call_args.kwargs["kwargs"]["refresh_existing"], False)

    def test_worker_forwards_refresh_existing(self):
        with patch.object(torbox_sync.db, "sync_run_start", return_value=7), \
             patch.object(torbox_sync, "_run_cloud_sync", return_value={"ok": True}) as run:
            torbox_sync._sync_torbox_cloud_worker(refresh_existing=True)
        run.assert_called_once_with(7, False, None, True, False, True)


class PromoUpsertStabilityTests(_SyncDriftDbMixin, unittest.TestCase):
    def test_legacy_promo_table_is_migrated_with_last_seen_at(self):
        with db.get_connection() as conn:
            conn.execute("DROP TABLE promo_ad_candidates")
            conn.execute(
                """CREATE TABLE promo_ad_candidates (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    unique_key TEXT UNIQUE NOT NULL,
                    source_type TEXT NOT NULL,
                    torbox_kind TEXT,
                    torbox_item_id TEXT,
                    torbox_file_id TEXT,
                    parent_name TEXT,
                    file_name TEXT NOT NULL,
                    file_path TEXT,
                    file_size INTEGER NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL DEFAULT '',
                    dismissed INTEGER NOT NULL DEFAULT 0,
                    detected_at TEXT NOT NULL
                )"""
            )
            conn.execute(
                "INSERT INTO promo_ad_candidates (unique_key, source_type, file_name, detected_at) "
                "VALUES ('legacy', 'local', 'manko.fun.mp4', '2026-01-01T00:00:00')"
            )
            conn.commit()

        db.migrate_promo_ad_schema()
        with db.get_connection() as conn:
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(promo_ad_candidates)")}
            row = conn.execute(
                "SELECT last_seen_at FROM promo_ad_candidates WHERE unique_key = 'legacy'"
            ).fetchone()
        self.assertIn("last_seen_at", cols)
        self.assertEqual(row["last_seen_at"], "2026-01-01T00:00:00")

    def test_dismissed_candidate_stays_dismissed_and_last_seen_updates(self):
        entry = {
            "unique_key": "cloud:torrent:1:2",
            "source_type": "cloud",
            "torbox_kind": "torrent",
            "torbox_item_id": "1",
            "torbox_file_id": "2",
            "file_name": "manko.fun.mp4",
            "file_size": 1000,
        }
        cid = db.upsert_promo_ad_candidate(entry, "promo marker")
        self.assertTrue(db.dismiss_promo_ad_candidate(cid))
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE promo_ad_candidates SET last_seen_at = ? WHERE id = ?",
                ("2000-01-01T00:00:00", cid),
            )
            conn.commit()

        again = db.upsert_promo_ad_candidate(dict(entry), "promo marker")
        self.assertEqual(again, cid)
        row = db.get_promo_ad_candidate(cid)
        self.assertEqual(row["dismissed"], 1)
        self.assertNotEqual(row["last_seen_at"], "2000-01-01T00:00:00")
        self.assertNotIn(cid, [item["id"] for item in db.list_promo_ad_candidates()])

    def test_changed_reason_and_size_are_recorded(self):
        entry = {
            "unique_key": "local:changed",
            "source_type": "local",
            "file_name": "clip.mp4",
            "file_size": 100,
        }
        cid = db.upsert_promo_ad_candidate(entry, "old reason")
        db.upsert_promo_ad_candidate(dict(entry, file_size=250), "new reason")
        row = db.get_promo_ad_candidate(cid)
        self.assertEqual(row["file_size"], 250)
        self.assertEqual(row["reason"], "new reason")
        self.assertTrue(row["last_seen_at"])


if __name__ == "__main__":
    unittest.main()
