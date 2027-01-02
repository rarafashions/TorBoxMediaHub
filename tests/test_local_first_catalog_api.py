"""Phase 4 read-only catalog API tests using a disposable SQLite database."""

from __future__ import annotations

import hashlib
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

    def _observation(self, field_key, value, observed_at):
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO catalog_metadata_observations"
                " (catalog_item_id, field_key, provider_key, normalized_value,"
                "  value_hash, first_observed_at, last_observed_at, recorded_at)"
                " VALUES (?, ?, 'javword_local', ?, ?, ?, ?, ?)",
                (
                    self.item_id,
                    field_key,
                    value,
                    hashlib.sha256(value.encode("utf-8")).hexdigest(),
                    observed_at,
                    observed_at,
                    observed_at,
                ),
            )
            conn.commit()

    def _asset(self, state, *, reference_value, relative_path=None,
               mime_type=None, byte_size=None, verified_at=None,
               updated_at="2027-01-01T00:00:00"):
        content_sha256 = "b" * 64 if relative_path else None
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO catalog_assets"
                " (catalog_item_id, asset_kind, provider_key, reference_kind,"
                "  reference_value, state, relative_path, content_sha256,"
                "  mime_type, byte_size, verified_at, created_at, updated_at)"
                " VALUES (?, 'cover', 'javword_local', 'local_catalog_code',"
                " ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self.item_id,
                    reference_value,
                    state,
                    relative_path,
                    content_sha256,
                    mime_type,
                    byte_size,
                    verified_at,
                    updated_at,
                    updated_at,
                ),
            )
            conn.commit()

    def test_detail_empty_observations_and_assets_are_honest_missing(self):
        detail = self.client.get(f"/api/catalog/items/{self.item_id}").get_json()["item"]
        metadata = detail["metadata"]
        self.assertEqual(metadata["status"], "missing")
        self.assertEqual(metadata["fields"], [])
        self.assertEqual(len(metadata["missing_fields"]), 9)
        self.assertIn("title", metadata["missing_fields"])
        self.assertEqual(metadata["total_observations"], 0)
        self.assertFalse(metadata["truncated"])
        assets = detail["assets"]
        self.assertEqual(assets["items"], [])
        self.assertEqual(assets["total"], 0)
        self.assertFalse(assets["truncated"])
        self.assertEqual(
            set(assets["counts"]),
            {
                "candidate", "found", "missing", "invalid_url", "invalid_image",
                "unreachable", "load_error", "unsupported",
            },
        )
        self.assertEqual(sum(assets["counts"].values()), 0)

    def test_detail_single_value_observations_resolve_single_source(self):
        self._observation("title", "Sample release", "2027-01-01T00:00:00")
        metadata = self.client.get(f"/api/catalog/items/{self.item_id}").get_json()["item"]["metadata"]
        self.assertEqual(metadata["status"], "single_source")
        self.assertEqual(metadata["fields"][0]["field_key"], "title")
        self.assertEqual(metadata["fields"][0]["status"], "single_source")
        self.assertFalse(metadata["truncated"])

    def test_detail_exposes_metadata_resolution_and_asset_states_without_paths(self):
        self._observation("title", "Sample release", "2027-01-01T00:00:00")
        self._observation("year", "2024", "2027-01-01T00:00:00")
        self._observation("runtime", "120", "2027-01-01T00:00:00")
        self._observation("runtime", "118", "2027-01-02T00:00:00")
        self._asset(
            "found", reference_value="REF-SECRET-1",
            relative_path="covers/private/cover.jpg", mime_type="image/jpeg",
            byte_size=1234, verified_at="2027-01-01T00:00:00",
        )
        self._asset("missing", reference_value="REF-SECRET-2")
        self._asset("load_error", reference_value="REF-SECRET-3")
        detail = self.client.get(f"/api/catalog/items/{self.item_id}").get_json()["item"]
        metadata = detail["metadata"]
        self.assertEqual(metadata["status"], "conflict")
        self.assertEqual(metadata["total_observations"], 4)
        fields = {field["field_key"]: field for field in metadata["fields"]}
        self.assertEqual(fields["title"]["status"], "single_source")
        self.assertEqual(fields["title"]["values"][0]["provider_keys"], ["javword_local"])
        self.assertEqual(fields["title"]["values"][0]["value"], "Sample release")
        self.assertEqual(fields["runtime"]["status"], "conflict")
        self.assertEqual([v["value"] for v in fields["runtime"]["values"]], ["118", "120"])
        self.assertIn("director", metadata["missing_fields"])
        self.assertNotIn("title", metadata["missing_fields"])
        assets = detail["assets"]
        self.assertEqual(assets["total"], 3)
        self.assertEqual(assets["counts"]["found"], 1)
        self.assertEqual(assets["counts"]["missing"], 1)
        self.assertEqual(assets["counts"]["load_error"], 1)
        self.assertEqual(assets["counts"]["candidate"], 0)
        found = [item for item in assets["items"] if item["state"] == "found"][0]
        self.assertTrue(found["has_local_file"])
        self.assertEqual(found["mime_type"], "image/jpeg")
        self.assertEqual(found["byte_size"], 1234)
        rendered = str(detail)
        for secret in ("covers/", "cover.jpg", "REF-SECRET", "b" * 64):
            self.assertNotIn(secret, rendered)
        listing = self.client.get("/api/catalog/items").get_json()
        self.assertNotIn("metadata", listing["items"][0])
        self.assertNotIn("assets", listing["items"][0])

    def test_detail_bounds_metadata_values_and_assets_with_truncation_flags(self):
        value_cap = routes_catalog._MAX_METADATA_VALUES_PER_FIELD
        for index in range(value_cap + 2):
            self._observation("title", f"Release {index:03d}", f"2027-01-01T00:00:{index:02d}")
        asset_cap = routes_catalog._MAX_ASSET_ITEMS
        for index in range(asset_cap + 3):
            self._asset(
                "missing", reference_value=f"ref-{index:03d}",
                updated_at=f"2027-01-01T00:{index // 60:02d}:{index % 60:02d}",
            )
        detail = self.client.get(f"/api/catalog/items/{self.item_id}").get_json()["item"]
        metadata = detail["metadata"]
        self.assertEqual(metadata["status"], "conflict")
        self.assertTrue(metadata["truncated"])
        field = metadata["fields"][0]
        self.assertEqual(field["field_key"], "title")
        self.assertTrue(field["truncated"])
        self.assertEqual(len(field["values"]), value_cap)
        self.assertEqual(metadata["total_observations"], value_cap + 2)
        assets = detail["assets"]
        self.assertTrue(assets["truncated"])
        self.assertEqual(assets["total"], asset_cap + 3)
        self.assertEqual(len(assets["items"]), asset_cap)
        self.assertEqual(assets["counts"]["missing"], asset_cap + 3)

    def test_detail_get_does_not_write_catalog_tables_or_call_providers(self):
        self._observation("title", "Sample release", "2027-01-01T00:00:00")
        self._asset("missing", reference_value="ref-readonly")
        tables = (
            "catalog_items", "catalog_identifiers", "catalog_sources",
            "catalog_source_observations", "catalog_source_links",
            "catalog_metadata_observations", "catalog_assets",
        )

        def snapshot():
            with db.get_connection() as conn:
                return {
                    table: [tuple(row) for row in conn.execute(
                        f"SELECT * FROM {table} ORDER BY 1, 2, 3"
                    ).fetchall()]
                    for table in tables
                }

        before = snapshot()
        with patch.object(
            torbox_api, "_check_torbox_cached_hashes",
            side_effect=AssertionError("GET must not call TorBox"),
        ), patch.object(
            source_store, "refresh_download_sources",
            side_effect=AssertionError("GET must not refresh cache state"),
        ):
            response = self.client.get(f"/api/catalog/items/{self.item_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(snapshot(), before)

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
