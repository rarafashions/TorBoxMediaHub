"""Disposable-DB tests for the explicit JAV catalog identity seed service."""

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
import local_first_catalog_identity_seed as seed_service
from local_first_catalog_identity_seed import (
    apply_jav_local_catalog_identity_seed,
    run_jav_local_catalog_identity_seed_dry_run,
)


NOW = "2027-01-02T12:00:00"


class LocalFirstCatalogIdentitySeedTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tbh-jav-identity-seed-")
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

    @staticmethod
    def _table_payload(conn, names):
        payload = {}
        for name in names:
            quoted_name = '"' + name.replace('"', '""') + '"'
            columns = [row[1] for row in conn.execute(f"PRAGMA table_info({quoted_name})")]
            order = ", ".join('"' + column.replace('"', '""') + '"' for column in columns)
            payload[name] = [
                tuple(row) for row in conn.execute(f"SELECT * FROM {quoted_name} ORDER BY {order}")
            ]
        return payload

    @classmethod
    def _fingerprint(cls, conn):
        names = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        payload = cls._table_payload(conn, names)
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()

    @classmethod
    def _non_seed_fingerprint(cls, conn):
        names = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' "
                "AND name NOT IN ('catalog_items','catalog_identifiers') ORDER BY name"
            )
        ]
        payload = cls._table_payload(conn, names)
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()

    @staticmethod
    def _add_source(code, title="Source title"):
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO jav_local_catalog (code_id, title, fetched_at) VALUES (?, ?, ?)",
                (code, title, NOW),
            )

    def test_dry_run_is_read_only_and_reports_empty_catalog_state(self):
        self._add_source("ABP-123", "A source title")
        self._add_source("not a code", "Ignored title")
        with db.get_connection() as conn:
            before = self._fingerprint(conn)

        result = run_jav_local_catalog_identity_seed_dry_run(db.DB_PATH)

        self.assertTrue(result["ok"])
        self.assertEqual(result["source_rows_scanned"], 2)
        self.assertEqual(result["strict_valid_rows"], 1)
        self.assertEqual(result["distinct_canonical_codes"], 1)
        self.assertEqual(result["skipped_invalid_codes"], 1)
        self.assertEqual(result["skipped_reasons"]["no_strict_production_code"], 1)
        self.assertEqual(result["would_create"], 1)
        self.assertEqual(result["existing"], 0)
        self.assertEqual(result["conflicts"], 0)
        self.assertEqual(result["catalog_items_total"], 0)
        self.assertEqual(result["catalog_identifiers_total"], 0)
        self.assertFalse(result["identity_seeded"])
        self.assertTrue(result["read_only"])
        self.assertEqual(result["writes"], 0)
        self.assertNotIn("A source title", str(result))
        with db.get_connection() as conn:
            self.assertEqual(self._fingerprint(conn), before)

    def test_apply_creates_one_primary_identity_and_second_run_is_idempotent(self):
        self._add_source("ABP-123", "  First source title  ")
        self._add_source("ABP-124", "")
        self._add_source("EK-123", "Two-letter prefix")
        self._add_source("NGHJ-123", "Unlisted prefix")
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, created_at, updated_at) "
                "VALUES ('seed-test-media', 'Seed.mkv', 'Manual library title', ?, ?)",
                (NOW, NOW),
            )
            media_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO media_subtitles "
                "(media_id, language, subtitle_path, subtitle_source, created_at, updated_at) "
                "VALUES (?, 'en', 'cache/subtitles/test.srt', 'embedded', ?, ?)",
                (media_id, NOW, NOW),
            )
            library_before = (
                conn.execute("SELECT COUNT(*) FROM media_items").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM media_subtitles").fetchone()[0],
                conn.execute("SELECT title FROM media_items WHERE id=?", (media_id,)).fetchone()[0],
            )
            non_seed_before = self._non_seed_fingerprint(conn)

        with db.get_connection() as conn:
            first = apply_jav_local_catalog_identity_seed(conn, recorded_at=NOW)
        with db.get_connection() as conn:
            items = conn.execute(
                "SELECT domain, media_type, canonical_title FROM catalog_items ORDER BY id"
            ).fetchall()
            identifiers = conn.execute(
                "SELECT namespace, value, is_primary FROM catalog_identifiers ORDER BY id"
            ).fetchall()
            self.assertEqual(len(items), 2)
            self.assertEqual([tuple(row) for row in items], [
                ("jav", "release", "First source title"),
                ("jav", "release", "ABP-124"),
            ])
            self.assertEqual([tuple(row) for row in identifiers], [
                ("jav_code", "ABP-123", 1),
                ("jav_code", "ABP-124", 1),
            ])
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_metadata_observations").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_assets").fetchone()[0], 0)
            library_after = (
                conn.execute("SELECT COUNT(*) FROM media_items").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM media_subtitles").fetchone()[0],
                conn.execute("SELECT title FROM media_items WHERE id=?", (media_id,)).fetchone()[0],
            )
            self.assertEqual(self._non_seed_fingerprint(conn), non_seed_before)
        self.assertTrue(first["ok"])
        self.assertEqual(first["created"], 2)
        self.assertEqual(first["writes"], 4)
        self.assertEqual(first["skipped_invalid_codes"], 2)
        self.assertTrue(first["identity_seeded"])
        self.assertEqual(library_after, library_before)

        with db.get_connection() as conn:
            second = apply_jav_local_catalog_identity_seed(conn, recorded_at=NOW)
        self.assertTrue(second["ok"])
        self.assertEqual(second["created"], 0)
        self.assertEqual(second["existing"], 2)
        self.assertEqual(second["writes"], 0)

    def test_existing_and_wrong_domain_conflict_are_never_changed(self):
        self._add_source("ABP-123", "Replacement must not win")
        self._add_source("ABP-124", "Conflict source")
        self._add_source("ABP-125", "New source")
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                "VALUES ('jav', 'release', 'Existing title', ?, ?)",
                (NOW, NOW),
            )
            existing_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO catalog_identifiers "
                "(catalog_item_id, namespace, value, is_primary, created_at) "
                "VALUES (?, 'jav_code', 'ABP-123', 1, ?)",
                (existing_id, NOW),
            )
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                "VALUES ('general', 'release', 'Other domain item', ?, ?)",
                (NOW, NOW),
            )
            other_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO catalog_identifiers "
                "(catalog_item_id, namespace, value, is_primary, created_at) "
                "VALUES (?, 'jav_code', 'ABP-124', 1, ?)",
                (other_id, NOW),
            )
            existing_item_before = tuple(
                conn.execute("SELECT * FROM catalog_items WHERE id=?", (existing_id,)).fetchone()
            )
            existing_identifier_before = tuple(
                conn.execute("SELECT * FROM catalog_identifiers WHERE catalog_item_id=?", (existing_id,)).fetchone()
            )
            conflict_item_before = tuple(
                conn.execute("SELECT * FROM catalog_items WHERE id=?", (other_id,)).fetchone()
            )
            conflict_identifier_before = tuple(
                conn.execute("SELECT * FROM catalog_identifiers WHERE catalog_item_id=?", (other_id,)).fetchone()
            )

        with db.get_connection() as conn:
            result = apply_jav_local_catalog_identity_seed(conn, recorded_at=NOW)
            self.assertEqual(
                conn.execute("SELECT canonical_title FROM catalog_items WHERE id=?", (existing_id,)).fetchone()[0],
                "Existing title",
            )
            self.assertEqual(
                tuple(conn.execute("SELECT * FROM catalog_items WHERE id=?", (existing_id,)).fetchone()),
                existing_item_before,
            )
            self.assertEqual(
                tuple(conn.execute("SELECT * FROM catalog_identifiers WHERE catalog_item_id=?", (existing_id,)).fetchone()),
                existing_identifier_before,
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM catalog_identifiers WHERE value='ABP-124'").fetchone()[0],
                1,
            )
            self.assertEqual(
                tuple(conn.execute("SELECT * FROM catalog_items WHERE id=?", (other_id,)).fetchone()),
                conflict_item_before,
            )
            self.assertEqual(
                tuple(conn.execute("SELECT * FROM catalog_identifiers WHERE catalog_item_id=?", (other_id,)).fetchone()),
                conflict_identifier_before,
            )
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM catalog_items WHERE canonical_title='New source'").fetchone()[0],
                1,
            )
        self.assertEqual(result["existing"], 1)
        self.assertEqual(result["conflicts"], 1)
        self.assertEqual(result["conflict_reasons"]["wrong_domain_or_type"], 1)
        self.assertEqual(result["created"], 1)

    def test_duplicate_source_rows_are_deduplicated(self):
        self._add_source("ABP-123", "Duplicate title")
        with db.get_connection() as conn:
            source_row = dict(conn.execute(
                "SELECT code_id, title FROM jav_local_catalog WHERE code_id='ABP-123'"
            ).fetchone())
        with patch.object(seed_service, "_source_rows", return_value=[source_row, source_row]):
            dry_run = run_jav_local_catalog_identity_seed_dry_run(db.DB_PATH)
            with db.get_connection() as conn:
                applied = apply_jav_local_catalog_identity_seed(conn, recorded_at=NOW)
        self.assertEqual(dry_run["strict_valid_rows"], 2)
        self.assertEqual(dry_run["distinct_canonical_codes"], 1)
        self.assertEqual(dry_run["duplicates"], 1)
        self.assertEqual(dry_run["would_create"], 1)
        self.assertEqual(applied["duplicates"], 1)
        self.assertEqual(applied["created"], 1)
        self.assertEqual(applied["planned_create"], 1)

    def test_identifier_insert_failure_rolls_back_its_catalog_item(self):
        self._add_source("ABP-123", "Atomic failure title")

        class FailingConnection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if sql.lstrip().startswith("INSERT INTO catalog_identifiers"):
                    raise sqlite3.OperationalError("injected identifier insert failure")
                return super().execute(sql, parameters)

        conn = sqlite3.connect(db.DB_PATH, factory=FailingConnection)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            result = apply_jav_local_catalog_identity_seed(conn, recorded_at=NOW)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_items").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_identifiers").fetchone()[0], 0)
        finally:
            conn.close()
        self.assertFalse(result["ok"])
        self.assertEqual(result["failed"], 1)
        self.assertEqual(result["created"], 0)


if __name__ == "__main__":
    unittest.main()
