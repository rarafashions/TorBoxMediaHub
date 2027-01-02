"""Additive read-only catalog_refs on GET /api/media/<id> (exact canonical JAV code)."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

import app as tbh
import database_manager as db
import metadata_engine


class MediaCatalogRefsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="tbh-media-catalog-refs-")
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
        self.client = tbh.app.test_client()
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO catalog_items (domain, media_type, canonical_title, created_at, updated_at)"
                " VALUES ('jav', 'release', 'Sample release', 'now', 'now')"
            )
            self.catalog_item_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            conn.execute(
                "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at)"
                " VALUES (?, 'jav_code', 'SSIS-123', 1, 'now')",
                (self.catalog_item_id,),
            )
            conn.commit()
        self._media_seq = 0

    def tearDown(self):
        for name, value in self.old_paths.items():
            setattr(db, name, value)
        self.temp.cleanup()

    def _insert_media(self, *, category="jav", code_id="SSIS-123", title="Sample Media"):
        self._media_seq += 1
        with db.get_connection() as conn:
            cur = conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, content_category,"
                " code_id, source_type, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, 'local', 'now', 'now')",
                (
                    f"local:catalog-refs:{self._media_seq}",
                    f"{title}.mkv",
                    title,
                    category,
                    code_id,
                ),
            )
            media_id = cur.lastrowid
            conn.commit()
        return media_id

    def test_exact_canonical_jav_code_returns_single_catalog_ref(self):
        media_id = self._insert_media()
        with patch.object(
            metadata_engine, "extract_jav_code", wraps=metadata_engine.extract_jav_code
        ) as extract:
            response = self.client.get(f"/api/media/{media_id}")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(
            payload["item"]["catalog_refs"],
            [
                {
                    "catalog_item_id": self.catalog_item_id,
                    "namespace": "jav_code",
                    "value": "SSIS-123",
                    "match_method": "exact_canonical_jav_code",
                }
            ],
        )
        self.assertIn(
            False,
            [call.kwargs.get("allow_generic_fallback") for call in extract.call_args_list],
        )

    def test_strict_normalizer_accepts_case_and_trim_but_returns_stored_canonical_value(self):
        for raw in ("ssis-123", " SSIS-123 "):
            with self.subTest(raw=raw):
                media_id = self._insert_media(code_id=raw)
                item = self.client.get(f"/api/media/{media_id}").get_json()["item"]
                self.assertEqual(
                    item["catalog_refs"][0]["value"],
                    "SSIS-123",
                )

    def test_noncanonical_or_blank_code_returns_empty_refs(self):
        for code_id in ("SSIS-123 copy", "SSIS-123 (uncensored)", "SSIS-123-C", "ABCD-123", "", None):
            with self.subTest(code_id=code_id):
                media_id = self._insert_media(code_id=code_id)
                response = self.client.get(f"/api/media/{media_id}")
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.get_json()["item"]["catalog_refs"], [])

    def test_unmatched_canonical_code_returns_empty_refs(self):
        media_id = self._insert_media(code_id="IPX-777")
        item = self.client.get(f"/api/media/{media_id}").get_json()["item"]
        self.assertEqual(item["catalog_refs"], [])

    def test_non_jav_categories_never_resolve_catalog_refs(self):
        for category in ("english_adult", "general_movie", "tv_show", "indo", "anime"):
            with self.subTest(category=category):
                media_id = self._insert_media(category=category, code_id="SSIS-123")
                item = self.client.get(f"/api/media/{media_id}").get_json()["item"]
                self.assertEqual(item["catalog_refs"], [])

    def test_identifier_namespace_must_be_jav_code(self):
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO catalog_identifiers (catalog_item_id, namespace, value, is_primary, created_at)"
                " VALUES (?, 'other_namespace', 'SSIS-999', 0, 'now')",
                (self.catalog_item_id,),
            )
            conn.commit()
        media_id = self._insert_media(code_id="SSIS-999")
        item = self.client.get(f"/api/media/{media_id}").get_json()["item"]
        self.assertEqual(item["catalog_refs"], [])

    def test_missing_media_keeps_404_contract(self):
        response = self.client.get("/api/media/999999")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.get_json(), {"ok": False, "error": "Media not found."})

    def test_existing_media_detail_fields_remain_intact(self):
        media_id = self._insert_media(title="Fixture Title")
        response = self.client.get(f"/api/media/{media_id}")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        item = payload["item"]
        self.assertEqual(item["id"], media_id)
        self.assertEqual(item["title"], "Fixture Title")
        self.assertEqual(item["file_name"], "Fixture Title.mkv")
        self.assertEqual(item["content_category"], "jav")
        self.assertEqual(item["code_id"], "SSIS-123")
        self.assertIsInstance(item["subtitle_tracks"], list)
        self.assertIsInstance(item["built_in_metadata"], list)
        self.assertEqual(len(item["catalog_refs"]), 1)

    def test_media_detail_is_read_only_and_calls_no_provider(self):
        exact_id = self._insert_media()
        noncanonical_id = self._insert_media(code_id="SSIS-123 copy", title="Noncanonical")
        tables = (
            "media_items",
            "catalog_items",
            "catalog_identifiers",
            "catalog_sources",
            "catalog_source_observations",
            "catalog_source_links",
            "catalog_metadata_observations",
            "catalog_assets",
        )

        def snapshot():
            with db.get_connection() as conn:
                schema = [
                    tuple(row)
                    for row in conn.execute(
                        "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name"
                    ).fetchall()
                ]
                return schema, {
                    table: [tuple(row) for row in conn.execute(f"SELECT * FROM {table} ORDER BY 1").fetchall()]
                    for table in tables
                }

        before = snapshot()
        with patch.object(
            metadata_engine, "enrich_media_item",
            side_effect=AssertionError("GET must not call metadata providers"),
        ), patch.object(
            db, "upsert_media_item",
            side_effect=AssertionError("GET must not write media rows"),
        ), patch.object(
            db, "record_media_process_event",
            side_effect=AssertionError("GET must not write process events"),
        ):
            first = self.client.get(f"/api/media/{exact_id}")
            second = self.client.get(f"/api/media/{noncanonical_id}")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(first.get_json()["item"]["catalog_refs"][0]["catalog_item_id"], self.catalog_item_id)
        self.assertEqual(second.get_json()["item"]["catalog_refs"], [])
        self.assertEqual(snapshot(), before)
        with db.get_connection() as conn:
            stored = conn.execute(
                "SELECT code_id FROM media_items WHERE id = ?", (noncanonical_id,)
            ).fetchone()
        self.assertEqual(stored["code_id"], "SSIS-123 copy")

    def test_legacy_database_without_catalog_table_returns_empty_refs(self):
        media_id = self._insert_media()
        with db.get_connection() as conn:
            conn.execute("DROP TABLE catalog_identifiers")
            conn.commit()
        response = self.client.get(f"/api/media/{media_id}")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["item"]["catalog_refs"], [])


if __name__ == "__main__":
    unittest.main()
