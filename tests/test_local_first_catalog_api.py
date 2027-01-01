"""Phase 4 read-only catalog API tests using a disposable SQLite database."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

import database_manager as db
import download_sources_service as source_store
import routes_catalog
import smart_news_db as smart_db
import torbox_api
from flask import Flask


class LocalFirstCatalogApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tbh-catalog-api-")
        self.old_paths = {name: getattr(db, name) for name in ("DB_DIR", "DB_PATH", "BACKUP_DIR", "CACHE_DIR", "PLAYLIST_DIR")}
        root = self.temp.name
        db.DB_DIR = os.path.join(root, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(root, "backups")
        db.CACHE_DIR = os.path.join(root, "cache")
        db.PLAYLIST_DIR = os.path.join(root, "playlists")
        db.init_db()
        smart_db.init_smart_db()
        self.app = Flask(__name__)
        self.app.register_blueprint(routes_catalog.bp)
        self.client = self.app.test_client()
        with db.get_connection() as conn:
            conn.execute("INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at) VALUES ('jav', 'release', 'Sample release', 'now', 'now')")
            self.item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute("INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at) VALUES (?, 'jav_code', 'ABCD-123', 1, 'now')", (self.item_id,))
            conn.execute("INSERT INTO catalog_sources (source_kind, identity_kind, identity_scope, release_identity, created_at, updated_at) VALUES ('torrent', 'infohash', 'global', ?, 'now', 'now')", ("a" * 40,))
            source_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute("INSERT INTO catalog_source_observations (source_id, provider_key, category, association_scope, association_key, first_observed_at, last_observed_at) VALUES (?, 'javword_local', 'jav', 'release_code', 'ABCD-123', 'now', 'now')", (source_id,))
            conn.execute("INSERT INTO catalog_source_links (catalog_item_id, source_id, category, link_method, created_at) VALUES (?, ?, 'jav', 'exact_release_code', 'now')", (self.item_id, source_id))
            conn.commit()

    def tearDown(self):
        for name, value in self.old_paths.items():
            setattr(db, name, value)
        self.temp.cleanup()

    def test_list_filters_and_paginates_durable_fields(self):
        response = self.client.get("/api/catalog/items?domain=jav&category=jav&q=ABCD-123&page=1&per_page=1")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual((payload["total"], payload["page"], payload["per_page"]), (1, 1, 1))
        self.assertEqual(payload["items"][0]["primary_identifier"], {"namespace": "jav_code", "value": "ABCD-123"})
        self.assertEqual(payload["items"][0]["source_count"], 1)
        self.assertEqual(
            payload["items"][0]["cache_counts"],
            {"cached": 0, "uncached": 0, "unknown": 1},
        )
        self.assertNotIn("a" * 40, str(payload))
        self.assertNotIn("release_identity", str(payload))

    def test_detail_returns_provenance_without_release_identity_or_cache(self):
        response = self.client.get(f"/api/catalog/items/{self.item_id}")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()["item"]
        self.assertEqual(payload["identifiers"][0]["value"], "ABCD-123")
        self.assertEqual(payload["sources"][0]["provider_keys"], ["javword_local"])
        self.assertEqual(payload["sources"][0]["cache"]["state"], "unknown")
        self.assertTrue(payload["sources"][0]["cache"]["stale"])
        self.assertEqual(
            payload["cache_counts"], {"cached": 0, "uncached": 0, "unknown": 1}
        )
        self.assertNotIn("release_identity", str(payload))
        self.assertNotIn("a" * 40, str(payload))
        self.assertNotIn("torbox_", str(payload))

    def test_invalid_filters_and_missing_item_use_safe_errors(self):
        bad = self.client.get("/api/catalog/items?domain=indo&per_page=101")
        self.assertEqual(bad.status_code, 400)
        self.assertFalse(bad.get_json()["ok"])
        missing = self.client.get("/api/catalog/items/99999")
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.get_json(), {"ok": False, "error": "Catalog item not found."})

    def _cache_source(self, cached):
        observed = source_store.upsert_download_sources(
            "jav",
            [{
                "provider_key": "javword_local",
                "source_kind": "torrent",
                "hash": "a" * 40,
                "display_title": "Sample release",
                "association_scope": "jav_local_code",
                "association_key": "ABCD-123",
            }],
        )
        source_id = observed["results"][0]["source_id"]
        diagnostics = {"ok": True, "http_status": 200}

        def fake_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update({"ok": True, "http_status": 200})
            return {"a" * 40} if cached else set()

        with patch.object(db, "get_settings", return_value={"torbox_api_key": "fixture-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=fake_check):
            source_store.refresh_download_sources("jav", [source_id])
        return source_id

    def test_list_and_detail_overlay_current_account_scoped_cache(self):
        self._cache_source(cached=True)
        listing = self.client.get("/api/catalog/items?domain=jav").get_json()
        self.assertEqual(
            listing["items"][0]["cache_counts"],
            {"cached": 1, "uncached": 0, "unknown": 0},
        )
        detail = self.client.get(f"/api/catalog/items/{self.item_id}").get_json()
        cache = detail["item"]["sources"][0]["cache"]
        self.assertEqual(cache["state"], "cached")
        self.assertEqual(cache["check_outcome"], "ok")
        self.assertFalse(cache["stale"])
        self.assertTrue(cache["checked_at"])
        self.assertEqual(
            detail["item"]["cache_counts"],
            {"cached": 1, "uncached": 0, "unknown": 0},
        )
        self.assertNotIn("a" * 40, str(detail))
        self.assertNotIn("fixture-key", str(detail))
        self.assertNotIn("torbox_", str(detail))

    def test_api_get_never_calls_provider_or_starts_task(self):
        self._cache_source(cached=True)
        with patch.object(
            torbox_api, "_check_torbox_cached_hashes",
            side_effect=AssertionError("GET must not call TorBox"),
        ):
            self.assertEqual(self.client.get("/api/catalog/items").status_code, 200)
            self.assertEqual(
                self.client.get(f"/api/catalog/items/{self.item_id}").status_code, 200
            )

    def test_rotated_scope_returns_unknown_not_old_cached_value(self):
        self._cache_source(cached=True)
        before = self.client.get(f"/api/catalog/items/{self.item_id}").get_json()
        self.assertEqual(before["item"]["sources"][0]["cache"]["state"], "cached")
        smart_db.rotate_torbox_cache_scope("test_key_rotation")
        after = self.client.get(f"/api/catalog/items/{self.item_id}").get_json()
        cache = after["item"]["sources"][0]["cache"]
        self.assertEqual(cache["state"], "unknown")
        self.assertTrue(cache["stale"])
        self.assertEqual(
            after["item"]["cache_counts"],
            {"cached": 0, "uncached": 0, "unknown": 1},
        )


if __name__ == "__main__":
    unittest.main()
