"""Smart App database participates in backup, restore, reset, and erase."""

import os
import tempfile
import unittest
import zipfile

import database_manager as db
import library_maintenance as lm
import smart_news_db as smart_db


class SmartDbBackupTests(unittest.TestCase):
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
        os.makedirs(db.BACKUP_DIR, exist_ok=True)
        os.makedirs(db.CACHE_DIR, exist_ok=True)
        os.makedirs(db.PLAYLIST_DIR, exist_ok=True)
        db.init_db()
        smart_db.init_smart_db()

    def tearDown(self):
        for key, value in self._old.items():
            setattr(db, key, value)
        self.tmp.cleanup()

    def _seed_private_data(self):
        smart_db.record_behavior_event("general", "ai_prompt", "dune", label="Dune")
        smart_db.upsert_taste_profile("general", {"sci-fi": 3}, "Likes sci-fi", 4)
        smart_db.upsert_topic_watch("w1", "general", "Dune", "dune", plan={"search_query": "dune"})
        smart_db.set_scrape_cache("cache-1", "general", "Test", {"items": [1]})
        smart_db.upsert_pick({
            "pick_key": "topic_private", "category": "general", "title": "Private pick",
            "updated_at": "2026-01-01T00:00:00",
        })
        smart_db.upsert_pick({
            "pick_key": "editorial_keep", "category": "general", "title": "Editorial pick",
            "updated_at": "2026-01-01T00:00:00",
        })

    def _count(self, sql):
        with smart_db.get_connection() as conn:
            return int(conn.execute(sql).fetchone()[0] or 0)

    def test_backup_and_restore_round_trip_restores_private_news_data(self):
        self._seed_private_data()
        backup = db.create_db_backup()
        self.assertTrue(backup["has_smart"])
        listed = db.list_db_backups()
        self.assertEqual(len(listed), 1)
        self.assertTrue(listed[0]["has_smart"])
        sidecar = os.path.join(db.BACKUP_DIR, listed[0]["file_name"][:-3] + ".smart.db")
        self.assertTrue(os.path.isfile(sidecar))

        smart_db.erase_private_data()
        self.assertEqual(self._count("SELECT COUNT(*) FROM user_behavior_events"), 0)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_topic_watches"), 0)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_curated_picks WHERE pick_key LIKE 'topic_%'"), 0)

        self.assertTrue(db.restore_db_backup(backup["backup_file"]))
        self.assertEqual(self._count("SELECT COUNT(*) FROM user_behavior_events"), 1)
        self.assertEqual(self._count("SELECT COUNT(*) FROM user_taste_profile"), 1)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_topic_watches"), 1)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_scrape_cache"), 1)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_curated_picks WHERE pick_key = 'topic_private'"), 1)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_curated_picks WHERE pick_key = 'editorial_keep'"), 1)

    def test_erase_private_data_keeps_editorial_content(self):
        self._seed_private_data()
        smart_db.upsert_article({
            "article_key": "keep-article", "category": "general", "title": "Keep me",
        })
        counts = smart_db.erase_private_data()
        self.assertEqual(counts["behavior_events"], 1)
        self.assertEqual(counts["topic_watches"], 1)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_news_articles WHERE article_key = 'keep-article'"), 1)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_curated_picks WHERE pick_key = 'editorial_keep'"), 1)

    def test_main_only_backup_fails_closed_when_smart_db_exists(self):
        self._seed_private_data()
        backup = db.create_db_backup()
        sidecar = os.path.join(db.BACKUP_DIR, backup["backup_file"][:-3] + ".smart.db")
        os.remove(sidecar)
        listed = db.list_db_backups()
        self.assertFalse(listed[0]["has_smart"])
        smart_db.record_behavior_event("general", "ai_prompt", "second")
        self.assertEqual(self._count("SELECT COUNT(*) FROM user_behavior_events"), 2)
        report = db.restore_db_backup_with_report(backup["backup_file"])
        self.assertFalse(report["ok"])
        self.assertTrue(report["smart_untouched"])
        self.assertIn("Smart App sidecar", report["error"])
        self.assertEqual(self._count("SELECT COUNT(*) FROM user_behavior_events"), 2)

    def test_erase_all_media_data_clears_private_smart_data(self):
        self._seed_private_data()
        result = db.erase_all_media_data()
        self.assertEqual(result["smart_data_cleared"]["behavior_events"], 1)
        self.assertEqual(self._count("SELECT COUNT(*) FROM user_behavior_events"), 0)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_curated_picks WHERE pick_key = 'editorial_keep'"), 1)

    def test_reset_all_metadata_clears_taste_profile(self):
        self._seed_private_data()
        db.reset_all_metadata()
        self.assertEqual(self._count("SELECT COUNT(*) FROM user_behavior_events"), 0)
        self.assertEqual(self._count("SELECT COUNT(*) FROM user_taste_profile"), 0)
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_curated_picks WHERE pick_key = 'editorial_keep'"), 1)

    def test_library_maintenance_zip_includes_and_restores_smart_database(self):
        self._seed_private_data()
        backup = lm.create_backup()
        archive = os.path.join(db.BACKUP_DIR, backup["file_name"])
        with zipfile.ZipFile(archive) as z:
            self.assertIn("smart_app.sqlite3", z.namelist())
        smart_db.erase_private_data()
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_topic_watches"), 0)
        result = lm.restore_backup(backup["file_name"])
        self.assertTrue(result["restored"])
        self.assertTrue(result["restored_smart"])
        self.assertEqual(self._count("SELECT COUNT(*) FROM smart_topic_watches"), 1)


if __name__ == "__main__":
    unittest.main()
