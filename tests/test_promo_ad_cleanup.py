"""Tests for promo/ad video detection, catalog exclusion, and Intelligence cleanup."""

import json
import os
import tempfile
import unittest

import app as app_module
import database_manager as db
import media_actions
from promo_ad_detector import detect_promo_ad_video
from task_test_helpers import wait_task_result


class PromoAdDetectorTests(unittest.TestCase):
    def test_detects_bundled_promo_clips_and_keeps_full_jav_movies(self):
        self.assertIsNotNone(
            detect_promo_ad_video(
                "18+游戏大全(996gg.cc)-七龍珠H版-三國志H版-三國群淫傳等.mp4",
                file_size=2001226,
            )
        )
        self.assertIsNotNone(
            detect_promo_ad_video(
                "★★★命運女神指定-免费18禁手游.mp4",
                file_size=16459875,
            )
        )
        self.assertIsNotNone(
            detect_promo_ad_video("manko.fun.mp4", file_size=11057812)
        )
        # Full-length JAV release with domain suffix must NOT be flagged.
        self.assertIsNone(
            detect_promo_ad_video(
                "SDMM-233-uncensored-nyap2p.com.mp4",
                file_size=5488449310,
            )
        )


class PromoAdIntelligenceFlowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_data_dir = db.DATA_DIR
        self.old_db_dir = db.DB_DIR
        self.old_db_path = db.DB_PATH
        db.DATA_DIR = self.tmp.name
        db.DB_DIR = os.path.join(self.tmp.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.init_db()
        db.save_settings({"local_scan_paths": json.dumps([self.tmp.name])})
        self.client = app_module.app.test_client()

    def tearDown(self):
        db.DATA_DIR = self.old_data_dir
        db.DB_DIR = self.old_db_dir
        db.DB_PATH = self.old_db_path
        self.tmp.cleanup()

    def test_scan_quarantines_promo_videos_and_supports_individual_and_bulk_delete(self):
        p1 = os.path.join(self.tmp.name, "manko.fun.mp4")
        p2 = os.path.join(self.tmp.name, "★★★命運女神指定-免费18禁手游.mp4")
        p_main = os.path.join(self.tmp.name, "SDMM-233-uncensored-nyap2p.com.mp4")
        for p in (p1, p2, p_main):
            with open(p, "wb") as f:
                f.write(b"\x00" * 1024)

        with db.get_connection() as conn:
            ts = "2026-12-25T10:00:00"
            conn.execute(
                "INSERT INTO media_items (unique_key, source_type, file_path, file_name, title, file_size, content_category, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                ("local:1", "local", p1, "manko.fun.mp4", "manko.fun", 11057812, "jav", ts, ts),
            )
            conn.execute(
                "INSERT INTO media_items (unique_key, source_type, file_path, file_name, title, file_size, content_category, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                ("local:2", "local", p2, "★★★命運女神指定-免费18禁手游.mp4", "promo", 16459875, "jav", ts, ts),
            )
            conn.execute(
                "INSERT INTO media_items (unique_key, source_type, file_path, file_name, title, file_size, content_category, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                ("local:3", "local", p_main, "SDMM-233-uncensored-nyap2p.com.mp4", "SDMM-233", 5488449310, "jav", ts, ts),
            )
            conn.commit()

        scan_resp = self.client.post("/api/intelligence/promo-ads/scan", json={})
        self.assertEqual(scan_resp.status_code, 200)
        res = wait_task_result(self.client, scan_resp)
        self.assertTrue(res["ok"])
        self.assertEqual(res["moved"], 2)
        self.assertEqual(res["total"], 2)

        # Only main JAV movie remains in media_items.
        with db.get_connection() as conn:
            remaining = conn.execute("SELECT file_name FROM media_items").fetchall()
            self.assertEqual([r[0] for r in remaining], ["SDMM-233-uncensored-nyap2p.com.mp4"])

        # Individual delete of first candidate
        cid1 = res["items"][0]["id"]
        cid2 = res["items"][1]["id"]
        d1 = self.client.post("/api/intelligence/promo-ads/delete", json={"candidate_ids": [cid1]}).get_json()
        self.assertTrue(d1["ok"])
        self.assertEqual(d1["deleted"], 1)
        self.assertEqual(d1["total"], 1)

        # Delete remaining candidate
        d2 = self.client.post("/api/intelligence/promo-ads/delete", json={"candidate_ids": [cid2]}).get_json()
        self.assertTrue(d2["ok"])
        self.assertEqual(d2["deleted"], 1)
        self.assertEqual(d2["total"], 0)
        self.assertFalse(os.path.exists(p1))
        self.assertFalse(os.path.exists(p2))
        self.assertTrue(os.path.exists(p_main))

    def _add_candidate(self, key, **entry):
        entry.setdefault("unique_key", key)
        return db.upsert_promo_ad_candidate(entry, "test promo")

    def test_cloud_delete_fails_closed_without_identity_key_or_valid_kind(self):
        cid = self._add_candidate("t-missing-id",
            source_type="cloud", torbox_kind="torrent", torbox_item_id="",
            file_name="manko.fun.mp4", file_size=1000)
        res = media_actions.delete_promo_ad_candidate_physical(cid)
        self.assertFalse(res["ok"])
        self.assertIn("item id", res["error"].lower())
        self.assertIsNotNone(db.get_promo_ad_candidate(cid))

        cid_kind = self._add_candidate("t-bad-kind",
            source_type="cloud", torbox_kind="invalid", torbox_item_id="55",
            file_name="manko.fun.mp4", file_size=1000)
        res = media_actions.delete_promo_ad_candidate_physical(cid_kind)
        self.assertFalse(res["ok"])
        self.assertIsNotNone(db.get_promo_ad_candidate(cid_kind))

        cid_key = self._add_candidate("t-no-key",
            source_type="cloud", torbox_kind="torrent", torbox_item_id="55",
            file_name="manko.fun.mp4", file_size=1000)
        res = media_actions.delete_promo_ad_candidate_physical(cid_key)
        self.assertFalse(res["ok"])
        self.assertIn("api key", res["error"].lower())
        self.assertIsNotNone(db.get_promo_ad_candidate(cid_key))

    def test_local_delete_refuses_paths_outside_registered_folders(self):
        outside = tempfile.TemporaryDirectory()
        try:
            path = os.path.join(outside.name, "manko.fun.mp4")
            with open(path, "wb") as f:
                f.write(b"\x00" * 64)
            cid = self._add_candidate("t-outside",
                source_type="local", file_path=path,
                file_name="manko.fun.mp4", file_size=64)
            res = media_actions.delete_promo_ad_candidate_physical(cid)
            self.assertFalse(res["ok"])
            self.assertIn("outside", res["error"].lower())
            self.assertTrue(os.path.exists(path))
            self.assertIsNotNone(db.get_promo_ad_candidate(cid))
        finally:
            outside.cleanup()

    def test_delete_refuses_candidate_that_no_longer_matches_detector(self):
        path = os.path.join(self.tmp.name, "ordinary-episode.mp4")
        with open(path, "wb") as f:
            f.write(b"\x00" * 64)
        cid = self._add_candidate("t-stale",
            source_type="local", file_path=path,
            file_name="ordinary-episode.mp4", file_size=64)
        res = media_actions.delete_promo_ad_candidate_physical(cid)
        self.assertFalse(res["ok"])
        self.assertIn("dismiss", res["error"].lower())
        self.assertTrue(os.path.exists(path))
        self.assertIsNotNone(db.get_promo_ad_candidate(cid))

    def test_cloud_sibling_pack_is_retained_on_torbox_and_http_errors_keep_row(self):
        from unittest.mock import patch

        with db.get_connection() as conn:
            ts = "2026-12-25T10:00:00"
            conn.execute(
                "INSERT INTO media_items (unique_key, source_type, torbox_item_id, torbox_kind, file_name, title, file_size, content_category, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                ("tb:77", "torbox", "77", "torrent", "main.mp4", "main", 5000, "jav", ts, ts),
            )
            conn.commit()
        cid = self._add_candidate("t-pack",
            source_type="cloud", torbox_kind="torrent", torbox_item_id="77",
            file_name="manko.fun.mp4", file_size=1000)
        with patch.object(media_actions.meta_eng, "HTTP_SESSION") as session:
            res = media_actions.delete_promo_ad_candidate_physical(cid)
            session.post.assert_not_called()
        self.assertTrue(res["ok"])
        self.assertFalse(res["remote_deleted"])
        self.assertIn("retained", res["note"].lower())
        self.assertIsNone(db.get_promo_ad_candidate(cid))

        cid_err = self._add_candidate("t-http-err",
            source_type="cloud", torbox_kind="torrent", torbox_item_id="88",
            file_name="manko.fun.mp4", file_size=1000)
        db.save_settings({"torbox_api_key": "tb-key-for-test"})
        class _Resp:
            status_code = 500
        with patch.object(media_actions.meta_eng, "HTTP_SESSION") as session:
            session.post.return_value = _Resp()
            res = media_actions.delete_promo_ad_candidate_physical(cid_err)
        self.assertFalse(res["ok"])
        self.assertIn("500", res["error"])
        self.assertIsNotNone(db.get_promo_ad_candidate(cid_err))
