"""Bulk manual classification and learned-rule reuse.

Covers the weak-source fix for literal ``none`` metadata_source rows, the bulk
classification endpoint (multi-select + category + learn), and learned rules
being reused by later import/Roxxy classifications without overriding stronger
deterministic evidence.
"""

import os
import tempfile
import unittest

import app as app_module
import classification_engine as class_eng
import database_manager as db
import import_policy
import roxxy_download_engine as rde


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
