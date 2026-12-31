"""Bulk manual classification and learned-rule reuse.

Covers the weak-source fix for literal ``none`` metadata_source rows, the bulk
classification endpoint (multi-select + category + learn), and learned rules
being reused by later import/Roxxy classifications without overriding stronger
deterministic evidence.
"""

import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import classification_engine as class_eng
import database_manager as db
import import_policy
import routes_media
import roxxy_download_engine as rde
from task_state import BackgroundTaskManager


class WeakSourcePolicyTests(unittest.TestCase):
    def test_literal_none_metadata_source_is_weak(self):
        item = {"metadata_source": "none"}
        self.assertFalse(import_policy._row_category_is_evidence_backed(item))
        verdict = {
            "classification_status": "classified",
            "detected_category": "general_movie",
            "classification_method": "title_plus_year",
            "category_confidence": 82,
            "warnings": [],
        }
        self.assertTrue(
            import_policy._reclassification_category_change_allowed(
                "uncategorized", verdict, item
            )
        )
        needs_review = {
            "classification_status": "needs_review",
            "detected_category": None,
        }
        kept = import_policy._preserve_evidence_backed_category(
            "general_movie", item, needs_review
        )
        self.assertEqual(kept["classification_status"], "needs_review")
        self.assertIsNone(kept.get("detected_category"))

    def test_provider_source_remains_evidence_backed(self):
        item = {"metadata_source": "tmdb"}
        self.assertTrue(import_policy._row_category_is_evidence_backed(item))
        verdict = {
            "classification_status": "classified",
            "detected_category": "tv_show",
        }
        self.assertFalse(
            import_policy._reclassification_category_change_allowed(
                "general_movie", verdict, item
            )
        )


class _TempDbAppMixin:
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._saved_paths = (
            db.DB_DIR, db.DB_PATH, db.BACKUP_DIR, db.CACHE_DIR, db.PLAYLIST_DIR
        )
        db.DB_DIR = os.path.join(self.temp_dir.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.init_db()
        self.client = app_module.app.test_client()
        self.task_mgr = BackgroundTaskManager()
        self._task_mgr_patch = patch.object(routes_media, "TASK_MGR", self.task_mgr)
        self._task_mgr_patch.start()
        self.addCleanup(self._task_mgr_patch.stop)
        self.addCleanup(self._drain_tasks)

    def _drain_tasks(self):
        for task in self.task_mgr.active_tasks():
            self.task_mgr.complete_if_active(task["task_id"], "Test cleanup")

    def tearDown(self):
        (
            db.DB_DIR, db.DB_PATH, db.BACKUP_DIR, db.CACHE_DIR, db.PLAYLIST_DIR
        ) = self._saved_paths
        self.temp_dir.cleanup()

    def _insert_media(
        self,
        *,
        key,
        file_name,
        parent_name="",
        title=None,
        category="uncategorized",
        status="pending",
        method="no_engine_matched",
        locked=0,
        metadata_source="none",
        code_id=None,
    ):
        now = "2026-01-01T00:00:00"
        with db.get_connection() as conn:
            cur = conn.execute(
                """INSERT INTO media_items (
                    unique_key, source_type, file_name, parent_name, title,
                    normalized_title, content_category, classification_status,
                    classification_method, category_confidence,
                    classification_locked, classifier_version,
                    metadata_source, code_id, created_at, updated_at
                ) VALUES (?, 'local', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    key, file_name, parent_name, title or file_name,
                    title or os.path.splitext(file_name)[0], category, status,
                    method, 0.5 if status != "manually_classified" else 1.0,
                    int(locked), class_eng.CLASSIFIER_VERSION,
                    metadata_source, code_id, now, now,
                ),
            )
            media_id = int(cur.lastrowid)
            conn.commit()
        return media_id


class BulkClassificationTests(_TempDbAppMixin, unittest.TestCase):
    def test_bulk_apply_classifies_selected_rows_and_learns_rules(self):
        uncategorized_id = self._insert_media(
            key="bulk:1",
            file_name="ZXXY-101.mp4",
            parent_name="MyJAVFolder",
            title="ZXXY-101",
        )
        review_id = self._insert_media(
            key="bulk:2",
            file_name="ZXXY-102.mp4",
            parent_name="MyJAVFolder",
            title="ZXXY-102",
            category="general_movie",
            status="needs_review",
            method="unverified_code",
        )
        locked_id = self._insert_media(
            key="bulk:3",
            file_name="Locked.Movie.2024.mkv",
            title="Locked Movie",
            status="needs_review",
            locked=1,
        )
        already_id = self._insert_media(
            key="bulk:4",
            file_name="ZXXY-103.mp4",
            title="ZXXY-103",
            category="jav",
            status="manually_classified",
            method="manual",
            locked=0,
        )

        response = self.client.post(
            "/api/media/bulk-classification",
            json={
                "media_ids": [
                    uncategorized_id, review_id, locked_id, already_id, 999999,
                ],
                "category": "jav",
                "note": "Bulk JAV review",
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["updated"], 2)
        self.assertEqual(payload["skipped"], 3)
        self.assertEqual(payload["skipped_locked"], 1)
        self.assertEqual(payload["skipped_not_found"], 1)
        self.assertEqual(payload["skipped_already_classified"], 1)
        self.assertEqual(
            set(payload["updated_ids"]), {uncategorized_id, review_id}
        )
        self.assertGreaterEqual(payload["learned_rules_added"], 1)
        self.assertTrue(any(
            rule["rule_type"] == "jav_prefix"
            and rule["pattern"] == "zxxy"
            and rule["category"] == "jav"
            for rule in payload["learned_rules"]
        ))

        with db.get_connection() as conn:
            rows = {
                int(row["id"]): dict(row)
                for row in conn.execute("SELECT * FROM media_items").fetchall()
            }
            histories = conn.execute(
                "SELECT media_id, previous_category, new_category, note "
                "FROM media_classification_history ORDER BY media_id"
            ).fetchall()
        for media_id in (uncategorized_id, review_id):
            row = rows[media_id]
            self.assertEqual(row["content_category"], "jav")
            self.assertEqual(row["classification_status"], "manually_classified")
            self.assertEqual(row["classification_locked"], 1)
            self.assertEqual(row["is_adult"], 1)
            self.assertEqual(row["classification_method"], "manual")
        self.assertEqual(rows[locked_id]["content_category"], "uncategorized")
        self.assertEqual(rows[locked_id]["classification_locked"], 1)
        self.assertEqual(rows[already_id]["classification_status"], "manually_classified")
        self.assertEqual(len(histories), 2)
        self.assertTrue(all(h["note"] == "Bulk JAV review" for h in histories))

        rules = db.get_learned_classification_rules()
        self.assertTrue(any(
            rule["rule_type"] == "jav_prefix" and rule["pattern"] == "zxxy"
            for rule in rules
        ))

    def test_bulk_validation_and_learn_toggle(self):
        empty = self.client.post(
            "/api/media/bulk-classification", json={"media_ids": [], "category": "jav"}
        )
        self.assertEqual(empty.status_code, 400)
        bad_category = self.client.post(
            "/api/media/bulk-classification",
            json={"media_ids": [1], "category": "uncategorized"},
        )
        self.assertEqual(bad_category.status_code, 400)
        bad_ids = self.client.post(
            "/api/media/bulk-classification",
            json={"media_ids": ["abc"], "category": "jav"},
        )
        self.assertEqual(bad_ids.status_code, 400)
        oversized = self.client.post(
            "/api/media/bulk-classification",
            json={"media_ids": list(range(1, 502)), "category": "jav"},
        )
        self.assertEqual(oversized.status_code, 400)

        media_id = self._insert_media(
            key="bulk:no-learn",
            file_name="ZXXY-201.mp4",
            parent_name="MyJAVFolder",
            title="ZXXY-201",
        )
        response = self.client.post(
            "/api/media/bulk-classification",
            json={
                "media_ids": [media_id],
                "category": "jav",
                "learn": False,
                "lock": False,
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["updated"], 1)
        self.assertEqual(payload["learned_rules_added"], 0)
        self.assertEqual(payload["learned_rules"], [])
        self.assertEqual(db.get_learned_classification_rules(), [])
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT content_category, classification_locked FROM media_items WHERE id = ?",
                (media_id,),
            ).fetchone()
        self.assertEqual(row["content_category"], "jav")
        self.assertEqual(int(row["classification_locked"]), 0)

    def test_include_locked_allows_explicit_override(self):
        locked_id = self._insert_media(
            key="bulk:include-locked",
            file_name="ZXXY-301.mp4",
            title="ZXXY-301",
            category="general_movie",
            status="manually_classified",
            method="manual",
            locked=1,
        )
        response = self.client.post(
            "/api/media/bulk-classification",
            json={
                "media_ids": [locked_id],
                "category": "jav",
                "include_locked": True,
                "learn": False,
            },
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["updated"], 1)
        self.assertEqual(payload["skipped_locked"], 0)
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT content_category, classification_status FROM media_items WHERE id = ?",
                (locked_id,),
            ).fetchone()
        self.assertEqual(row["content_category"], "jav")
        self.assertEqual(row["classification_status"], "manually_classified")


    def test_bulk_conflicts_with_active_heavy_tasks_without_writing(self):
        media_id = self._insert_media(
            key="bulk:guard",
            file_name="ZXXY-401.mp4",
            parent_name="MyJAVFolder",
            title="ZXXY-401",
        )
        for task_type in ("sync_torbox", "scan_local", "naming_classification"):
            with self.subTest(task_type=task_type):
                self.assertTrue(self.task_mgr.start(task_type, "Running"))
                response = self.client.post(
                    "/api/media/bulk-classification",
                    json={"media_ids": [media_id], "category": "jav"},
                )
                self.assertEqual(response.status_code, 409)
                payload = response.get_json()
                self.assertFalse(payload["ok"])
                self.assertEqual(payload["active_task"]["task_type"], task_type)
                self.assertIn("active_task", payload)
                self._drain_tasks()
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT content_category, classification_status FROM media_items WHERE id = ?",
                (media_id,),
            ).fetchone()
            history_count = conn.execute(
                "SELECT COUNT(*) AS total FROM media_classification_history"
            ).fetchone()["total"]
        self.assertEqual(row["content_category"], "uncategorized")
        self.assertEqual(row["classification_status"], "pending")
        self.assertEqual(int(history_count), 0)

    def test_bulk_single_flight_and_task_is_finalized(self):
        first_id = self._insert_media(
            key="bulk:flight:1",
            file_name="ZXXY-501.mp4",
            title="ZXXY-501",
        )
        second_id = self._insert_media(
            key="bulk:flight:2",
            file_name="ZXXY-502.mp4",
            title="ZXXY-502",
        )
        self.assertTrue(self.task_mgr.start("bulk_classification", "Bulk classify"))
        conflict = self.client.post(
            "/api/media/bulk-classification",
            json={"media_ids": [first_id], "category": "jav"},
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(
            conflict.get_json()["active_task"]["task_type"], "bulk_classification"
        )
        self._drain_tasks()

        response = self.client.post(
            "/api/media/bulk-classification",
            json={"media_ids": [first_id], "category": "jav"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.task_mgr.active_tasks(), [])
        recent = self.task_mgr.recent_tasks()
        self.assertEqual(recent[0]["task_type"], "bulk_classification")
        self.assertEqual(recent[0]["status"], "completed")
        self.assertEqual(recent[0]["label"], "Bulk classify")

        follow_up = self.client.post(
            "/api/media/bulk-classification",
            json={"media_ids": [second_id], "category": "jav"},
        )
        self.assertEqual(follow_up.status_code, 200)
        self.assertTrue(follow_up.get_json()["ok"])

    def test_bulk_validation_precedes_conflict_guard(self):
        self.assertTrue(self.task_mgr.start("sync_torbox", "Sync running"))
        invalid = self.client.post(
            "/api/media/bulk-classification",
            json={"media_ids": [1], "category": "uncategorized"},
        )
        self.assertEqual(invalid.status_code, 400)
        valid_shape = self.client.post(
            "/api/media/bulk-classification",
            json={"media_ids": [1], "category": "jav"},
        )
        self.assertEqual(valid_shape.status_code, 409)
        self.assertEqual(
            valid_shape.get_json()["active_task"]["task_type"], "sync_torbox"
        )

    def test_bulk_partial_failure_reports_failed_row_and_continues(self):
        ok_id = self._insert_media(
            key="bulk:partial:1", file_name="ZXXY-601.mp4", title="ZXXY-601"
        )
        bad_id = self._insert_media(
            key="bulk:partial:2", file_name="ZXXY-602.mp4", title="ZXXY-602"
        )
        ok2_id = self._insert_media(
            key="bulk:partial:3", file_name="ZXXY-603.mp4", title="ZXXY-603"
        )
        real_apply = db.apply_manual_classification

        def flaky_apply(media_id, **kwargs):
            if media_id == bad_id:
                raise RuntimeError("simulated failure")
            return real_apply(media_id, **kwargs)

        with patch.object(db, "apply_manual_classification", side_effect=flaky_apply):
            response = self.client.post(
                "/api/media/bulk-classification",
                json={
                    "media_ids": [ok_id, bad_id, ok2_id],
                    "category": "jav",
                    "learn": False,
                },
            )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["partial"])
        self.assertEqual(payload["requested_count"], 3)
        self.assertEqual(payload["updated"], 2)
        self.assertEqual(payload["skipped"], 0)
        self.assertEqual(payload["failed_count"], 1)
        self.assertEqual(
            payload["failed"],
            [{"id": bad_id, "stage": "classify", "error": "RuntimeError"}],
        )
        self.assertEqual(payload["updated_ids"], [ok_id, ok2_id])
        self.assertEqual(
            payload["requested_count"],
            payload["updated"] + payload["skipped"] + payload["failed_count"],
        )
        with db.get_connection() as conn:
            rows = {
                int(row["id"]): dict(row)
                for row in conn.execute("SELECT * FROM media_items").fetchall()
            }
            history = conn.execute(
                "SELECT media_id FROM media_classification_history ORDER BY id"
            ).fetchall()
        self.assertEqual(rows[ok_id]["content_category"], "jav")
        self.assertEqual(rows[ok2_id]["content_category"], "jav")
        self.assertEqual(rows[bad_id]["content_category"], "uncategorized")
        self.assertEqual([int(row["media_id"]) for row in history], [ok_id, ok2_id])

    def test_bulk_learning_failure_keeps_update_and_reports_partial(self):
        first_id = self._insert_media(
            key="bulk:learn-fail:1",
            file_name="ZXXY-701.mp4",
            parent_name="MyJAVFolder",
            title="ZXXY-701",
        )
        second_id = self._insert_media(
            key="bulk:learn-fail:2",
            file_name="ZXXY-702.mp4",
            parent_name="MyJAVFolder",
            title="ZXXY-702",
        )
        real_learn = db._learn_classification_rules_detailed

        def flaky_learn(item, category):
            if int(item.get("id") or 0) == second_id:
                raise RuntimeError("simulated learn failure")
            return real_learn(item, category)

        with patch.object(db, "_learn_classification_rules_detailed", side_effect=flaky_learn):
            response = self.client.post(
                "/api/media/bulk-classification",
                json={"media_ids": [first_id, second_id], "category": "jav"},
            )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertTrue(payload["partial"])
        self.assertEqual(payload["requested_count"], 2)
        self.assertEqual(payload["updated"], 2)
        self.assertEqual(payload["failed_count"], 0)
        self.assertEqual(payload["failed"], [])
        self.assertEqual(payload["learning_failed_ids"], [second_id])
        self.assertEqual(payload["learning_failed_count"], 1)
        self.assertGreaterEqual(payload["learned_rules_added"], 1)
        with db.get_connection() as conn:
            rows = {
                int(row["id"]): dict(row)
                for row in conn.execute("SELECT * FROM media_items").fetchall()
            }
        for media_id in (first_id, second_id):
            self.assertEqual(rows[media_id]["content_category"], "jav")
            self.assertEqual(rows[media_id]["classification_status"], "manually_classified")
        self.assertTrue(any(
            rule["rule_type"] == "jav_prefix" and rule["pattern"] == "zxxy"
            for rule in db.get_learned_classification_rules()
        ))

    def test_classification_write_lock_blocks_bulk_and_per_item(self):
        media_id = self._insert_media(
            key="bulk:lock", file_name="ZXXY-801.mp4", title="ZXXY-801"
        )
        acquired = routes_media._CLASSIFICATION_WRITE_LOCK.acquire(blocking=False)
        self.assertTrue(acquired)
        try:
            bulk = self.client.post(
                "/api/media/bulk-classification",
                json={"media_ids": [media_id], "category": "jav"},
            )
            single = self.client.post(
                f"/api/media/{media_id}/classification/apply",
                json={"category": "jav", "normalized_title": "ZXXY-801"},
            )
        finally:
            routes_media._CLASSIFICATION_WRITE_LOCK.release()
        for response in (bulk, single):
            self.assertEqual(response.status_code, 409)
            self.assertFalse(response.get_json()["ok"])
            self.assertIn("active_task", response.get_json())
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT content_category FROM media_items WHERE id = ?", (media_id,)
            ).fetchone()
        self.assertEqual(row["content_category"], "uncategorized")
        self.assertEqual(self.task_mgr.active_tasks(), [])

    def test_per_item_apply_conflicts_with_active_bulk_classification(self):
        media_id = self._insert_media(
            key="bulk:per-item", file_name="ZXXY-802.mp4", title="ZXXY-802"
        )
        self.assertTrue(self.task_mgr.start("bulk_classification", "Bulk classify"))
        response = self.client.post(
            f"/api/media/{media_id}/classification/apply",
            json={"category": "jav", "normalized_title": "ZXXY-802"},
        )
        self.assertEqual(response.status_code, 409)
        payload = response.get_json()
        self.assertEqual(payload["active_task"]["task_type"], "bulk_classification")
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT content_category FROM media_items WHERE id = ?", (media_id,)
            ).fetchone()
        self.assertEqual(row["content_category"], "uncategorized")


class LearnedRuleSyncTests(_TempDbAppMixin, unittest.TestCase):
    def test_candidate_extraction_skips_numeric_bracket_tags(self):
        candidates = class_eng.extract_learned_rule_candidates(
            "Swallowed Star Season 4 - E164 - [249] Subtitles.mp4",
            "Movies",
            normalized_title="Swallowed Star",
            metadata={"studio": "Sparkly Key Animation"},
            target_category="donghua",
        )
        self.assertNotIn(("release_group", "249"), candidates)
        self.assertIn(("studio", "sparkly key animation"), candidates)
        named = class_eng.extract_learned_rule_candidates(
            "Show [SubsGroup] 1080p.mkv", "Movies", target_category="donghua"
        )
        self.assertIn(("release_group", "subsgroup"), named)

    def test_sync_learns_rules_from_current_manual_items_without_mutating_media(self):
        with_metadata = self._insert_media(
            key="sync:with-meta",
            file_name="scene.mp4",
            parent_name="MyFolder",
            title="Scene",
            category="english_adult",
            status="manually_classified",
            method="manual",
            locked=1,
        )
        no_candidates = self._insert_media(
            key="sync:no-candidates",
            file_name="plain.mp4",
            parent_name="Movies",
            title="Plain",
            category="english_adult",
            status="manually_classified",
            method="manual",
            locked=1,
        )
        not_manual = self._insert_media(
            key="sync:classified",
            file_name="auto.mp4",
            parent_name="AutoFolder",
            title="Auto",
            category="english_adult",
            status="classified",
            method="explicit_adult_keyword",
        )
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET studio = ?, classification_updated_at = ? WHERE id = ?",
                ("Deep's", "2026-12-31T19:46:03", with_metadata),
            )
            conn.commit()
        before = {mid: db.get_media_item(mid) for mid in (with_metadata, no_candidates, not_manual)}

        response = self.client.post("/api/classification/learned-rules/sync")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["scanned"], 2)
        self.assertEqual(payload["rows_with_candidates"], 1)
        self.assertEqual(payload["rows_without_candidates"], 1)
        self.assertEqual(payload["rules_added"], 2)
        self.assertEqual(payload["rules_updated"], 0)
        self.assertEqual(payload["rules_unchanged"], 0)
        added = {(r["rule_type"], r["pattern"], r["category"]) for r in payload["added_rules"]}
        self.assertEqual(added, {
            ("parent_folder", "myfolder", "english_adult"),
            ("studio", "deep s", "english_adult"),
        })
        rules = db.get_learned_classification_rules()
        self.assertEqual(len(rules), 2)
        self.assertTrue(all(int(r["hit_count"]) == 1 for r in rules))
        self.assertFalse(any("autofolder" in str(r["pattern"]) for r in rules))
        for mid, previous in before.items():
            current = db.get_media_item(mid)
            for field in (
                "content_category", "classification_status", "classification_method",
                "classification_locked", "studio", "normalized_title",
            ):
                self.assertEqual(current[field], previous[field])
        with db.get_connection() as conn:
            history_count = conn.execute(
                "SELECT COUNT(*) AS total FROM media_classification_history"
            ).fetchone()["total"]
        self.assertEqual(history_count, 0)

        # A second call is a no-op: existing same-category rules keep hit_count.
        again = self.client.post("/api/classification/learned-rules/sync")
        self.assertEqual(again.status_code, 200)
        repeated = again.get_json()
        self.assertEqual(repeated["rules_added"], 0)
        self.assertEqual(repeated["rules_updated"], 0)
        self.assertEqual(repeated["rules_unchanged"], 2)
        self.assertTrue(all(int(r["hit_count"]) == 1 for r in db.get_learned_classification_rules()))

    def test_sync_updates_conflicting_rule_to_latest_manual_category(self):
        media_id = self._insert_media(
            key="sync:conflict",
            file_name="plain.mp4",
            parent_name="",
            title="Manual Scene",
            category="english_adult",
            status="manually_classified",
            method="manual",
            locked=1,
        )
        now = "2026-12-31T20:00:00"
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET studio = ?, classification_updated_at = ? WHERE id = ?",
                ("Shared Studio", now, media_id),
            )
            conn.execute(
                """INSERT INTO classification_learned_rules
                   (rule_type, pattern, category, hit_count, source_title, created_at, updated_at)
                   VALUES ('studio', 'shared studio', 'general_movie', 5, 'old', ?, ?)""",
                (now, now),
            )
            conn.commit()
        response = self.client.post("/api/classification/learned-rules/sync")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["rules_added"], 0)
        self.assertEqual(payload["rules_updated"], 1)
        self.assertEqual(payload["updated_rules"][0]["category"], "english_adult")
        self.assertEqual(payload["updated_rules"][0]["previous_category"], "general_movie")
        rules = db.get_learned_classification_rules()
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0]["category"], "english_adult")
        self.assertEqual(int(rules[0]["hit_count"]), 1)

    def test_sync_obeys_classification_write_lock_and_task_conflict(self):
        acquired = routes_media._CLASSIFICATION_WRITE_LOCK.acquire(blocking=False)
        self.assertTrue(acquired)
        try:
            busy = self.client.post("/api/classification/learned-rules/sync")
        finally:
            routes_media._CLASSIFICATION_WRITE_LOCK.release()
        self.assertEqual(busy.status_code, 409)
        self.assertFalse(busy.get_json()["ok"])
        self.assertIn("active_task", busy.get_json())

        self.assertTrue(self.task_mgr.start("sync_torbox", "Sync running"))
        try:
            conflict = self.client.post("/api/classification/learned-rules/sync")
        finally:
            self._drain_tasks()
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.get_json()["active_task"]["task_type"], "sync_torbox")
        self.assertEqual(db.get_learned_classification_rules(), [])


class LearnedRuleReuseTests(_TempDbAppMixin, unittest.TestCase):
    def _teach_jav_prefix_rule(self):
        media_id = self._insert_media(
            key="learn:source",
            file_name="ZXXY-101.mp4",
            parent_name="MyJAVFolder",
            title="ZXXY-101",
        )
        response = self.client.post(
            "/api/media/bulk-classification",
            json={"media_ids": [media_id], "category": "jav"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertGreaterEqual(response.get_json()["learned_rules_added"], 1)

    def test_import_hint_reuses_learned_rule(self):
        self._teach_jav_prefix_rule()
        verdict = import_policy._classify_import_hint(
            {}, "ZXXY-205 1080p.mp4", ""
        )
        self.assertEqual(verdict.get("classification_status"), "classified")
        self.assertEqual(verdict.get("detected_category"), "jav")
        self.assertEqual(verdict.get("classification_method"), "learned_user_rule")

    def test_deterministic_evidence_still_wins_over_learned_rule(self):
        self._teach_jav_prefix_rule()
        rules = db.get_learned_classification_rules()
        verdict = class_eng.classify_media(
            "The Example Movie 2024 1080p.mkv",
            "MyJAVFolder",
            learned_rules=rules,
        )
        self.assertEqual(verdict["detected_category"], "general_movie")
        self.assertNotEqual(verdict["classification_method"], "learned_user_rule")

    def test_roxxy_identify_reuses_learned_rule(self):
        self._teach_jav_prefix_rule()
        result = rde._identify_roxxy_media(
            {
                "file_path": "ZXXY-205 1080p.mp4",
                "file_size": 10,
                "metadata": {"name": "ZXXY-205 1080p"},
            },
            {"size": 10},
        )
        identification = result["validation"]["d2_identification"]
        self.assertEqual(identification["category"], "jav")
        self.assertEqual(identification["classification_method"], "learned_user_rule")
        self.assertEqual(identification["classification_status"], "classified")

    def test_preview_lists_matching_rows_without_mutating(self):
        self._teach_jav_prefix_rule()
        match_id = self._insert_media(
            key="preview:match",
            file_name="ZXXY-900.mp4",
            parent_name="OtherFolder",
            title="ZXXY-900",
            category="uncategorized",
            status="needs_review",
            method="unverified_code",
        )
        no_match_id = self._insert_media(
            key="preview:no-match",
            file_name="ABC-900.mp4",
            title="ABC-900",
            category="uncategorized",
            status="needs_review",
            method="unverified_code",
        )
        response = self.client.post(
            "/api/classification/learned-rules/preview", json={"limit": 50}
        )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["rules_available"], len(db.get_learned_classification_rules()))
        match_ids = {row["id"] for row in payload["matches"]}
        self.assertIn(match_id, match_ids)
        self.assertNotIn(no_match_id, match_ids)
        match = next(row for row in payload["matches"] if row["id"] == match_id)
        self.assertEqual(match["proposed_category"], "jav")
        self.assertIn("learned_rule:jav_prefix:zxxy", match["matched_rule"])
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT content_category, classification_status FROM media_items WHERE id = ?",
                (match_id,),
            ).fetchone()
        self.assertEqual(row["content_category"], "uncategorized")
        self.assertEqual(row["classification_status"], "needs_review")


if __name__ == "__main__":
    unittest.main()
