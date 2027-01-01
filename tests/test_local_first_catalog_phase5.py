"""Phase 5 schema and read-only JAV Local reconciliation tests."""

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
from local_first_catalog_phase5 import (
    populate_jav_local_catalog_observations,
    run_jav_local_catalog_dry_run,
)


MIGRATION_ID = "tbh_v2_3_local_first_catalog_phase5_metadata_assets"
PHASE5_TABLES = {"catalog_metadata_observations", "catalog_assets"}
PHASE5_INDEXES = {"idx_catalog_metadata_resolver", "idx_catalog_assets_item_state"}


class LocalFirstCatalogPhase5Tests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tbh-local-catalog-phase5-")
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
    def _fingerprint(conn):
        tables = [
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name IN ('catalog_metadata_observations','catalog_assets','catalog_items',"
                "'catalog_identifiers','jav_local_catalog') ORDER BY name"
            )
        ]
        payload = {
            name: [tuple(row) for row in conn.execute(f'SELECT * FROM "{name}" ORDER BY rowid')]
            for name in tables
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()

    def test_schema_is_additive_idempotent_and_has_no_backfill(self):
        with db.get_connection() as conn:
            names = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'catalog_%'"
                )
            }
            self.assertTrue(PHASE5_TABLES.issubset(names))
            indexes = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND name LIKE 'idx_catalog_%'"
                )
            }
            self.assertTrue(PHASE5_INDEXES.issubset(indexes))
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?", (MIGRATION_ID,)).fetchone()[0],
                1,
            )
            before = self._fingerprint(conn)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM catalog_metadata_observations").fetchone()[0], 0
            )
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_assets").fetchone()[0], 0)

        self.assertTrue(db._local_first_catalog_phase5_migration_already_applied())
        db.migrate_local_first_catalog_phase5_schema()
        with db.get_connection() as conn:
            self.assertEqual(self._fingerprint(conn), before)

    def test_phase5_backup_failure_aborts_before_ddl(self):
        with db.get_connection() as conn:
            conn.execute("DROP TABLE catalog_assets")
            conn.execute("DROP TABLE catalog_metadata_observations")
            conn.execute("DELETE FROM schema_migrations WHERE migration_id = ?", (MIGRATION_ID,))
            conn.commit()
        with patch.object(db, "create_db_backup", return_value={"backup_file": ""}):
            with self.assertRaisesRegex(RuntimeError, "pre-migration database backup failed"):
                db.init_db()
        with db.get_connection() as conn:
            remaining = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                    "('catalog_metadata_observations','catalog_assets')"
                )
            }
            self.assertEqual(remaining, set())

    def test_constraints_enforce_observation_and_candidate_contract(self):
        with db.get_connection() as conn:
            now = "2027-01-01T00:00:00"
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                "VALUES ('jav', 'release', '', ?, ?)",
                (now, now),
            )
            item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            value = "Example title"
            digest = hashlib.sha256(value.encode()).hexdigest()
            conn.execute(
                "INSERT INTO catalog_metadata_observations "
                "(catalog_item_id, field_key, provider_key, normalized_value, value_hash, "
                "first_observed_at, last_observed_at, recorded_at) "
                "VALUES (?, 'title', 'javword_local', ?, ?, ?, ?, ?)",
                (item_id, value, digest, now, now, now),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_metadata_observations "
                    "(catalog_item_id, field_key, provider_key, normalized_value, value_hash, "
                    "first_observed_at, last_observed_at, recorded_at) "
                    "VALUES (?, 'plot', 'javword_local', 'x', ?, ?, ?, ?)",
                    (item_id, digest, now, now, now),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_metadata_observations "
                    "(catalog_item_id, field_key, provider_key, normalized_value, value_hash, "
                    "first_observed_at, last_observed_at, recorded_at) "
                    "VALUES (?, 'title', 'tmdb', 'x', ?, ?, ?, ?)",
                    (item_id, digest, now, now, now),
                )
            conn.execute(
                "INSERT INTO catalog_assets "
                "(catalog_item_id, asset_kind, provider_key, reference_kind, reference_value, state, created_at, updated_at) "
                "VALUES (?, 'cover', 'javword_local', 'local_catalog_code', 'ABP-123', 'candidate', ?, ?)",
                (item_id, now, now),
            )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_assets "
                    "(catalog_item_id, asset_kind, provider_key, reference_kind, reference_value, state, created_at, updated_at) "
                    "VALUES (?, 'cover', 'javword_local', 'local_catalog_code', 'ABP-123', 'candidate', ?, ?)",
                    (item_id, now, now),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_assets "
                    "(catalog_item_id, asset_kind, provider_key, reference_kind, reference_value, state, "
                    "relative_path, created_at, updated_at) "
                    "VALUES (?, 'cover', 'javword_local', 'local_catalog_code', 'ABP-126', 'candidate', 'C:cover.jpg', ?, ?)",
                    (item_id, now, now),
                )
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute(
                    "INSERT INTO catalog_assets "
                    "(catalog_item_id, asset_kind, provider_key, reference_kind, reference_value, state, "
                    "relative_path, created_at, updated_at) "
                    "VALUES (?, 'cover', 'javword_local', 'local_catalog_code', 'ABP-125', 'candidate', '../posters/x.jpg', ?, ?)",
                    (item_id, now, now),
                )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(catalog_assets)")}
            self.assertFalse(any("url" in column for column in columns))

    def test_failed_phase5_ddl_rolls_back_both_tables_and_migration_row(self):
        path = os.path.join(self.temp.name, "phase5-rollback.db")

        class FailingConnection(sqlite3.Connection):
            def execute(self, sql, parameters=()):
                if "CREATE TABLE IF NOT EXISTS catalog_assets" in sql:
                    raise sqlite3.OperationalError("simulated phase5 DDL failure")
                return super().execute(sql, parameters)

        conn = sqlite3.connect(path, factory=FailingConnection)
        conn.execute("CREATE TABLE schema_migrations (migration_id TEXT PRIMARY KEY, applied_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE catalog_items (id INTEGER PRIMARY KEY)")
        with self.assertRaisesRegex(sqlite3.OperationalError, "simulated phase5 DDL failure"):
            db.migrate_local_first_catalog_phase5_schema(conn)
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name IN "
                "('catalog_metadata_observations','catalog_assets')"
            )
        }
        self.assertEqual(tables, set())
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?", (MIGRATION_ID,)).fetchone()[0],
            0,
        )
        conn.close()

    def test_jav_local_dry_run_exact_matches_and_writes_nothing(self):
        now = "2027-01-01T12:00:00"
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                "VALUES ('jav', 'release', '', ?, ?)",
                (now, now),
            )
            item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at) "
                "VALUES (?, 'jav_code', 'ABP-123', 1, ?)",
                (item_id, now),
            )
            conn.execute(
                "INSERT INTO jav_local_catalog "
                "(code_id, title, release_date, year, runtime, studio, director, actresses_json, genres_json, "
                "poster_url, samples_json, magnets_json, rating, has_sub, source_url, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "ABP-123", "Source title", "2020-01-02", 2020, 120, "Studio", "Director",
                    '["Performer"]', '["Drama"]', "https://example.invalid/cover.jpg", "[]",
                    '["magnet:?xt=urn:btih:secret"]', 4.2, 1, "https://example.invalid/source", now,
                ),
            )
            conn.execute(
                "INSERT INTO jav_local_catalog "
                "(code_id, title, release_date, year, runtime, studio, director, actresses_json, genres_json, "
                "poster_url, samples_json, magnets_json, rating, has_sub, source_url, fetched_at) "
                "VALUES (?, ?, '', 0, 0, '', '', '[]', '[]', '', '[]', '[]', 0, 0, '', ?)",
                ("SSIS-928", "Unmatched title", now),
            )
            for code_id in ("ABP_124", "not a code", "abp-123"):
                conn.execute(
                    "INSERT INTO jav_local_catalog (code_id, title, fetched_at) VALUES (?, ?, ?)",
                    (code_id, "Diagnostic fixture", now),
                )
            before = self._fingerprint(conn)

        result = run_jav_local_catalog_dry_run(db.DB_PATH)
        self.assertTrue(result["ok"])
        self.assertEqual(result["catalog_items_total"], 1)
        self.assertEqual(result["catalog_identifiers_total"], 1)
        self.assertEqual(result["jav_catalog_item_count"], 1)
        self.assertEqual(result["jav_code_identifier_count"], 1)
        self.assertTrue(result["identity_seeded"])
        self.assertEqual(result["source_rows"], 5)
        self.assertEqual(result["matched_items"], 1)
        self.assertEqual(result["unmatched_codes"], ["SSIS-928"])
        self.assertEqual(result["invalid_codes"], 3)
        self.assertEqual(
            result["invalid_code_reasons"],
            {
                "no_strict_production_code": 1,
                "noncanonical_storage": 1,
                "duplicate_normalized_code": 1,
            },
        )
        self.assertEqual(result["rejected_code_shapes"], {"contains_whitespace": 1})
        self.assertEqual(result["cover_candidate_count"], 1)
        self.assertEqual(result["field_counts"]["title"]["valid"], 1)
        self.assertNotIn("poster_url", str(result))
        self.assertNotIn("magnet:?", str(result))
        self.assertNotIn("Source title", str(result))
        with db.get_connection() as conn:
            self.assertEqual(self._fingerprint(conn), before)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_metadata_observations").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_assets").fetchone()[0], 0)

    def test_writer_appends_exact_match_claims_and_only_candidate_reference(self):
        now = "2027-01-01T12:00:00"
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                "VALUES ('jav', 'release', 'Canonical identity', ?, ?)",
                (now, now),
            )
            item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at) "
                "VALUES (?, 'jav_code', 'ABP-123', 1, ?)",
                (item_id, now),
            )
            conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, created_at, updated_at) "
                "VALUES ('fixture-media', 'Fixture.mkv', 'Manual library title', ?, ?)",
                (now, now),
            )
            conn.execute(
                "INSERT INTO jav_local_catalog "
                "(code_id, title, release_date, year, runtime, studio, director, actresses_json, genres_json, "
                "poster_url, samples_json, magnets_json, rating, has_sub, source_url, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    "ABP-123", "Source title", "2020-01-02", 2020, 120, "Studio", "Director",
                    '["Performer","Performer"]', '["Drama"]', "https://example.invalid/poster.jpg",
                    '["sample-url"]', '["magnet:?xt=urn:btih:secret"]', 4.2, 1,
                    "https://example.invalid/source", now,
                ),
            )
            conn.execute(
                "INSERT INTO jav_local_catalog (code_id, title, fetched_at) VALUES (?, ?, ?)",
                ("SSIS-928", "Unmatched", now),
            )

            first = populate_jav_local_catalog_observations(conn, recorded_at=now)
            self.assertEqual(first["matched_items"], 1)
            self.assertEqual(first["unmatched_codes"], ["SSIS-928"])
            self.assertEqual(first["observations_inserted"], 9)
            self.assertEqual(first["cover_candidates_inserted"], 1)
            self.assertEqual(conn.execute("SELECT canonical_title FROM catalog_items WHERE id = ?", (item_id,)).fetchone()[0], "Canonical identity")
            self.assertEqual(conn.execute("SELECT title FROM media_items WHERE unique_key = 'fixture-media'").fetchone()[0], "Manual library title")
            self.assertEqual(conn.execute("SELECT has_sub FROM jav_local_catalog WHERE code_id = 'ABP-123'").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_metadata_observations").fetchone()[0], 9)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_assets").fetchone()[0], 1)
            asset_columns = {row[1] for row in conn.execute("PRAGMA table_info(catalog_assets)")}
            self.assertFalse(any("url" in column for column in asset_columns))
            self.assertEqual(
                tuple(conn.execute("SELECT reference_value, state FROM catalog_assets").fetchone()),
                ("ABP-123", "candidate"),
            )
            conn.commit()

    def test_writer_rerun_is_idempotent_and_never_downgrades_found_asset(self):
        now = "2027-01-01T12:00:00"
        later = "2027-01-01T13:00:00"
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                "VALUES ('jav', 'release', '', ?, ?)",
                (now, now),
            )
            item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at) "
                "VALUES (?, 'jav_code', 'ABP-123', 1, ?)",
                (item_id, now),
            )
            conn.execute(
                "INSERT INTO jav_local_catalog (code_id, title, poster_url, fetched_at) VALUES (?, ?, ?, ?)",
                ("ABP-123", "Source title", "https://example.invalid/poster.jpg", now),
            )

            first = populate_jav_local_catalog_observations(conn, recorded_at=now)
            self.assertEqual(first["observations_inserted"], 1)
            second = populate_jav_local_catalog_observations(conn, recorded_at=later)
            self.assertEqual(second["observations_unchanged"], 1)
            self.assertEqual(second["cover_candidates_existing"], 1)
            observation = conn.execute(
                "SELECT first_observed_at, last_observed_at, recorded_at FROM catalog_metadata_observations"
            ).fetchone()
            self.assertEqual(tuple(observation), (now, now, now))

            conn.execute("UPDATE jav_local_catalog SET fetched_at = ? WHERE code_id = 'ABP-123'", (later,))
            refreshed = populate_jav_local_catalog_observations(conn, recorded_at="2027-01-01T14:00:00")
            self.assertEqual(refreshed["observations_refreshed"], 1)
            conn.execute(
                "UPDATE catalog_assets SET state='found', relative_path='covers/abc.webp', "
                "content_sha256=?, mime_type='image/webp', byte_size=2048, verified_at=?",
                ("a" * 64, later),
            )
            conn.commit()

            conn.execute("UPDATE jav_local_catalog SET fetched_at = ? WHERE code_id = 'ABP-123'", ("2027-01-01T11:00:00",))
            older = populate_jav_local_catalog_observations(conn, recorded_at="2027-01-01T15:00:00")
            self.assertEqual(older["observations_unchanged"], 1)
            asset = conn.execute("SELECT state, relative_path FROM catalog_assets").fetchone()
            self.assertEqual(tuple(asset), ("found", "covers/abc.webp"))
            observation = conn.execute(
                "SELECT first_observed_at, last_observed_at, recorded_at FROM catalog_metadata_observations"
            ).fetchone()
            self.assertEqual(tuple(observation), (now, later, now))

            conn.execute("UPDATE jav_local_catalog SET title = 'Changed title', fetched_at = ? WHERE code_id = 'ABP-123'", ("2027-01-01T16:00:00",))
            changed = populate_jav_local_catalog_observations(conn, recorded_at="2027-01-01T16:00:00")
            self.assertEqual(changed["observations_inserted"], 1)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM catalog_metadata_observations WHERE field_key='title'").fetchone()[0],
                2,
            )
            self.assertEqual(conn.execute("SELECT state FROM catalog_assets").fetchone()[0], "found")

    def test_writer_skips_bad_fields_and_invalid_source_time_without_partial_claims(self):
        now = "2027-01-01T12:00:00"
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                "VALUES ('jav', 'release', '', ?, ?)",
                (now, now),
            )
            item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at) "
                "VALUES (?, 'jav_code', 'ABP-123', 1, ?)",
                (item_id, now),
            )
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) "
                "VALUES ('jav', 'release', '', ?, ?)",
                (now, now),
            )
            invalid_time_item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at) "
                "VALUES (?, 'jav_code', 'ABP-124', 1, ?)",
                (invalid_time_item_id, now),
            )
            conn.execute(
                "INSERT INTO jav_local_catalog (code_id, title, release_date, year, runtime, fetched_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                ("ABP-123", "x" * 501, "2020-02-30", 0, -3, now),
            )
            conn.execute(
                "INSERT INTO jav_local_catalog (code_id, title, poster_url, fetched_at) VALUES (?, ?, ?, ?)",
                ("ABP-124", "Valid but unmatched", "https://example.invalid/cover.jpg", "bad-time"),
            )
            result = populate_jav_local_catalog_observations(conn, recorded_at=now)
            self.assertEqual(result["invalid_fields"], 4)
            self.assertEqual(result["invalid_source_timestamps"], 1)
            self.assertEqual(result["observations_inserted"], 0)
            self.assertEqual(result["cover_candidates_inserted"], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_metadata_observations").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_assets").fetchone()[0], 0)

    def test_writer_rejects_invalid_recorded_timestamp_without_writes(self):
        with db.get_connection() as conn:
            with self.assertRaisesRegex(ValueError, "recorded_at must be a valid ISO timestamp"):
                populate_jav_local_catalog_observations(conn, recorded_at="bad-time")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_metadata_observations").fetchone()[0], 0)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM catalog_assets").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
