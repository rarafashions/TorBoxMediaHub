"""P-LF-05: account-scoped TorBox cache, rotation, and fail-closed Smart migration."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch

import database_manager as db
import download_sources_service as svc
import smart_news_db as smart_db
import torbox_api


HASH_A = "a" * 40
HASH_B = "b" * 40
GUID = "fixture-guid-001"


class _ScopeBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tbh-cache-scope-")
        self.old = {
            name: getattr(db, name)
            for name in ("DATA_DIR", "DB_DIR", "DB_PATH", "BACKUP_DIR", "CACHE_DIR", "PLAYLIST_DIR")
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

    def tearDown(self):
        for name, value in self.old.items():
            setattr(db, name, value)
        self.tmp.cleanup()

    def _torrent(self, **overrides):
        record = {
            "provider_key": "javword_local",
            "source_kind": "torrent",
            "hash": HASH_A,
            "display_title": "Fixture local release",
        }
        record.update(overrides)
        return record

    def _seed_legacy_v5(self):
        """Create a pre-Phase-4 Smart DB (version 5) with live-looking cache rows."""
        path = smart_db.get_smart_db_path()
        conn = sqlite3.connect(path)
        try:
            conn.executescript(
                """
                CREATE TABLE schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at TEXT NOT NULL
                );
                CREATE TABLE download_sources (
                    source_id TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    provider_key TEXT NOT NULL,
                    source_kind TEXT NOT NULL CHECK(source_kind IN ('torrent', 'nzb')),
                    identity_kind TEXT NOT NULL DEFAULT '',
                    release_identity TEXT NOT NULL DEFAULT '',
                    display_title TEXT NOT NULL DEFAULT '',
                    size_bytes INTEGER,
                    provider_indexer TEXT NOT NULL DEFAULT '',
                    historical_only INTEGER NOT NULL DEFAULT 0,
                    first_observed_at TEXT NOT NULL,
                    last_observed_at TEXT NOT NULL,
                    availability_state TEXT NOT NULL DEFAULT 'unknown'
                        CHECK(availability_state IN ('unknown', 'cached', 'uncached', 'present')),
                    availability_checked_at TEXT NOT NULL DEFAULT '',
                    availability_message TEXT NOT NULL DEFAULT '',
                    last_check_outcome TEXT NOT NULL DEFAULT '',
                    last_check_at TEXT NOT NULL DEFAULT '',
                    last_check_message TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE download_source_links (
                    source_id TEXT NOT NULL,
                    category TEXT NOT NULL,
                    association_scope TEXT NOT NULL,
                    association_key TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (source_id, category, association_scope, association_key)
                );
                """
            )
            conn.executemany(
                "INSERT INTO schema_migrations VALUES (?, ?, '2026-12-29T00:00:00')",
                [
                    (1, "smart_app_initial"),
                    (2, "smart_app_pruning_indexes"),
                    (3, "smart_topic_watches_new_titles"),
                    (4, "download_sources"),
                    (5, "smart_news_feeder_results"),
                ],
            )
            rows = [
                ("ds_cached", "jav", "javword_local", "torrent", "infohash", HASH_A, "cached", "ok", ""),
                ("ds_uncached", "jav", "javword_local", "torrent", "infohash", HASH_B, "uncached", "ok", ""),
                ("ds_present", "jav", "drunkenslug", "nzb", "drunkenslug_guid", GUID, "present", "unsupported", ""),
            ]
            for source_id, kind, provider, source_kind, identity_kind, identity, state, outcome, message in rows:
                conn.execute(
                    """INSERT INTO download_sources
                       (source_id, category, provider_key, source_kind, identity_kind,
                        release_identity, display_title, historical_only, first_observed_at,
                        last_observed_at, availability_state, availability_checked_at,
                        availability_message, last_check_outcome, last_check_at,
                        last_check_message, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, 'Legacy fixture', 0, '2026-12-31T00:00:00',
                               '2026-12-31T00:00:00', ?, '2026-12-31T00:00:00', ?, ?, '2026-12-31T00:00:00', ?, '2026-12-31T00:00:00', '2026-12-31T00:00:00')""",
                    (source_id, kind, provider, source_kind, identity_kind, identity, state, message, outcome, message),
                )
            conn.executemany(
                "INSERT INTO download_source_links VALUES (?, 'jav', 'jav_local_code', 'SDMM-120', '2026-12-31T00:00:00')",
                [("ds_cached",), ("ds_present",)],
            )
            conn.execute("PRAGMA user_version = 5")
            conn.commit()
        finally:
            conn.close()


class MigrationScopeTests(_ScopeBase):
    def test_legacy_cache_is_invalidated_and_verified_backup_kept(self):
        self._seed_legacy_v5()
        backup_dir = db.BACKUP_DIR
        before_files = set(os.listdir(backup_dir))
        smart_db.init_smart_db()
        new_backups = set(os.listdir(backup_dir)) - before_files
        self.assertEqual(len(new_backups), 1)
        backup_path = os.path.join(backup_dir, next(iter(new_backups)))
        self.assertTrue(os.path.basename(backup_path).startswith("smart_app_backup_pre_phase4_catalog_"))
        verify = sqlite3.connect(backup_path)
        try:
            self.assertEqual(verify.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertEqual(verify.execute("SELECT COUNT(*) FROM download_sources").fetchone()[0], 3)
            self.assertEqual(verify.execute("SELECT COUNT(*) FROM download_source_links").fetchone()[0], 2)
            cached_before = verify.execute(
                "SELECT availability_state FROM download_sources WHERE source_id='ds_cached'"
            ).fetchone()[0]
            self.assertEqual(cached_before, "cached")
        finally:
            verify.close()
        with smart_db.get_connection() as conn:
            versions = {int(row[0]) for row in conn.execute("SELECT version FROM schema_migrations")}
            columns = {row[1] for row in conn.execute("PRAGMA table_info(download_sources)")}
            states = dict(conn.execute("SELECT source_id, availability_state FROM download_sources"))
            scopes = {
                row[0]
                for row in conn.execute(
                    "SELECT availability_scope_id FROM download_sources"
                ).fetchall()
            }
            active = smart_db.read_torbox_cache_scope(conn)
            link_count = conn.execute("SELECT COUNT(*) FROM download_source_links").fetchone()[0]
        self.assertIn(6, versions)
        self.assertIn("availability_scope_id", columns)
        self.assertEqual(states["ds_cached"], "unknown")
        self.assertEqual(states["ds_uncached"], "unknown")
        self.assertEqual(states["ds_present"], "present")
        self.assertEqual(scopes, {active})
        self.assertTrue(active.startswith("torbox_"))
        self.assertNotIn("2026", active)
        self.assertEqual(link_count, 2)

    def test_backup_failure_aborts_before_any_phase4_ddl(self):
        self._seed_legacy_v5()
        with patch.object(
            smart_db,
            "_write_verified_phase4_backup",
            side_effect=smart_db.SmartDbMigrationError("simulated backup failure"),
        ):
            with self.assertRaises(smart_db.SmartDbMigrationError):
                smart_db.init_smart_db()
        conn = sqlite3.connect(smart_db.get_smart_db_path())
        try:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(download_sources)")}
            versions = {int(row[0]) for row in conn.execute("SELECT version FROM schema_migrations")}
            state = conn.execute(
                "SELECT availability_state FROM download_sources WHERE source_id='ds_cached'"
            ).fetchone()[0]
            scope_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='operational_account_scopes'"
            ).fetchone()
        finally:
            conn.close()
        self.assertNotIn("availability_scope_id", columns)
        self.assertNotIn(6, versions)
        self.assertEqual(state, "cached")
        self.assertIsNone(scope_table)


class RotationTests(_ScopeBase):
    def setUp(self):
        super().setUp()
        smart_db.init_smart_db()
        db.save_settings({"torbox_api_key": "tb-key-A"})
        svc.upsert_download_sources(
            "jav",
            [self._torrent()],
        )
        row = svc.lookup_download_sources("jav")[0]
        self.source_id = row["source_id"]

    def _scope(self):
        with smart_db.get_connection() as conn:
            return smart_db.read_torbox_cache_scope(conn)

    def _refresh(self, key, cached_hashes, *, diagnostics=None):
        def fake_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update(diagnostics_payload)
            return set(cached_hashes)

        diagnostics_payload = diagnostics or {"ok": True, "http_status": 200}
        with patch.object(db, "get_settings", return_value={"torbox_api_key": key}), patch.object(
            torbox_api, "_check_torbox_cached_hashes", side_effect=fake_check
        ):
            return svc.refresh_download_sources("jav", [self.source_id])

    def test_key_rotation_invalidates_old_verdict_and_separates_generations(self):
        first = self._refresh("tb-key-A", {HASH_A})
        self.assertEqual(first["results"][0]["availability_state"], "cached")
        scope_a = self._scope()
        row = svc.lookup_download_sources("jav")[0]
        self.assertEqual(row["availability_state"], "cached")
        self.assertTrue(row["availability_checked_at"])
        self.assertEqual(
            svc.lookup_catalog_cache_states([{
                "source_kind": "torrent",
                "identity_kind": "infohash",
                "identity_scope": "global",
                "release_identity": HASH_A,
            }])[("torrent", "infohash", "global", HASH_A)]["state"],
            "cached",
        )

        db.save_settings({"torbox_api_key": "tb-key-B"})
        scope_b = self._scope()
        self.assertNotEqual(scope_b, scope_a)
        self.assertTrue(scope_b.startswith("torbox_"))
        self.assertNotIn("tb-key", scope_b)
        with smart_db.get_connection() as conn:
            stored = dict(conn.execute("SELECT * FROM download_sources WHERE source_id=?", (self.source_id,)).fetchone())
            self.assertEqual(stored["availability_state"], "unknown")
            self.assertEqual(stored["availability_checked_at"], "")
            self.assertEqual(stored["availability_scope_id"], scope_b)
            scope_row = dict(conn.execute(
                "SELECT * FROM operational_account_scopes WHERE scope_name='torbox'"
            ).fetchone())
            self.assertNotIn("tb-key", str(scope_row))
        after_rotation = svc.lookup_download_sources("jav")[0]
        self.assertEqual(after_rotation["availability_state"], "unknown")
        self.assertEqual(after_rotation["availability_checked_at"], "")
        self.assertTrue(after_rotation["stale"])
        overlay = svc.lookup_catalog_cache_states([{
            "source_kind": "torrent",
            "identity_kind": "infohash",
            "identity_scope": "global",
            "release_identity": HASH_A,
        }])
        self.assertEqual(overlay[("torrent", "infohash", "global", HASH_A)]["state"], "unknown")

        second = self._refresh("tb-key-B", set())
        self.assertEqual(second["results"][0]["availability_state"], "uncached")
        self.assertEqual(svc.lookup_download_sources("jav")[0]["availability_state"], "uncached")

        db.save_settings({"torbox_api_key": "tb-key-B"})
        self.assertEqual(self._scope(), scope_b)

    def test_failed_check_after_rotation_never_resurrects_old_cached_verdict(self):
        self._refresh("tb-key-A", {HASH_A})
        self.assertEqual(svc.lookup_download_sources("jav")[0]["availability_state"], "cached")
        db.save_settings({"torbox_api_key": "tb-key-B"})
        failed = self._refresh("tb-key-B", set(), diagnostics={"ok": False, "http_status": 503})
        item = failed["results"][0]
        self.assertEqual(item["availability_state"], "unknown")
        self.assertEqual(item["availability_checked_at"], "")
        self.assertEqual(item["last_check_outcome"], "error")
        self.assertIn("503", item["last_check_message"])
        self.assertEqual(svc.lookup_download_sources("jav")[0]["availability_state"], "unknown")

    def test_legacy_or_foreign_scope_is_never_public_as_cached(self):
        self._refresh("tb-key-A", {HASH_A})
        with smart_db.get_connection() as conn:
            conn.execute(
                "UPDATE download_sources SET availability_scope_id='torbox_previous' WHERE source_id=?",
                (self.source_id,),
            )
            conn.commit()
        row = svc.lookup_download_sources("jav")[0]
        self.assertEqual(row["availability_state"], "unknown")
        self.assertEqual(row["availability_checked_at"], "")
        self.assertTrue(row["stale"])

    def test_nzb_presence_is_not_a_cache_verdict(self):
        svc.upsert_download_sources(
            "jav",
            [{
                "provider_key": "drunkenslug",
                "source_kind": "nzb",
                "nzb_indexer": "drunkenslug",
                "nzb_item_id": GUID,
                "display_title": "Fixture NZB",
            }],
        )
        row = next(
            item for item in svc.lookup_download_sources("jav")
            if item["identity_kind"] == "drunkenslug_guid"
        )
        result = svc.refresh_download_sources("jav", [row["source_id"]])["results"][0]
        self.assertEqual(result["availability_state"], "present")
        self.assertEqual(result["last_check_outcome"], "unsupported")
        overlay = svc.lookup_catalog_cache_states([{
            "source_kind": "nzb",
            "identity_kind": "nzb_guid",
            "identity_scope": "drunkenslug",
            "release_identity": GUID,
        }])
        self.assertEqual(
            overlay[("nzb", "nzb_guid", "drunkenslug", GUID)]["state"], "unknown"
        )


if __name__ == "__main__":
    unittest.main()
