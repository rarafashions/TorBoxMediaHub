"""Phase 3 schema-only local catalog migration tests on disposable SQLite DBs."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import database_manager as db
import javword_catalog_service as javword_catalog
import smart_news_db


MIGRATION_ID = "tbh_v2_2_local_first_catalog_phase3"
PHASE5_MIGRATION_ID = "tbh_v2_3_local_first_catalog_phase5_metadata_assets"
CATALOG_TABLES = {
    "catalog_items",
    "catalog_identifiers",
    "catalog_sources",
    "catalog_source_observations",
    "catalog_source_links",
}
PHASE3_INDEXES = {
    "idx_catalog_items_domain",
    "idx_catalog_identifiers_primary",
    "idx_catalog_identifiers_item",
    "idx_catalog_sources_identity",
    "idx_catalog_source_observations_lookup",
    "idx_catalog_source_links_source",
}
PRESERVED_TABLES = (
    "media_items",
    "media_subtitles",
    "jav_local_catalog",
    "ds_catalog_items",
    "ds_selected_items",
    "ds_browse_items",
)


class LocalFirstCatalogMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tbh-local-catalog-phase3-")
        self.old_paths = {
            name: getattr(db, name)
            for name in ("DB_DIR", "DB_PATH", "BACKUP_DIR", "CACHE_DIR", "PLAYLIST_DIR")
        }
        root = self.temp.name
        db.DB_DIR = os.path.join(root, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(root, "backups")
        db.CACHE_DIR = os.path.join(root, "cache")
        db.PLAYLIST_DIR = os.path.join(root, "playlists")
        db.init_db()
        javword_catalog.ensure_jav_catalog_schema()

    def tearDown(self):
        for name, value in self.old_paths.items():
            setattr(db, name, value)
        self.temp.cleanup()

    def _remove_phase3_schema(self):
        with db.get_connection() as conn:
            for name in (
                "catalog_assets",
                "catalog_metadata_observations",
                "catalog_source_links",
                "catalog_source_observations",
                "catalog_sources",
                "catalog_identifiers",
                "catalog_items",
            ):
                conn.execute(f"DROP TABLE IF EXISTS {name}")
            conn.execute("DELETE FROM schema_migrations WHERE migration_id = ?", (MIGRATION_ID,))
            conn.execute("DELETE FROM schema_migrations WHERE migration_id = ?", (PHASE5_MIGRATION_ID,))
            conn.commit()

    @staticmethod
    def _table_fingerprint(conn, table):
        rows = conn.execute(f"SELECT * FROM {table} ORDER BY rowid").fetchall()
        payload = json.dumps([tuple(row) for row in rows], ensure_ascii=False, default=str)
        return len(rows), hashlib.sha256(payload.encode("utf-8")).hexdigest()

    @staticmethod
    def _catalog_objects(conn):
        expected_names = CATALOG_TABLES | PHASE3_INDEXES
        placeholders = ",".join("?" for _ in expected_names)
        return {
            (row["type"], row["name"], row["sql"])
            for row in conn.execute(
                "SELECT type, name, sql FROM sqlite_master "
                f"WHERE name IN ({placeholders}) ORDER BY type, name",
                tuple(sorted(expected_names)),
            )
        }

    @staticmethod
    def _database_fingerprint(path):
        conn = sqlite3.connect(path)
        try:
            objects = conn.execute(
                "SELECT type, name, sql FROM sqlite_master "
                "WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
            ).fetchall()
            tables = [row[1] for row in objects if row[0] == "table"]
            rows = {
                table: conn.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall()
                for table in tables
            }
        finally:
            conn.close()
        payload = json.dumps(
            {"objects": objects, "rows": rows}, ensure_ascii=False, default=str
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def test_init_creates_exact_five_table_schema_and_rerun_is_noop(self):
        with db.get_connection() as conn:
            names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'catalog_%'"
                )
            } & CATALOG_TABLES
            self.assertEqual(names, CATALOG_TABLES)
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_catalog_%'"
                )
            } & PHASE3_INDEXES
            self.assertEqual(
                indexes,
                PHASE3_INDEXES,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?",
                    (MIGRATION_ID,),
                ).fetchone()[0],
                1,
            )
            before = self._catalog_objects(conn)

        self.assertTrue(db._local_first_catalog_migration_already_applied())
        db.init_db()

        with db.get_connection() as conn:
            self.assertEqual(self._catalog_objects(conn), before)
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?",
                    (MIGRATION_ID,),
                ).fetchone()[0],
                1,
            )

    def test_upgrade_preserves_existing_rows_and_smart_database(self):
        smart_news_db.init_smart_db()
        with smart_news_db.get_connection() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO smart_keywords "
                "(keyword_key, category, intent_group, label, search_query, updated_at) "
                "VALUES ('phase3-sentinel', 'general', 'mood', 'Phase 3 sentinel', 'sentinel query', '2027-01-01T00:00:00')"
            )
            conn.commit()
            smart_sentinel_before = conn.execute(
                "SELECT keyword_key, category, label, search_query, updated_at "
                "FROM smart_keywords WHERE keyword_key='phase3-sentinel'"
            ).fetchone()
            smart_sentinel_before = tuple(smart_sentinel_before)
        smart_before = self._database_fingerprint(smart_news_db.get_smart_db_path())

        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO media_items (unique_key, source_type, file_name, title, content_category, created_at, updated_at) "
                "VALUES ('local:phase3-fixture', 'local', 'phase3.mp4', 'Phase 3 fixture', 'jav', 'a', 'b')"
            )
            media_id = conn.execute(
                "SELECT id FROM media_items WHERE unique_key='local:phase3-fixture'"
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO media_subtitles (media_id, language, subtitle_path, created_at, updated_at) "
                "VALUES (?, 'en', 'phase3.srt', 'a', 'b')",
                (media_id,),
            )
            conn.execute(
                "INSERT INTO jav_local_catalog (code_id, title, poster_url, fetched_at) "
                "VALUES ('ABP-123', 'JAV fixture', 'https://example.invalid/poster.jpg', 'a')"
            )
            conn.execute(
                "INSERT INTO ds_catalog_items (site_id, guid, title, created_at, updated_at) "
                "VALUES ('fixture-site', 'fixture-guid', 'DS fixture', 'a', 'b')"
            )
            conn.commit()
            before = {table: self._table_fingerprint(conn, table) for table in PRESERVED_TABLES}

        self._remove_phase3_schema()
        self.assertFalse(db._local_first_catalog_migration_already_applied())
        backup = db.create_db_backup()
        self.assertTrue(backup.get("backup_file"))
        with db.get_connection() as conn:
            db.migrate_local_first_catalog_schema(conn)
            conn.commit()

        with db.get_connection() as conn:
            after = {table: self._table_fingerprint(conn, table) for table in PRESERVED_TABLES}
            self.assertEqual(after, before)
            self.assertTrue(os.path.isfile(os.path.join(db.BACKUP_DIR, backup["backup_file"])))
        with smart_news_db.get_connection() as conn:
            self.assertEqual(
                tuple(
                    conn.execute(
                        "SELECT keyword_key, category, label, search_query, updated_at "
                        "FROM smart_keywords WHERE keyword_key='phase3-sentinel'"
                    ).fetchone()
                ),
                smart_sentinel_before,
            )
        self.assertEqual(
            self._database_fingerprint(smart_news_db.get_smart_db_path()),
            smart_before,
        )

    def test_backup_failure_aborts_before_catalog_ddl(self):
        self._remove_phase3_schema()
        with patch.object(db, "create_db_backup", return_value={"backup_file": ""}):
            with self.assertRaisesRegex(RuntimeError, "pre-migration database backup failed"):
                db.init_db()

        with db.get_connection() as conn:
            names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'catalog_%'"
                )
            } & (CATALOG_TABLES | {"catalog_metadata_observations", "catalog_assets"})
            self.assertEqual(names, set())
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?",
                    (MIGRATION_ID,),
                ).fetchone()[0],
                0,
            )

    def test_init_db_requires_a_verified_backup_before_applying_migration(self):
        self._remove_phase3_schema()
        with patch.object(db, "ensure_startup_safety", return_value={"checked": True}), patch.object(
            db, "create_db_backup", wraps=db.create_db_backup
        ) as backup:
            db.init_db()
        backup.assert_called_once()
        self.assertTrue(db._local_first_catalog_migration_already_applied())
        with db.get_connection() as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?",
                    (MIGRATION_ID,),
                ).fetchone()[0],
                1,
            )

    def test_constraint_contract_and_foreign_key_behavior(self):
        with db.get_connection() as conn:
            now = "2027-01-01T00:00:00"
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                "VALUES ('jav', 'release', 'JAV fixture', ?, ?)",
                (now, now),
            )
            item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at) "
                "VALUES (?, 'jav_code', 'ABP-123', 1, ?)",
                (item_id, now),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                    "VALUES ('indo', 'release', 'Out of scope', ?, ?)",
                    (now, now),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                    "VALUES ('jav', 'episode', 'Unsupported media type', ?, ?)",
                    (now, now),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at) "
                    "VALUES (?, 'jav_code', 'ABP-123', 0, ?)",
                    (item_id, now),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at) "
                    "VALUES (?, 'jav_code', 'ABP-124', 1, ?)",
                    (item_id, now),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_sources (source_kind, identity_kind, identity_scope, release_identity, created_at, updated_at) "
                    "VALUES ('torrent', 'nzb_guid', 'drunkenslug', 'bad-pair', ?, ?)",
                    (now, now),
                )

            conn.execute(
                "INSERT INTO catalog_sources (source_kind, identity_kind, identity_scope, release_identity, created_at, updated_at) "
                "VALUES ('torrent', 'infohash', 'global', ?, ?, ?)",
                ("a" * 40, now, now),
            )
            source_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_sources (source_kind, identity_kind, identity_scope, release_identity, created_at, updated_at) "
                    "VALUES ('torrent', 'infohash', 'global', ?, ?, ?)",
                    ("a" * 40, now, now),
                )
            conn.execute(
                "INSERT INTO catalog_source_observations (source_id, provider_key, category, association_scope, association_key, first_observed_at, last_observed_at) "
                "VALUES (?, 'javword', 'jav', 'ai_curator_pick', 'pick-1', ?, ?)",
                (source_id, now, now),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_source_observations (source_id, provider_key, category, association_scope, association_key, first_observed_at, last_observed_at) "
                    "VALUES (?, 'javword', 'indo_movie', 'ai_curator_pick', 'pick-1', ?, ?)",
                    (source_id, now, now),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_source_observations (source_id, provider_key, category, association_scope, association_key, first_observed_at, last_observed_at) "
                    "VALUES (?, 'javword', 'jav', 'ai_curator_pick', 'pick-1', ?, ?)",
                    (source_id, now, now),
                )
            conn.execute(
                "INSERT INTO catalog_source_links (catalog_item_id, source_id, category, link_method, created_at) "
                "VALUES (?, ?, 'jav', 'exact_release_code', ?)",
                (item_id, source_id, now),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_source_links (catalog_item_id, source_id, category, link_method, created_at) "
                    "VALUES (?, ?, 'jav', 'exact_release_code', ?)",
                    (item_id, source_id, now),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("DELETE FROM catalog_sources WHERE id = ?", (source_id,))
            conn.execute("DELETE FROM catalog_items WHERE id = ?", (item_id,))
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM catalog_identifiers WHERE catalog_item_id = ?", (item_id,)
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM catalog_source_links WHERE catalog_item_id = ?", (item_id,)
                ).fetchone()[0],
                0,
            )
            conn.rollback()

    def test_failed_ddl_rolls_back_all_catalog_objects(self):
        path = os.path.join(self.temp.name, "rollback.db")

        class FailingConnection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if "CREATE TABLE IF NOT EXISTS catalog_sources" in sql:
                    raise sqlite3.OperationalError("simulated catalog DDL failure")
                return super().execute(sql, parameters)

        conn = sqlite3.connect(path, factory=FailingConnection)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("CREATE TABLE schema_migrations (migration_id TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        with self.assertRaisesRegex(sqlite3.OperationalError, "simulated catalog DDL failure"):
            db.migrate_local_first_catalog_schema(conn)
        names = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'catalog_%'"
            )
        }
        self.assertEqual(names, set())
        self.assertEqual(
            conn.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?", (MIGRATION_ID,)
            ).fetchone()[0],
            0,
        )
        conn.close()


if __name__ == "__main__":
    unittest.main()
