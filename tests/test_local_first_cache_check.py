"""Phase 4 explicit JAV Local cache-check action contract tests."""

from __future__ import annotations

import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import database_manager as db
import download_sources_service as svc
import smart_news_db as smart_db
import torbox_api


HASH_A = "a" * 40
HASH_B = "b" * 40


class LocalMagnetCacheCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tbh-local-cache-check-")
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
        for path in (db.DB_DIR, db.BACKUP_DIR, db.CACHE_DIR, db.PLAYLIST_DIR):
            os.makedirs(path, exist_ok=True)
        db.init_db()
        smart_db.init_smart_db()
        self.client = app_module.app.test_client()

    def tearDown(self):
        for name, value in self.old.items():
            setattr(db, name, value)
        self.tmp.cleanup()

    def _body(self):
        return {
            "category": "jav",
            "code": "SDMM-120",
            "items": [
                {"hash": HASH_A, "title": "SDMM-120 Cached"},
                {"magnet": "magnet:?xt=urn:btih:" + HASH_B, "title": "SDMM-120 Other"},
            ],
        }

    def test_post_persists_scoped_observations_and_returns_cache_states(self):
        def fake_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update({"ok": True, "http_status": 200})
            return {HASH_A}

        with patch.object(db, "get_settings", return_value={"torbox_api_key": "fixture-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=fake_check) as check:
            response = self.client.post("/api/download/cache-check", json=self._body())
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["category"], "jav")
        self.assertEqual(payload["checked"], 2)
        self.assertEqual(
            payload["cache_counts"], {"cached": 1, "uncached": 1, "unknown": 0}
        )
        self.assertEqual(
            [item["state"] for item in payload["results"]], ["cached", "uncached"]
        )
        self.assertEqual([item["index"] for item in payload["results"]], [0, 1])
        self.assertEqual(set(check.call_args.args[2]), {HASH_A, HASH_B})
        self.assertNotIn("fixture-key", str(payload))
        self.assertNotIn("magnet:", str(payload).lower())
        self.assertNotIn(HASH_A, str(payload))
        with smart_db.get_connection() as conn:
            rows = conn.execute(
                "SELECT provider_key, identity_kind, release_identity, availability_state, "
                "availability_scope_id, display_title FROM download_sources ORDER BY release_identity"
            ).fetchall()
            active = smart_db.read_torbox_cache_scope(conn)
            association_count = conn.execute(
                "SELECT COUNT(*) FROM download_source_links "
                "WHERE association_scope='jav_local_code' AND association_key='SDMM-120'"
            ).fetchone()[0]
            raw = " ".join(str(tuple(row)) for row in rows)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["provider_key"] == "javword_local" for row in rows))
        self.assertEqual({row["availability_state"] for row in rows}, {"cached", "uncached"})
        self.assertEqual({row["availability_scope_id"] for row in rows}, {active})
        self.assertEqual(association_count, 2)
        self.assertNotIn("magnet:", raw.lower())
        self.assertNotIn("fixture-key", raw)

    def test_missing_key_is_unknown_error_not_uncached(self):
        with patch.object(db, "get_settings", return_value={}), patch.object(
            torbox_api, "_check_torbox_cached_hashes",
            side_effect=AssertionError("no provider call without key"),
        ):
            response = self.client.post("/api/download/cache-check", json=self._body())
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(
            payload["cache_counts"], {"cached": 0, "uncached": 0, "unknown": 2}
        )
        for item in payload["results"]:
            self.assertEqual(item["state"], "unknown")
            self.assertEqual(item["check_outcome"], "error")
            self.assertIn("API Key", item["message"])

    def test_provider_partial_failure_keeps_unknown_not_uncached(self):
        def fake_check(api_key, kind, hashes, diagnostics=None):
            if diagnostics is not None:
                diagnostics.update({"ok": False, "http_status": 503})
            return set()

        with patch.object(db, "get_settings", return_value={"torbox_api_key": "fixture-key"}), \
                patch.object(torbox_api, "_check_torbox_cached_hashes", side_effect=fake_check):
            payload = self.client.post("/api/download/cache-check", json=self._body()).get_json()
        self.assertEqual(
            payload["cache_counts"], {"cached": 0, "uncached": 0, "unknown": 2}
        )
        self.assertTrue(all(item["check_outcome"] == "error" for item in payload["results"]))
        self.assertTrue(all(item["state"] == "unknown" for item in payload["results"]))

    def test_invalid_body_is_safe_400_and_get_is_not_an_action(self):
        bad = self.client.post(
            "/api/download/cache-check",
            json={"category": "jav", "code": "SDMM-120", "items": []},
        )
        self.assertEqual(bad.status_code, 400)
        self.assertFalse(bad.get_json()["ok"])
        wrong_category = self.client.post(
            "/api/download/cache-check",
            json={"category": "english_adult", "items": [{"hash": HASH_A}]},
        )
        self.assertEqual(wrong_category.status_code, 400)
        get_response = self.client.get("/api/download/cache-check")
        self.assertEqual(get_response.status_code, 405)
        self.assertEqual(
            svc.build_source_record(
                "jav",
                {
                    "provider_key": "javword_local",
                    "source_kind": "torrent",
                    "hash": HASH_A,
                    "display_title": "Fixture",
                },
            )["identity_kind"],
            "infohash",
        )


if __name__ == "__main__":
    unittest.main()
