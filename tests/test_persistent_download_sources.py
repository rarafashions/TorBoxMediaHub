"""CR-2026-12-29-PERSISTENT-DOWNLOAD-SOURCES: persistent download-source
observations, identity validation, lookup/refresh task and POST availability
contract.

Tests use a disposable TBH_DATA_DIR / smart_app.db and synthetic providers.
"""

import base64
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

import app as app_module
import database_manager as db
import download_sources_service as svc
import routes_discovery
import routes_news
import smart_news_db as smart_db
import task_state
import torbox_api
from task_test_helpers import wait_task_result

HASH_A = "a" * 40
HASH_B = "b" * 40


class _SmartDbBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_dir = db.DB_DIR
        self._old_db_path = db.DB_PATH
        self._old_backup_dir = db.BACKUP_DIR
        db.DB_DIR = self._tmp.name
        db.DB_PATH = os.path.join(self._tmp.name, "media.db")
        db.BACKUP_DIR = os.path.join(self._tmp.name, "backups")
        db.init_db()
        smart_db.init_smart_db()
        self.client = app_module.app.test_client()

    def tearDown(self):
        db.DB_DIR = self._old_db_dir
        db.DB_PATH = self._old_db_path
        db.BACKUP_DIR = self._old_backup_dir
        self._tmp.cleanup()

    def _torrent(self, **overrides):
        record = {
            "provider_key": "prowlarr",
            "source_kind": "torrent",
            "hash": HASH_A,
            "display_title": "Fixture Release 1080p",
            "size_bytes": 1234,
            "provider_indexer": "ExampleTracker",
        }
        record.update(overrides)
        return record

    def _nzb(self, **overrides):
        record = {
            "provider_key": "drunkenslug",
            "source_kind": "nzb",
            "nzb_indexer": "drunkenslug",
            "nzb_item_id": "fixture-guid-001",
            "display_title": "Fixture NZB Release",
            "provider_indexer": "DrunkenSlug",
        }
        record.update(overrides)
        return record


class SchemaMigrationTests(_SmartDbBase):
    def test_migration_creates_download_sources_and_is_idempotent(self):
        with smart_db.get_connection() as conn:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(download_sources)")}
            versions = {int(r[0]) for r in conn.execute("SELECT version FROM schema_migrations")}
            indexes = {row[1] for row in conn.execute("PRAGMA index_list(download_sources)")}
        self.assertIn("source_id", cols)
        self.assertIn("release_identity", cols)
        self.assertIn("availability_state", cols)
        self.assertIn("last_check_outcome", cols)
        self.assertIn(4, versions)
        self.assertTrue(any("download_sources" in name for name in indexes))
        # Re-running init keeps the table and existing rows intact.
        smart_db.upsert_pick({"pick_key": "fixture_pick", "category": "adult", "title": "Keep me"})
        svc.upsert_download_sources("english_adult", [self._torrent()])
        smart_db.init_smart_db()
        smart_db.init_smart_db()
        with smart_db.get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM download_sources").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM smart_curated_picks").fetchone()[0], 1)

    def test_lookup_is_read_only_and_does_not_migrate_an_old_database(self):
        old_dir = self._tmp.name
        with tempfile.TemporaryDirectory() as fresh_dir:
            try:
                db.DB_DIR = fresh_dir
                path = os.path.join(fresh_dir, "smart_app.db")
                import sqlite3

                conn = sqlite3.connect(path)
                conn.execute(
                    "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, "
                    "name TEXT NOT NULL, applied_at TEXT NOT NULL)"
                )
                conn.executemany(
                    "INSERT INTO schema_migrations VALUES (?, ?, '2026-12-01T00:00:00')",
                    [(1, "a"), (2, "b"), (3, "c")],
                )
                conn.commit()
                conn.close()
                with patch.object(
                    smart_db, "init_smart_db", side_effect=AssertionError("lookup migrated schema")
                ):
                    rows = svc.lookup_download_sources("english_adult")
                self.assertEqual(rows, [])
                conn = sqlite3.connect(path)
                try:
                    versions = [
                        row[0]
                        for row in conn.execute(
                            "SELECT version FROM schema_migrations ORDER BY version"
                        ).fetchall()
                    ]
                    tables = {
                        row[0]
                        for row in conn.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        ).fetchall()
                    }
                finally:
                    conn.close()
                self.assertEqual(versions, [1, 2, 3])
                self.assertNotIn("download_sources", tables)
                self.assertNotIn("download_source_links", tables)
            finally:
                db.DB_DIR = old_dir


class IdentityValidationTests(_SmartDbBase):
    def test_torrent_infohash_normalized_and_source_id_is_opaque(self):
        upper = svc.build_source_record("english_adult", self._torrent(hash=HASH_A.upper()))
        self.assertEqual(upper["identity_kind"], "infohash")
        self.assertEqual(upper["release_identity"], HASH_A)
        self.assertFalse(upper["historical_only"])
        self.assertTrue(upper["source_id"].startswith("ds_"))

        base32 = base64.b32encode(bytes.fromhex(HASH_B)).decode().lower()
        from_b32 = svc.build_source_record("english_adult", self._torrent(hash=base32))
        self.assertEqual(from_b32["release_identity"], HASH_B)

        from_magnet = svc.build_source_record(
            "english_adult",
            self._torrent(hash="", magnet=f"magnet:?xt=urn:btih:{HASH_A}&tr=http://tracker.example"),
        )
        self.assertEqual(from_magnet["release_identity"], HASH_A)

        with self.assertRaises(svc.DownloadSourceError):
            svc.build_source_record("english_adult", self._torrent(hash="not-a-hash"))

    def test_drunkenslug_guid_is_durable_and_marks_presence(self):
        record = svc.build_source_record("english_adult", self._nzb())
        self.assertEqual(record["identity_kind"], "drunkenslug_guid")
        self.assertEqual(record["release_identity"], "fixture-guid-001")
        self.assertEqual(record["historical_only"], 0)
        self.assertEqual(record["availability_state"], "present")
        self.assertTrue(record["availability_checked_at"])

        with self.assertRaises(svc.DownloadSourceError):
            svc.build_source_record(
                "english_adult", self._nzb(nzb_item_id="https://indexer.example/nzb?token=secret")
            )

    def test_prowlarr_nzb_is_historical_only_without_identity(self):
        record = svc.build_source_record(
            "english_adult", self._nzb(provider_key="prowlarr", nzb_indexer="prowlarr", nzb_item_id="")
        )
        self.assertEqual(record["provider_key"], "prowlarr")
        self.assertEqual(record["identity_kind"], "")
        self.assertEqual(record["release_identity"], "")
        self.assertEqual(record["historical_only"], 1)
        self.assertEqual(record["availability_state"], "unknown")

    def test_historical_only_ids_are_isolated_per_association(self):
        base = self._nzb(provider_key="prowlarr", nzb_indexer="prowlarr", nzb_item_id="")
        a = svc.build_source_record(
            "english_adult",
            {**base, "association_scope": "ai_curator_pick", "association_key": "pick_a"},
        )
        b = svc.build_source_record(
            "english_adult",
            {**base, "association_scope": "ai_curator_pick", "association_key": "pick_b"},
        )
        again = svc.build_source_record(
            "english_adult",
            {**base, "association_scope": "ai_curator_pick", "association_key": "pick_a"},
        )
        other_cat = svc.build_source_record(
            "jav",
            {**base, "association_scope": "ai_curator_pick", "association_key": "pick_a"},
        )
        self.assertTrue(a["historical_only"])
        self.assertNotEqual(a["source_id"], b["source_id"])
        self.assertEqual(a["source_id"], again["source_id"])
        self.assertNotEqual(a["source_id"], other_cat["source_id"])
        # No-association policy: historical rows without an association keep the
        # metadata-only dedupe key and are never linked to any pick.
        no1 = svc.build_source_record("english_adult", base)
        no2 = svc.build_source_record("english_adult", base)
        self.assertEqual(no1["source_id"], no2["source_id"])
        self.assertNotEqual(no1["source_id"], a["source_id"])

    def test_historical_rows_isolated_across_picks_and_legacy_rows_kept(self):
        base = self._nzb(provider_key="prowlarr", nzb_indexer="prowlarr", nzb_item_id="")
        svc.upsert_download_sources(
            "english_adult",
            [
                {**base, "association_scope": "ai_curator_pick", "association_key": "pick_a"},
                {**base, "association_scope": "ai_curator_pick", "association_key": "pick_b"},
            ],
        )
        rows_a = svc.lookup_download_sources(
            "english_adult", association_scope="ai_curator_pick", association_key="pick_a"
        )
        rows_b = svc.lookup_download_sources(
            "english_adult", association_scope="ai_curator_pick", association_key="pick_b"
        )
        self.assertEqual(len(rows_a), 1)
        self.assertEqual(len(rows_b), 1)
        self.assertNotEqual(rows_a[0]["source_id"], rows_b[0]["source_id"])
        # Repeated observation inside one association keeps the same row only.
        result = svc.upsert_download_sources(
            "english_adult",
            [{
                **base,
                "association_scope": "ai_curator_pick",
                "association_key": "pick_a",
            }],
        )
        self.assertEqual(result["saved"], 1)
        self.assertEqual(result["results"][0]["source_id"], rows_a[0]["source_id"])
        rows_a = svc.lookup_download_sources(
            "english_adult", association_scope="ai_curator_pick", association_key="pick_a"
        )
        self.assertEqual(len(rows_a), 1)
        # pick_b still points at its own isolated row.
        self.assertNotEqual(rows_a[0]["source_id"], rows_b[0]["source_id"])
        self.assertEqual(rows_a[0]["display_title"], rows_b[0]["display_title"])
        # Existing historical rows created before the id fix remain readable.
        with smart_db.get_connection() as conn:
            conn.execute(
                "INSERT INTO download_sources (source_id, category, provider_key, source_kind, "
                "display_title, historical_only, first_observed_at, last_observed_at, created_at, updated_at) "
                "VALUES ('ds_legacy_hist', 'english_adult', 'prowlarr', 'nzb', 'Legacy title', 1, "
                "'2026-12-20T00:00:00', '2026-12-20T00:00:00', '2026-12-20T00:00:00', "
                "'2026-12-20T00:00:00')"
            )
            conn.commit()
        legacy = svc.lookup_download_sources("english_adult", ids=["ds_legacy_hist"])
        self.assertEqual(len(legacy), 1)
        self.assertEqual(legacy[0]["display_title"], "Legacy title")
        self.assertEqual(legacy[0]["historical_only"], True)

    def test_credentials_urls_and_tokens_are_never_persisted_or_returned(self):
        raw = self._torrent(
            magnet=f"magnet:?xt=urn:btih:{HASH_A}&tr=https://private.invalid/secret",
            source_token="token-should-not-leak",
            nzb_url="https://indexer.invalid/nzb?apikey=secret&id=1",
            api_key="api-secret",
            poster_url="https://cdn.invalid/poster.jpg",
        )
        svc.upsert_download_sources("english_adult", [raw])
        with smart_db.get_connection() as conn:
            row = dict(conn.execute("SELECT * FROM download_sources").fetchone())
        blob = str(row)
        for secret in ("token-should-not-leak", "apikey=secret", "api-secret", "private.invalid"):
            self.assertNotIn(secret, blob)
        public = svc.lookup_download_sources("english_adult")
        self.assertEqual(len(public), 1)
        text = str(public)
        for secret in ("token-should-not-leak", "apikey=secret", "api-secret", "private.invalid", "http"):
            self.assertNotIn(secret, text)

    def test_category_is_part_of_identity_and_validation(self):
        a = svc.build_source_record("english_adult", self._torrent())
        b = svc.build_source_record("jav", self._torrent())
        self.assertNotEqual(a["source_id"], b["source_id"])
        with self.assertRaises(svc.DownloadSourceError):
            svc.build_source_record("uncategorized", self._torrent())
        with self.assertRaises(svc.DownloadSourceError):
            svc.build_source_record("english_adult", self._torrent(provider_key="bad provider!"))


class UpsertLookupTests(_SmartDbBase):
    def test_upsert_partial_errors_and_batch_limit(self):
        t1 = datetime(2026, 12, 1, 10, 0, 0)
        result = svc.upsert_download_sources(
            "english_adult",
            [self._torrent(), self._nzb(), {"provider_key": "prowlarr", "source_kind": "torrent"}],
            observed_at=t1,
        )
        self.assertEqual(result["saved"], 2)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(result["errors"][0]["index"], 2)
        with self.assertRaises(svc.DownloadSourceError):
            svc.upsert_download_sources("english_adult", [self._torrent()] * 201)
        with self.assertRaises(svc.DownloadSourceError):
            svc.upsert_download_sources("english_adult", "not-a-list")

    def test_upsert_updates_last_observed_and_preserves_first_observed(self):
        t1 = datetime(2026, 12, 1, 10, 0, 0)
        t2 = datetime(2026, 12, 2, 10, 0, 0)
        svc.upsert_download_sources("english_adult", [self._torrent()], observed_at=t1)
        svc.upsert_download_sources(
            "english_adult",
            [self._torrent(display_title="Renamed release", size_bytes=4321)],
            observed_at=t2,
        )
        rows = svc.lookup_download_sources("english_adult")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["first_observed_at"], t1.isoformat(timespec="seconds"))
        self.assertEqual(row["last_observed_at"], t2.isoformat(timespec="seconds"))
        self.assertEqual(row["display_title"], "Renamed release")
        self.assertEqual(row["size_bytes"], 4321)

    def test_lookup_returns_retained_rows_of_any_age_and_supports_filters(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        old = now - timedelta(days=91)
        recent = now - timedelta(days=10)
        svc.upsert_download_sources("english_adult", [self._torrent(hash=HASH_A)], observed_at=old)
        svc.upsert_download_sources("english_adult", [self._nzb()], observed_at=recent)
        # Product Owner direction: lookup does not exclude records older than 90 days.
        rows = svc.lookup_download_sources("english_adult", now=now)
        self.assertEqual(len(rows), 2)
        identities = {row["identity_kind"] for row in rows}
        self.assertEqual(identities, {"infohash", "drunkenslug_guid"})
        nzb_row = next(row for row in rows if row["identity_kind"] == "drunkenslug_guid")
        by_id = svc.lookup_download_sources(
            "english_adult", ids=[nzb_row["source_id"]], now=now
        )
        self.assertEqual(len(by_id), 1)
        by_identity = svc.lookup_download_sources(
            "english_adult", identity="drunkenslug_guid:fixture-guid-001", now=now
        )
        self.assertEqual(len(by_identity), 1)
        self.assertEqual(
            svc.lookup_download_sources("english_adult", identity=f"infohash:{HASH_B}", now=now), []
        )
        self.assertEqual(svc.lookup_download_sources("jav", now=now), [])
        # An explicit empty selection returns zero rows, not a category-wide list.
        self.assertEqual(
            svc.lookup_download_sources("english_adult", ids=[], now=now), []
        )
        with self.assertRaises(svc.DownloadSourceError):
            svc.lookup_download_sources("english_adult", ids=["bad id!"] * 1)
        with self.assertRaises(svc.DownloadSourceError):
            svc.lookup_download_sources("english_adult", ids=[f"ds_{i}" for i in range(201)])
        with self.assertRaises(svc.DownloadSourceError):
            svc.lookup_download_sources("english_adult", identity="not-an-identity")

    def test_upsert_returns_assigned_source_ids_per_record(self):
        result = svc.upsert_download_sources(
            "english_adult", [self._torrent(), {"provider_key": "prowlarr", "source_kind": "torrent"}]
        )
        self.assertEqual(result["saved"], 1)
        self.assertEqual(result["results"][0]["status"], "saved")
        self.assertTrue(result["results"][0]["source_id"].startswith("ds_"))
        self.assertEqual(result["results"][1]["status"], "error")
        stored = svc.lookup_download_sources("english_adult")[0]["source_id"]
        self.assertEqual(result["results"][0]["source_id"], stored)

    def test_association_links_are_category_and_scope_scoped(self):
        svc.upsert_download_sources(
            "english_adult",
            [self._torrent(association_scope="ai_pick", association_key="pick_1")],
        )
        svc.upsert_download_sources(
            "jav",
            [self._torrent(hash=HASH_B, association_scope="ai_pick", association_key="pick_1")],
        )
        svc.upsert_download_sources(
            "english_adult",
            [self._nzb(association_scope="release_watch", association_key="watch_1")],
        )
        adult_pick = svc.lookup_download_sources(
            "english_adult", association_scope="ai_pick", association_key="pick_1"
        )
        self.assertEqual([row["release_identity"] for row in adult_pick], [HASH_A])
        jav_pick = svc.lookup_download_sources(
            "jav", association_scope="ai_pick", association_key="pick_1"
        )
        self.assertEqual([row["release_identity"] for row in jav_pick], [HASH_B])
        watch = svc.lookup_download_sources(
            "english_adult", association_scope="release_watch", association_key="watch_1"
        )
        self.assertEqual(watch[0]["identity_kind"], "drunkenslug_guid")
        self.assertEqual(
            svc.lookup_download_sources(
                "english_adult", association_scope="ai_pick", association_key="missing"
            ),
            [],
        )
        # Same key under another scope is not merged.
        self.assertEqual(
            svc.lookup_download_sources(
                "english_adult", association_scope="source_panel", association_key="pick_1"
            ),
            [],
        )
        with self.assertRaises(svc.DownloadSourceError):
            svc.lookup_download_sources(
                "english_adult", association_scope="ai_pick", association_key=""
            )

    def test_chunked_upsert_handles_more_than_200_records(self):
        records = [
            self._torrent(hash=f"{i:040x}", display_title=f"Release {i}")
            for i in range(450)
        ]
        result = svc.upsert_download_sources_chunked("english_adult", records)
        self.assertEqual(result["chunks"], 3)
        self.assertEqual(result["saved"], 450)
        self.assertEqual(result["skipped"], 0)
        with smart_db.get_connection() as conn:
            count = conn.execute("SELECT COUNT(*) FROM download_sources").fetchone()[0]
        self.assertEqual(count, 450)
        with self.assertRaises(svc.DownloadSourceError):
            svc.upsert_download_sources("english_adult", records[:201])

    def test_stale_flag_tracks_last_success_not_failed_retry(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        svc.upsert_download_sources(
            "english_adult",
            [self._torrent(hash=HASH_A), self._torrent(hash=HASH_B), self._nzb()],
            observed_at=now,
        )
        rows = svc.lookup_download_sources("english_adult", now=now)
        nzb = next(r for r in rows if r["identity_kind"] == "drunkenslug_guid")
        # Freshly observed presence is fresh; a torrent never checked is stale.
        self.assertFalse(nzb["stale"])
        self.assertTrue(
            next(r for r in rows if r["release_identity"] == HASH_A)["stale"]
        )
        with smart_db.get_connection() as conn:
            conn.execute(
                "UPDATE download_sources SET last_check_outcome='ok', last_check_at=?, "
                "availability_checked_at=? WHERE release_identity=?",
                (
                    (now - timedelta(seconds=300)).isoformat(timespec="seconds"),
                    (now - timedelta(seconds=300)).isoformat(timespec="seconds"),
                    HASH_A,
                ),
            )
            # A recent failed retry must not refresh an old/absent success.
            conn.execute(
                "UPDATE download_sources SET last_check_outcome='error', last_check_at=? "
                "WHERE release_identity=?",
                ((now - timedelta(seconds=10)).isoformat(timespec="seconds"), HASH_B),
            )
            conn.commit()
        rows = {r["release_identity"]: r for r in svc.lookup_download_sources("english_adult", now=now)}
        self.assertTrue(rows[HASH_A]["stale"])
        self.assertTrue(rows[HASH_B]["stale"])
        self.assertEqual(rows[HASH_B]["last_check_outcome"], "error")

    def test_prune_keeps_links_of_undeleted_rows_and_respects_boundary(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        cutoff = now - timedelta(days=90)
        expired = cutoff - timedelta(seconds=1)
        exact = cutoff
        ids = []
        for i, key in enumerate(("pick_a", "pick_b", "pick_c")):
            res = svc.upsert_download_sources(
                "english_adult",
                [self._nzb(
                    provider_key="prowlarr",
                    nzb_indexer="prowlarr",
                    nzb_item_id="",
                    display_title=f"Expired {i}",
                    association_scope="ai_curator_pick",
                    association_key=key,
                )],
                observed_at=expired,
            )
            ids.append(res["results"][0]["source_id"])
        exact_res = svc.upsert_download_sources(
            "english_adult",
            [self._torrent(
                display_title="Exact boundary",
                association_scope="ai_pick",
                association_key="boundary",
            )],
            observed_at=exact,
        )
        exact_id = exact_res["results"][0]["source_id"]

        def link_count(source_id):
            with smart_db.get_connection() as conn:
                return conn.execute(
                    "SELECT COUNT(*) FROM download_source_links WHERE source_id=?",
                    (source_id,),
                ).fetchone()[0]

        # batch=2 deletes links+rows only for the 2 selected expired IDs; the
        # remaining expired row keeps its link, and the exact 90-day boundary
        # row is not considered expired.
        self.assertEqual(svc.prune_download_sources(now=now, batch=2), 2)
        rows = svc.lookup_download_sources("english_adult", now=now)
        self.assertEqual(len(rows), 2)
        remaining = {row["source_id"] for row in rows}
        self.assertIn(exact_id, remaining)
        survivor = next(iter(remaining - {exact_id}))
        self.assertEqual(link_count(survivor), 1)
        self.assertEqual(link_count(exact_id), 1)
        for old_id in ids:
            if old_id != survivor:
                self.assertEqual(link_count(old_id), 0)
        # Next call removes the remaining expired row only (idempotent after).
        self.assertEqual(svc.prune_download_sources(now=now, batch=500), 1)
        self.assertEqual(svc.prune_download_sources(now=now, batch=500), 0)
        rows = svc.lookup_download_sources("english_adult", now=now)
        self.assertEqual([row["source_id"] for row in rows], [exact_id])
        self.assertEqual(link_count(exact_id), 1)

    def test_prune_rolls_back_links_and_rows_when_delete_fails(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        old = now - timedelta(days=120)
        res = svc.upsert_download_sources(
            "english_adult",
            [self._nzb(
                provider_key="prowlarr",
                nzb_indexer="prowlarr",
                nzb_item_id="",
                display_title="Rollback row",
                association_scope="ai_curator_pick",
                association_key="pick_rb",
            )],
            observed_at=old,
        )
        source_id = res["results"][0]["source_id"]
        with smart_db.get_connection() as conn:
            conn.execute(
                "CREATE TRIGGER fail_link_delete BEFORE DELETE ON download_source_links "
                "BEGIN SELECT RAISE(ABORT, 'forced failure'); END"
            )
            conn.commit()
        with self.assertRaises(Exception):
            svc.prune_download_sources(now=now, batch=500)
        with smart_db.get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM download_sources").fetchone()[0], 1)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM download_source_links").fetchone()[0], 1)
            conn.execute("DROP TRIGGER fail_link_delete")
            conn.commit()
        self.assertEqual(
            source_id, svc.lookup_download_sources("english_adult", now=now)[0]["source_id"]
        )


class StorageStatsCleanupTests(_SmartDbBase):
    def _seed(self, now):
        old = now - timedelta(days=120)
        recent = now - timedelta(days=5)
        svc.upsert_download_sources(
            "english_adult",
            [
                self._torrent(association_scope="ai_curator_pick", association_key="pick_old1"),
                self._torrent(
                    hash=HASH_B, provider_key="knaben", display_title="Old 2",
                    association_scope="ai_curator_pick", association_key="pick_old2",
                ),
            ],
            observed_at=old,
        )
        svc.upsert_download_sources(
            "english_adult",
            [self._nzb(association_scope="ai_curator_pick", association_key="pick_new")],
            observed_at=recent,
        )
        return old, recent

    def test_storage_stats_report_counts_providers_and_size_read_only(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        old, recent = self._seed(now)
        with patch.object(
            smart_db, "init_smart_db", side_effect=AssertionError("stats migrated schema")
        ):
            stats = svc.download_source_storage_stats(now=now)
        self.assertTrue(stats["ok"])
        self.assertEqual(stats["total_sources"], 3)
        self.assertEqual(stats["recent_sources"], 1)
        self.assertEqual(stats["expired_sources"], 2)
        self.assertGreater(stats["database_size_bytes"], 0)
        self.assertEqual(stats["oldest_observed_at"], old.isoformat(timespec="seconds"))
        self.assertEqual(stats["newest_observed_at"], recent.isoformat(timespec="seconds"))
        providers = {p["provider"]: p for p in stats["providers"]}
        self.assertEqual(providers["prowlarr"], {"provider": "prowlarr", "total": 1, "expired": 1})
        self.assertEqual(providers["knaben"], {"provider": "knaben", "total": 1, "expired": 1})
        self.assertEqual(
            providers["drunkenslug"], {"provider": "drunkenslug", "total": 1, "expired": 0}
        )
        self.assertNotIn("http", str(stats).lower())
        self.assertNotIn("token", str(stats).lower())

    def test_storage_stats_missing_db_is_read_only_zero_summary(self):
        old_dir = self._tmp.name
        with tempfile.TemporaryDirectory() as fresh:
            try:
                db.DB_DIR = fresh
                with patch.object(
                    smart_db, "init_smart_db", side_effect=AssertionError("stats migrated schema")
                ):
                    stats = svc.download_source_storage_stats()
                self.assertEqual(stats["total_sources"], 0)
                self.assertEqual(stats["expired_sources"], 0)
                self.assertEqual(stats["providers"], [])
                self.assertFalse(os.path.exists(os.path.join(fresh, "smart_app.db")))
            finally:
                db.DB_DIR = old_dir

    def test_explicit_cleanup_creates_verified_backup_and_keeps_fresh_rows(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        self._seed(now)
        result = svc.cleanup_expired_download_sources(now=now)
        self.assertTrue(result["ok"])
        self.assertEqual(result["deleted"], 2)
        self.assertEqual(result["remaining"], 0)
        self.assertTrue(result["backup"].startswith("smart_app_backup_pre_source_cleanup_"))
        backup_path = os.path.join(db.BACKUP_DIR, result["backup"])
        self.assertTrue(os.path.isfile(backup_path))
        import sqlite3 as _sqlite3

        conn = _sqlite3.connect(backup_path)
        try:
            self.assertEqual(conn.execute("PRAGMA integrity_check;").fetchone()[0], "ok")
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM download_sources").fetchone()[0], 3)
        finally:
            conn.close()
        rows = svc.lookup_download_sources("english_adult", now=now)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["identity_kind"], "drunkenslug_guid")
        with smart_db.get_connection() as conn:
            ids = {r[0] for r in conn.execute("SELECT source_id FROM download_sources").fetchall()}
            linked = {
                r[0]
                for r in conn.execute("SELECT DISTINCT source_id FROM download_source_links").fetchall()
            }
        self.assertEqual(ids, linked)
        backups_before = len(os.listdir(db.BACKUP_DIR))
        again = svc.cleanup_expired_download_sources(now=now)
        self.assertEqual(again["deleted"], 0)
        self.assertEqual(again["backup"], "")
        self.assertEqual(len(os.listdir(db.BACKUP_DIR)), backups_before)

    def test_cleanup_handles_more_than_500_with_cancellation_and_partial_batches(self):
        now = datetime(2026, 12, 29, 12, 0, 0)
        old = now - timedelta(days=120)
        records = [
            self._torrent(
                hash=f"{i + 1:040x}",
                display_title=f"Old {i}",
                association_scope="ai_curator_pick",
                association_key=f"pick_{i}",
            )
            for i in range(505)
        ]
        svc.upsert_download_sources_chunked("english_adult", records, observed_at=old)
        calls = {"n": 0}

        def cancel_after_second():
            calls["n"] += 1
            if calls["n"] > 2:
                raise task_state.TaskCancelled("cancelled")

        with self.assertRaises(task_state.TaskCancelled):
            svc.cleanup_expired_download_sources(
                now=now, batch=200, raise_if_cancelled=cancel_after_second
            )
        stats = svc.download_source_storage_stats(now=now)
        self.assertEqual(stats["total_sources"], 105)
        self.assertEqual(stats["expired_sources"], 105)
        with smart_db.get_connection() as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM download_source_links").fetchone()[0], 105)
        final = svc.cleanup_expired_download_sources(now=now, batch=200)
        self.assertEqual(final["deleted"], 105)
        self.assertEqual(final["remaining"], 0)
        self.assertEqual(svc.download_source_storage_stats(now=now)["total_sources"], 0)


class RefreshTests(_SmartDbBase):
    def setUp(self):
        super().setUp()
        svc.upsert_download_sources(
            "english_adult",
            [self._torrent(hash=HASH_A), self._torrent(hash=HASH_B, display_title="Second")],
        )
        self.rows = {r["release_identity"]: r for r in svc.lookup_download_sources("english_adult")}
        self.ids = [self.rows[HASH_A]["source_id"], self.rows[HASH_B]["source_id"]]

    def test_refresh_torrents_uses_torbox_hash_check_and_distinguishes_states(self):
        diagnostics = {"ok": True, "http_status": 200}

        def fake_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update({"ok": True, "http_status": 200})
            return {HASH_A}

        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=fake_check) as check:
            result = svc.refresh_download_sources("english_adult", self.ids)
        self.assertTrue(result["ok"])
        self.assertEqual(check.call_args.args[1], "torrent")
        self.assertEqual(set(check.call_args.args[2]), {HASH_A, HASH_B})
        by_id = {item["source_id"]: item for item in result["results"]}
        self.assertEqual(by_id[self.ids[0]]["availability_state"], "cached")
        self.assertEqual(by_id[self.ids[1]]["availability_state"], "uncached")
        self.assertEqual(by_id[self.ids[0]]["last_check_outcome"], "ok")
        stored = {r["release_identity"]: r for r in svc.lookup_download_sources("english_adult")}
        self.assertEqual(stored[HASH_A]["availability_state"], "cached")
        self.assertEqual(stored[HASH_B]["availability_state"], "uncached")
        self.assertTrue(stored[HASH_A]["availability_checked_at"])

    def test_refresh_failure_keeps_last_success_and_reports_error(self):
        def ok_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update({"ok": True, "http_status": 200})
            return {HASH_A}

        def failing_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update({"ok": False, "http_status": 503})
            return set()

        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=ok_check):
            svc.refresh_download_sources("english_adult", self.ids)
        first = {r["release_identity"]: r for r in svc.lookup_download_sources("english_adult")}
        checked_at = first[HASH_A]["availability_checked_at"]
        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=failing_check):
            result = svc.refresh_download_sources("english_adult", self.ids)
        by_id = {item["source_id"]: item for item in result["results"]}
        # A failed check never claims uncached and keeps the previous success.
        self.assertEqual(by_id[self.ids[0]]["availability_state"], "cached")
        self.assertEqual(by_id[self.ids[0]]["availability_checked_at"], checked_at)
        self.assertEqual(by_id[self.ids[0]]["last_check_outcome"], "error")
        self.assertIn("503", by_id[self.ids[0]]["last_check_message"])
        # The second source kept its previous successful state (uncached) too.
        self.assertEqual(by_id[self.ids[1]]["availability_state"], "uncached")

    def test_refresh_missing_api_key_is_error_not_uncached(self):
        with patch.object(db, "get_settings", return_value={}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=AssertionError("no provider call")):
            result = svc.refresh_download_sources("english_adult", self.ids)
        for item in result["results"]:
            self.assertEqual(item["availability_state"], "unknown")
            self.assertEqual(item["last_check_outcome"], "error")
            self.assertIn("API Key", item["last_check_message"])

    def test_nzb_refresh_never_uses_torbox_cache_and_keeps_presence(self):
        svc.upsert_download_sources("english_adult", [self._nzb()])
        nzb_row = svc.lookup_download_sources("english_adult", identity="drunkenslug_guid:fixture-guid-001")[0]
        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=AssertionError("must not run")):
            result = svc.refresh_download_sources("english_adult", [nzb_row["source_id"]])
        item = result["results"][0]
        self.assertEqual(item["availability_state"], "present")
        self.assertEqual(item["last_check_outcome"], "unsupported")
        self.assertIn("not re-resolved", item["last_check_message"])

    def test_refresh_limits_and_category_isolation(self):
        with self.assertRaises(svc.DownloadSourceError):
            svc.refresh_download_sources("english_adult", [])
        with self.assertRaises(svc.DownloadSourceError):
            svc.refresh_download_sources("english_adult", [f"ds_{i}" for i in range(26)])
        with patch.object(db, "get_settings", return_value={}):
            result = svc.refresh_download_sources("jav", self.ids)
        self.assertEqual(result["checked"], 0)
        self.assertTrue(all(not item["found"] for item in result["results"]))

    def test_refresh_failure_does_not_make_old_success_fresh(self):
        def ok_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update({"ok": True, "http_status": 200})
            return {HASH_A}

        def failing_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update({"ok": False, "reason": "invalid_response", "http_status": 200})
            return set()

        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=ok_check):
            svc.refresh_download_sources("english_adult", self.ids)
        old = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
        with smart_db.get_connection() as conn:
            conn.execute(
                "UPDATE download_sources SET availability_checked_at=? WHERE release_identity=?",
                (old, HASH_A),
            )
            conn.commit()
        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=failing_check):
            result = svc.refresh_download_sources("english_adult", self.ids)
        by_id = {item["source_id"]: item for item in result["results"]}
        self.assertTrue(by_id[self.ids[0]]["stale"])
        self.assertEqual(by_id[self.ids[0]]["last_check_outcome"], "error")
        self.assertEqual(by_id[self.ids[0]]["availability_state"], "cached")

    def test_refresh_malformed_torbox_response_keeps_last_success(self):
        class _Resp:
            def __init__(self, payload, status=200):
                self.status_code = status
                self._payload = payload
                self.text = ""

            def json(self):
                return self._payload

        good = _Resp({"success": True, "data": [{"hash": HASH_A}]})
        malformed = _Resp({"success": True, "data": None})
        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api.meta_eng.HTTP_SESSION, "get", return_value=good):
            svc.refresh_download_sources("english_adult", self.ids)
        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api.meta_eng.HTTP_SESSION, "get", return_value=malformed):
            result = svc.refresh_download_sources("english_adult", self.ids)
        by_id = {item["source_id"]: item for item in result["results"]}
        self.assertEqual(by_id[self.ids[0]]["availability_state"], "cached")
        self.assertEqual(by_id[self.ids[0]]["last_check_outcome"], "error")
        self.assertIn("invalid_response", by_id[self.ids[0]]["last_check_message"])
        self.assertEqual(by_id[self.ids[1]]["availability_state"], "uncached")

    def test_refresh_cancellation_leaves_rows_untouched(self):
        calls = {"n": 0}

        def cancel_after_first():
            calls["n"] += 1
            if calls["n"] >= 2:
                raise task_state.TaskCancelled("cancelled")

        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", return_value=set()):
            with self.assertRaises(task_state.TaskCancelled):
                svc.refresh_download_sources(
                    "english_adult", self.ids, raise_if_cancelled=cancel_after_first
                )
        rows = {r["release_identity"]: r for r in svc.lookup_download_sources("english_adult")}
        self.assertEqual(rows[HASH_A]["availability_state"], "unknown")
        self.assertEqual(rows[HASH_A]["last_check_outcome"], "")


class RouteAndTaskTests(_SmartDbBase):
    def test_lookup_route_validation_and_response(self):
        response = self.client.post(
            "/api/news/download-sources/lookup", json={"category": "uncategorized"}
        )
        self.assertEqual(response.status_code, 400)
        svc.upsert_download_sources("english_adult", [self._torrent(), self._nzb()])
        with patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=AssertionError("provider call")):
            response = self.client.post(
                "/api/news/download-sources/lookup", json={"category": "english_adult"}
            )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["count"], 2)
        self.assertEqual(response.status_code, 200)
        self.assertIn("sources", data)
        bad = self.client.post(
            "/api/news/download-sources/lookup",
            json={"category": "english_adult", "ids": [f"ds_{i}" for i in range(201)]},
        )
        self.assertEqual(bad.status_code, 400)

    def test_lookup_route_filters_by_association_and_empty_ids(self):
        svc.upsert_download_sources(
            "english_adult",
            [self._torrent(association_scope="ai_pick", association_key="pick-route")],
        )
        response = self.client.post(
            "/api/news/download-sources/lookup",
            json={
                "category": "english_adult",
                "association": {"scope": "ai_pick", "key": "pick-route"},
            },
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(data["count"], 1)
        self.assertEqual(data["sources"][0]["release_identity"], HASH_A)
        missing = self.client.post(
            "/api/news/download-sources/lookup",
            json={"category": "english_adult", "ids": []},
        )
        self.assertEqual(missing.status_code, 200)
        self.assertEqual(missing.get_json()["count"], 0)

    def test_refresh_task_registration_and_route(self):
        self.assertIn("news_source_refresh", task_state.LIGHT_TASK_TYPES)
        self.assertIn("news_source_refresh", task_state.CANCELLABLE_TASK_TYPES)
        self.assertEqual(task_state.task_label("news_source_refresh"), "News source refresh")
        svc.upsert_download_sources("english_adult", [self._torrent(hash=HASH_A)])
        source_id = svc.lookup_download_sources("english_adult")[0]["source_id"]

        def ok_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update({"ok": True, "http_status": 200})
            return {HASH_A}

        with patch.object(db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=ok_check):
            response = self.client.post(
                "/api/news/download-sources/refresh",
                json={"category": "english_adult", "source_ids": [source_id]},
            )
            self.assertEqual(response.status_code, 200)
            result = wait_task_result(self.client, response)
        self.assertTrue(result["ok"])
        self.assertEqual(result["results"][0]["availability_state"], "cached")
        recent = task_state.TASK_MGR.recent_tasks()
        self.assertTrue(
            any(t["task_type"] == "news_source_refresh" and t["label"] == "News source refresh" for t in recent)
        )

    def test_refresh_route_rejects_bad_payload_and_conflicts_with_active_task(self):
        bad = self.client.post(
            "/api/news/download-sources/refresh", json={"category": "english_adult", "source_ids": []}
        )
        self.assertEqual(bad.status_code, 400)
        bad_kind = self.client.post(
            "/api/news/download-sources/refresh",
            json={"category": "english_adult", "source_ids": ["bad id!"]},
        )
        self.assertEqual(bad_kind.status_code, 400)

        gate = threading.Event()

        def slow_worker(category, source_ids):
            gate.wait(5)
            return {"ok": True, "checked": 0, "results": []}

        with patch.object(svc, "run_refresh_task", side_effect=slow_worker):
            first = self.client.post(
                "/api/news/download-sources/refresh",
                json={"category": "english_adult", "source_ids": ["ds_fixture_1"]},
            )
            self.assertEqual(first.status_code, 200)
            second = self.client.post(
                "/api/news/download-sources/refresh",
                json={"category": "english_adult", "source_ids": ["ds_fixture_1"]},
            )
            self.assertEqual(second.status_code, 409)
            body = second.get_json()
            self.assertFalse(body["ok"])
            self.assertIn("active_task", body)
            gate.set()
            wait_task_result(self.client, first)

    def test_post_adult_availability_search_explicit_and_get_alias(self):
        payload = {"ok": True, "counts": {"cached": 1}, "release": {"category": "jav"}}
        with patch("routes_adult.db.get_settings", return_value={"torbox_api_key": "secret"}), \
                patch("routes_adult._manual_rate_allowed", return_value=True), \
                patch("routes_adult.adult_availability.resolve_cached", return_value=dict(payload)) as resolver, \
                patch("routes_adult.catalog.normalize_item", return_value={"id": "manual-1"}):
            post = self.client.post(
                "/api/adult/availability/search",
                json={"q": "MIDV-123", "content": "all", "stage": "local", "nzb": False, "force": True},
            )
            get = self.client.get(
                "/api/adult/availability/search",
                query_string={"q": "MIDV-123", "stage": "configured"},
            )
        self.assertEqual(post.status_code, 200)
        self.assertEqual(get.status_code, 200)
        post_kwargs = resolver.call_args_list[0].kwargs
        self.assertFalse(post_kwargs["include_nzb"])
        self.assertTrue(post_kwargs["force"])
        self.assertEqual(post_kwargs["stage"], "local")
        get_kwargs = resolver.call_args_list[1].kwargs
        self.assertTrue(get_kwargs["include_nzb"])
        self.assertFalse(get_kwargs["force"])
        self.assertEqual(get_kwargs["stage"], "configured")


class TorboxCacheCheckTests(unittest.TestCase):
    class _Resp:
        def __init__(self, payload, status=200):
            self.status_code = status
            self._payload = payload
            self.text = ""

        def json(self):
            return self._payload

    def test_malformed_http_200_is_not_success_empty(self):
        for payload in ({"success": True, "data": None}, {"success": True}):
            with self.subTest(payload=payload):
                diag = {}
                with patch.object(
                    torbox_api.meta_eng.HTTP_SESSION,
                    "get",
                    return_value=self._Resp(payload),
                ):
                    cached = torbox_api._check_torbox_cached_hashes(
                        "k", "torrent", [HASH_A], diagnostics=diag
                    )
                self.assertEqual(cached, set())
                self.assertFalse(diag.get("ok"))
                self.assertEqual(diag.get("reason"), "invalid_response")

    def test_provider_success_false_is_error(self):
        diag = {}
        with patch.object(
            torbox_api.meta_eng.HTTP_SESSION,
            "get",
            return_value=self._Resp({"success": False, "data": []}),
        ):
            cached = torbox_api._check_torbox_cached_hashes(
                "k", "torrent", [HASH_A], diagnostics=diag
            )
        self.assertEqual(cached, set())
        self.assertFalse(diag.get("ok"))
        self.assertEqual(diag.get("reason"), "provider_error")

    def test_valid_empty_list_is_success(self):
        diag = {}
        with patch.object(
            torbox_api.meta_eng.HTTP_SESSION,
            "get",
            return_value=self._Resp({"success": True, "data": []}),
        ):
            cached = torbox_api._check_torbox_cached_hashes(
                "k", "torrent", [HASH_A], diagnostics=diag
            )
        self.assertEqual(cached, set())
        self.assertTrue(diag.get("ok"))

    def test_valid_list_returns_cached_hashes(self):
        diag = {}
        with patch.object(
            torbox_api.meta_eng.HTTP_SESSION,
            "get",
            return_value=self._Resp({"success": True, "data": [{"hash": HASH_A}]}),
        ):
            cached = torbox_api._check_torbox_cached_hashes(
                "k", "torrent", [HASH_A, HASH_B], diagnostics=diag
            )
        self.assertEqual(cached, {HASH_A})
        self.assertTrue(diag.get("ok"))


    # (storage route tests are defined in SourceStorageRouteTests below)
class SourceStorageRouteTests(_SmartDbBase):
    def test_source_storage_stats_and_cleanup_routes(self):
        self.assertIn("news_source_cleanup", task_state.LIGHT_TASK_TYPES)
        self.assertIn("news_source_cleanup", task_state.CANCELLABLE_TASK_TYPES)
        self.assertEqual(task_state.task_label("news_source_cleanup"), "News source cleanup")
        stats_resp = self.client.get("/api/news/download-sources/stats")
        self.assertEqual(stats_resp.status_code, 200)
        stats = stats_resp.get_json()
        self.assertTrue(stats["ok"])
        for key in (
            "total_sources", "recent_sources", "expired_sources",
            "database_size_bytes", "oldest_observed_at", "newest_observed_at", "providers",
        ):
            self.assertIn(key, stats)
        self.assertEqual(stats["total_sources"], 0)
        for bad_body in ({}, {"confirm": False}, {"confirm": "true"}):
            resp = self.client.post("/api/news/download-sources/cleanup", json=bad_body)
            self.assertEqual(resp.status_code, 400)
        # No expired data: explicit cleanup is a safe no-op tracked task.
        resp = self.client.post("/api/news/download-sources/cleanup", json={"confirm": True})
        self.assertEqual(resp.status_code, 200)
        result = wait_task_result(self.client, resp)
        self.assertTrue(result["ok"])
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["remaining"], 0)
        recent = task_state.TASK_MGR.recent_tasks()
        self.assertTrue(
            any(
                t["task_type"] == "news_source_cleanup"
                and t["label"] == "News source cleanup"
                for t in recent
            )
        )

    def test_cleanup_route_conflicts_with_active_task(self):
        gate = threading.Event()

        def slow_worker(batch=500):
            gate.wait(5)
            return {
                "task": "news_source_cleanup", "ok": True,
                "deleted": 0, "remaining": 0, "backup": "",
            }

        with patch.object(svc, "run_cleanup_task", side_effect=slow_worker):
            first = self.client.post(
                "/api/news/download-sources/cleanup", json={"confirm": True}
            )
            self.assertEqual(first.status_code, 200)
            second = self.client.post(
                "/api/news/download-sources/cleanup", json={"confirm": True}
            )
            self.assertEqual(second.status_code, 409)
            self.assertIn("active_task", second.get_json())
            gate.set()
            wait_task_result(self.client, first)


class StagedSearchPersistenceTests(_SmartDbBase):
    def test_observe_search_results_maps_torrent_nzb_and_historical(self):
        candidates = [
            {"kind": "torrent", "hash": HASH_A, "title": "Fixture 1080p", "source": "Knaben", "size": 123},
            {"kind": "torrent", "hash": "bad", "title": "Broken"},
            {
                "kind": "usenet",
                "title": "Fixture DS NZB",
                "source": "DrunkenSlug",
                "nzb_indexer": "drunkenslug",
                "nzb_item_id": "guid-obs",
                "size_bytes": 50,
            },
            {
                "kind": "usenet",
                "title": "Fixture Prowlarr NZB",
                "source": "Prowlarr",
                "nzb_indexer": "prowlarr",
                "nzb_item_id": "/api/v1/indexer/1/download?id=1",
            },
        ]
        result = svc.observe_search_results(
            "english_adult",
            candidates,
            association_scope="source_panel",
            association_key="pick_abc",
        )
        self.assertEqual(result["saved"], 3)
        self.assertEqual(result["skipped"], 1)
        rows = svc.lookup_download_sources(
            "english_adult",
            association_scope="source_panel",
            association_key="pick_abc",
        )
        self.assertEqual(len(rows), 3)
        by_title = {row["display_title"]: row for row in rows}
        self.assertEqual(by_title["Fixture 1080p"]["identity_kind"], "infohash")
        self.assertEqual(by_title["Fixture 1080p"]["provider_key"], "knaben")
        self.assertEqual(by_title["Fixture DS NZB"]["identity_kind"], "drunkenslug_guid")
        self.assertEqual(by_title["Fixture DS NZB"]["availability_state"], "present")
        self.assertTrue(by_title["Fixture Prowlarr NZB"]["historical_only"])

    def test_search_cache_persists_results_when_association_given(self):
        settings = {"torbox_api_key": "tb-key", "tmdb_api_key": ""}
        t_cands = [{
            "kind": "torrent", "hash": HASH_A, "title": "Assoc Film 1080p", "source": "Knaben",
            "magnet": f"magnet:?xt=urn:btih:{HASH_A}", "seeders": 5,
        }]
        n_cands = [{
            "kind": "usenet", "hash": "c" * 32, "title": "Assoc NZB", "source": "DrunkenSlug",
            "indexer": "drunkenslug", "nzb_indexer": "drunkenslug", "nzb_item_id": "assoc-guid-1",
        }]
        with patch.object(routes_discovery.db, "get_settings", return_value=settings), \
                patch.object(routes_discovery, "_get_torbox_user_info", return_value={"is_pro": True, "plan": 2}), \
                patch.object(routes_discovery, "_search_universal_torrent_candidates", return_value=t_cands), \
                patch.object(routes_discovery, "_search_public_nzb_candidates", return_value=n_cands), \
                patch.object(routes_discovery, "_check_torbox_cached_hashes", return_value={HASH_A}):
            resp = self.client.post(
                "/api/discover/search-cache",
                json={
                    "query": "Assoc Film",
                    "category": "general_movie",
                    "association_scope": "source_panel",
                    "association_key": "pick_x",
                },
            )
        self.assertEqual(resp.status_code, 200)
        rows = svc.lookup_download_sources(
            "general_movie",
            association_scope="source_panel",
            association_key="pick_x",
        )
        self.assertEqual(len(rows), 2)
        kinds = {(row["source_kind"], row["identity_kind"]) for row in rows}
        self.assertIn(("torrent", "infohash"), kinds)
        self.assertIn(("nzb", "drunkenslug_guid"), kinds)

    def test_search_cache_without_association_does_not_persist(self):
        settings = {"torbox_api_key": "tb-key", "tmdb_api_key": ""}
        t_cands = [{
            "kind": "torrent", "hash": HASH_B, "title": "Unassociated Film 1080p", "source": "Knaben",
            "magnet": f"magnet:?xt=urn:btih:{HASH_B}", "seeders": 5,
        }]
        with patch.object(routes_discovery.db, "get_settings", return_value=settings), \
                patch.object(routes_discovery, "_get_torbox_user_info", return_value={"is_pro": False, "plan": 0}), \
                patch.object(routes_discovery, "_search_universal_torrent_candidates", return_value=t_cands), \
                patch.object(routes_discovery, "_check_torbox_cached_hashes", return_value=set()):
            resp = self.client.post(
                "/api/discover/search-cache",
                json={"query": "Unassociated Film", "category": "general_movie"},
            )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(svc.lookup_download_sources("general_movie"), [])

    def test_search_cache_persistence_failure_keeps_response(self):
        settings = {"torbox_api_key": "tb-key", "tmdb_api_key": ""}
        t_cands = [{
            "kind": "torrent", "hash": HASH_A, "title": "Still Works 1080p", "source": "Knaben",
            "magnet": f"magnet:?xt=urn:btih:{HASH_A}", "seeders": 5,
        }]
        with patch.object(routes_discovery.db, "get_settings", return_value=settings), \
                patch.object(routes_discovery, "_get_torbox_user_info", return_value={"is_pro": False, "plan": 0}), \
                patch.object(routes_discovery, "_search_universal_torrent_candidates", return_value=t_cands), \
                patch.object(routes_discovery, "_check_torbox_cached_hashes", return_value={HASH_A}), \
                patch.object(svc, "observe_search_results", side_effect=RuntimeError("db locked")):
            resp = self.client.post(
                "/api/discover/search-cache",
                json={
                    "query": "Still Works",
                    "category": "general_movie",
                    "association_scope": "source_panel",
                    "association_key": "pick_fail",
                },
            )
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(len(data["results"]), 1)

    def test_adult_availability_post_persists_associated_sources(self):
        payload = {
            "ok": True,
            "release": {"id": "manual-fixed", "title": "MIDV-123"},
            "torrents": {
                "cached": [{
                    "kind": "torrent", "hash": HASH_A, "title": "MIDV-123 1080p",
                    "source": "Knaben", "magnet": f"magnet:?xt=urn:btih:{HASH_A}",
                }],
                "uncached": [],
                "unknown": [],
            },
            "nzb": [{
                "kind": "usenet", "hash": "d" * 32, "title": "MIDV-123 NZB",
                "indexer": "drunkenslug", "nzb_item_id": "avail-guid-1", "size_bytes": 100,
            }],
        }
        manual_item = {
            "id": "manual-fixed", "title": "MIDV-123", "external_id": "MIDV-123",
            "metadata_endpoint": "jav",
        }
        with patch("routes_adult.db.get_settings", return_value={"torbox_api_key": "secret"}), \
                patch("routes_adult._manual_rate_allowed", return_value=True), \
                patch("routes_adult.adult_availability.manual_release", return_value=manual_item), \
                patch("routes_adult.adult_availability.release_category", return_value="jav"), \
                patch("routes_adult.adult_availability.resolve_cached", return_value=dict(payload)), \
                patch("routes_adult.catalog.normalize_item", return_value={"id": "manual-fixed"}):
            post = self.client.post("/api/adult/availability/search", json={"q": "MIDV-123"})
        self.assertEqual(post.status_code, 200)
        rows = svc.lookup_download_sources(
            "jav", association_scope="adult_manual", association_key="manual-fixed"
        )
        self.assertEqual(len(rows), 2)
        kinds = {(row["source_kind"], row["identity_kind"]) for row in rows}
        self.assertIn(("torrent", "infohash"), kinds)
        self.assertIn(("nzb", "drunkenslug_guid"), kinds)

    def test_adult_availability_get_does_not_persist(self):
        payload = {
            "ok": True,
            "release": {"id": "manual-get", "title": "MIDV-123"},
            "torrents": {
                "cached": [{
                    "kind": "torrent", "hash": HASH_B, "title": "MIDV-123 720p",
                    "source": "Knaben", "magnet": f"magnet:?xt=urn:btih:{HASH_B}",
                }],
                "uncached": [],
                "unknown": [],
            },
            "nzb": [],
        }
        manual_item = {
            "id": "manual-get", "title": "MIDV-123", "external_id": "MIDV-123",
            "metadata_endpoint": "jav",
        }
        with patch("routes_adult.db.get_settings", return_value={"torbox_api_key": "secret"}), \
                patch("routes_adult._manual_rate_allowed", return_value=True), \
                patch("routes_adult.adult_availability.manual_release", return_value=manual_item), \
                patch("routes_adult.adult_availability.release_category", return_value="jav"), \
                patch("routes_adult.adult_availability.resolve_cached", return_value=dict(payload)), \
                patch("routes_adult.catalog.normalize_item", return_value={"id": "manual-get"}):
            get = self.client.get(
                "/api/adult/availability/search", query_string={"q": "MIDV-123"}
            )
        self.assertEqual(get.status_code, 200)
        self.assertEqual(
            svc.lookup_download_sources(
                "jav", association_scope="adult_manual", association_key="manual-get"
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
