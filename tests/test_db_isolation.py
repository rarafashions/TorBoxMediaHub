"""Guard: the test suite must never touch the production database.

A previous regression let ``tests/test_curated_films.py`` (which truncates
``curated_films`` in ``setUp``) run against ``database/torbox_media_hub.db``
because another test module imported ``database_manager`` first during
discovery, so ``TBH_DATA_DIR`` was resolved before the test bootstrap ran.

These tests pin the policy of ``database_manager._resolve_data_dir`` and fail
loudly if the running process is pointed at the project's own database.
"""

import os
import unittest

import database_manager as db

PROJECT_DB_DIR = os.path.join(db.BASE_DIR, "database")
PRODUCTION_DB_PATH = os.path.join(PROJECT_DB_DIR, "torbox_media_hub.db")


class DataDirPolicyTests(unittest.TestCase):
    def test_explicit_env_wins(self):
        custom = os.path.join(db.BASE_DIR, "some-custom-dir")
        resolved = db._resolve_data_dir(environ={"TBH_DATA_DIR": custom}, test_mode=True)
        self.assertEqual(os.path.abspath(resolved), os.path.abspath(custom))

    def test_test_runner_uses_throwaway_directory(self):
        resolved = db._resolve_data_dir(environ={}, test_mode=True)
        self.assertNotEqual(os.path.abspath(resolved), db.BASE_DIR)
        self.assertTrue(os.path.isdir(resolved))
        self.assertNotIn(os.path.abspath(PROJECT_DB_DIR), os.path.abspath(resolved))

    def test_production_default_is_project_root(self):
        resolved = db._resolve_data_dir(environ={}, test_mode=False)
        self.assertEqual(os.path.abspath(resolved), db.BASE_DIR)

    def test_auto_detects_running_under_unittest(self):
        resolved = db._resolve_data_dir(environ={}, test_mode=None)
        self.assertNotEqual(os.path.abspath(resolved), db.BASE_DIR)


class ProductionDatabaseGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db.init_db()

    def test_process_is_not_pointed_at_production_db(self):
        active = os.path.abspath(db.DB_PATH)
        self.assertNotEqual(active, os.path.abspath(PRODUCTION_DB_PATH),
                            "test suite resolved the production database path")
        self.assertFalse(
            active.startswith(os.path.abspath(PROJECT_DB_DIR) + os.sep),
            f"test suite database lives inside the project database directory: {active}",
        )

    def test_active_database_is_writeable_and_isolated(self):
        self.assertTrue(os.path.isdir(os.path.dirname(db.DB_PATH)))
        self.assertTrue(os.path.exists(db.DB_PATH),
                        "isolated test database was not initialised")


if __name__ == "__main__":
    unittest.main()