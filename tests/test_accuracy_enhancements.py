"""Tests for Priority 2 accuracy improvements: classification, metadata, and subtitles."""
import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import classification_engine as class_eng
import database_manager as db
import metadata_engine as meta_eng
import subtitle_engine as sub_eng
import subtitle_match_validator as sub_val
import subtitle_quality_audit as sub_audit


class _FakeMetaResp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload


class ClassificationLearningAndGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._saved_paths = (db.DB_DIR, db.DB_PATH, db.BACKUP_DIR, db.CACHE_DIR, db.PLAYLIST_DIR)
        db.DB_DIR = os.path.join(self.temp_dir.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.init_db()
        self.client = app_module.app.test_client()

    def tearDown(self):
        (db.DB_DIR, db.DB_PATH, db.BACKUP_DIR, db.CACHE_DIR, db.PLAYLIST_DIR) = self._saved_paths
        self.temp_dir.cleanup()

    def test_manual_classification_teaches_rule_for_future_items(self):
        with db.get_connection() as conn:
            cur = conn.execute(
                """INSERT INTO media_items (
                    unique_key, source_type, file_name, parent_name, title,
                    content_category, created_at, updated_at
                ) VALUES (?, 'local', ?, ?, ?, 'uncategorized', '2026-01-01', '2026-01-01')""",
                ("test:learn:1", "ZXXY-101.mp4", "MyJAVFolder", "ZXXY-101"),
            )
            media_id = int(cur.lastrowid)
            conn.commit()

        resp = self.client.post(
            f"/api/media/{media_id}/classification/apply",
            json={"category": "jav", "normalized_title": "ZXXY-101", "learn": True},
        )
        self.assertEqual(resp.status_code, 200)
        payload = resp.get_json()
        self.assertGreaterEqual(payload["learned_rules_added"], 1)

        rules = db.get_learned_classification_rules()
        self.assertTrue(any(r["rule_type"] == "jav_prefix" and r["pattern"] == "zxxy" for r in rules))

        verdict = class_eng.classify_media("ZXXY-205 1080p.mp4", learned_rules=rules)
        self.assertEqual(verdict["classification_status"], "classified")
        self.assertEqual(verdict["detected_category"], "jav")
        self.assertEqual(verdict["classification_method"], "learned_user_rule")

        rules_resp = self.client.get("/api/classification/learned-rules")
        self.assertEqual(rules_resp.status_code, 200)
        rule_id = rules_resp.get_json()["rules"][0]["id"]
        del_resp = self.client.delete(f"/api/classification/learned-rules/{rule_id}")
        self.assertEqual(del_resp.status_code, 200)

    def test_mainstream_indonesian_movie_is_not_hijacked_into_adult_indo(self):
        verdict = class_eng.classify_media(
            "Selingkuh 2022 1080p WEB-DL.mkv",
            metadata={"tmdb_id": 99999, "type": "movie", "genres": ["Drama", "Thriller"]},
        )
        self.assertEqual(verdict["detected_category"], "general_movie")
        self.assertNotEqual(verdict["detected_category"], "indo")


class MetadataAlignmentTests(unittest.TestCase):
    def test_tmdb_allows_near_year_tolerance_and_penalizes_far_year(self):
        search_payload = {
            "results": [
                {"id": 10, "title": "The Horizon", "release_date": "2010-05-01", "genre_ids": [18]},
                {"id": 20, "title": "The Horizon", "release_date": "2024-01-15", "genre_ids": [18]},
            ]
        }
        detail_payload = {
            "id": 20,
            "title": "The Horizon",
            "release_date": "2024-01-15",
            "runtime": 112,
            "genres": [{"id": 18, "name": "Drama"}],
            "credits": {"cast": [], "crew": []},
        }
        def _fake_get(url, params=None, **_kwargs):
            if "/search/movie" in url:
                return _FakeMetaResp(search_payload)
            if "/search/tv" in url:
                return _FakeMetaResp({"results": []})
            if "/movie/20" in url:
                return _FakeMetaResp(detail_payload)
            return _FakeMetaResp({}, status_code=404)

        with patch.object(meta_eng.HTTP_SESSION, "get", side_effect=_fake_get):
            meta = meta_eng._fetch_tmdb_metadata("The Horizon", "tmdb-key", year=2025, prefer_tv=False)
        self.assertIsNotNone(meta)
        self.assertEqual(meta["tmdb_id"], 20)
        self.assertTrue(meta["_lookup"]["year_aligned"])

    def test_runtime_mismatch_marks_low_confidence_warning(self):
        item = {
            "file_name": "Short Clip 2024.mp4",
            "runtime": 6,
            "content_category": "general_movie",
        }
        fake_tmdb = {
            "title": "Short Clip",
            "series_title": "Short Clip",
            "year": 2024,
            "runtime": 115,
            "content_category": "general_movie",
            "tmdb_id": 77,
            "is_adult": 0,
            "has_metadata": 1,
            "metadata_source": "tmdb",
            "genres": ["Drama"],
            "_lookup": {"provider": "tmdb", "status": "metadata_found", "confidence": "medium"},
        }
        with patch.object(meta_eng, "_fetch_tmdb_metadata", return_value=fake_tmdb):
            enriched = meta_eng.enrich_media_item(item, {"tmdb_api_key": "k"})
        self.assertFalse(enriched["_lookup"]["runtime_aligned"])
        self.assertEqual(enriched["_lookup"]["confidence"], "low")
        self.assertIn("Video runtime", enriched["_lookup"]["warning"])


class SubtitleAccuracyTests(unittest.TestCase):
    def test_validator_prefers_matching_release_source_and_group(self):
        candidates = [
            {"SubLanguageID": "en", "MovieName": "Dune", "MovieYear": 2024, "MovieReleaseName": "Dune.2024.HDCAM-BAD"},
            {"SubLanguageID": "en", "MovieName": "Dune", "MovieYear": 2024, "MovieReleaseName": "Dune.2024.1080p.WEB-DL-FLUX"},
        ]
        ranked = sub_val.rank_candidates(
            candidates,
            title="Dune",
            year=2024,
            language="en",
            release_hint="Dune.2024.2160p.WEB-DL.H265-FLUX.mkv",
        )
        self.assertEqual(ranked[0][0]["MovieReleaseName"], "Dune.2024.1080p.WEB-DL-FLUX")
        self.assertIn("release_source_match", ranked[0][1]["reasons"])
        self.assertIn("release_group_match", ranked[0][1]["reasons"])

    def test_validator_rejects_unrelated_provider_title(self):
        ranked = sub_val.rank_candidates(
            [{
                "SubLanguageID": "en",
                "MovieName": "Interstellar",
                "MovieYear": 2014,
                "MovieReleaseName": "Interstellar.2014.WEB-DL",
            }],
            title="Dune",
            year=2024,
            language="en",
        )
        self.assertEqual(ranked, [])

    def test_validator_accepts_original_title_alias(self):
        ranked = sub_val.rank_candidates(
            [{
                "SubLanguageID": "en",
                "MovieName": "Spirited Away",
                "MovieYear": 2001,
                "MovieReleaseName": "Sen to Chihiro no Kamikakushi.2001",
            }],
            title="Spirited Away",
            title_aliases=["Sen to Chihiro no Kamikakushi"],
            year=2001,
            language="en",
        )
        self.assertEqual(len(ranked), 1)
        self.assertIn("title_match", ranked[0][1]["reasons"])

    def test_quality_audit_distinguishes_indonesian_from_malay_and_counts_frequency(self):
        with tempfile.TemporaryDirectory() as td:
            id_path = os.path.join(td, "sub_id.srt")
            with open(id_path, "w", encoding="utf-8") as f:
                f.write(
                    "1\n00:00:01,000 --> 00:00:03,000\n"
                    "Aku tidak bisa pergi karena mereka sudah datang.\n\n"
                    "2\n00:00:04,000 --> 00:00:06,000\n"
                    "Kalau kamu mau, kita bisa jalan sekarang juga.\n"
                )
            ms_path = os.path.join(td, "sub_ms.srt")
            with open(ms_path, "w", encoding="utf-8") as f:
                f.write(
                    "1\n00:00:01,000 --> 00:00:03,000\n"
                    "Awak takkan seronok kerana korang sahaja yang tahu.\n\n"
                    "2\n00:00:04,000 --> 00:00:06,000\n"
                    "Macam mana awak mahu pergi encik?\n"
                )
            id_rep = sub_audit.audit_subtitle_file(id_path, expected_language="id")
            ms_rep = sub_audit.audit_subtitle_file(ms_path, expected_language="id")
        self.assertEqual(id_rep["detected_language"], "id")
        self.assertEqual(id_rep["status"], "healthy")
        self.assertEqual(ms_rep["detected_language"], "ms")

    def test_downloaded_subtitle_audit_rejects_wrong_language_file(self):
        with tempfile.TemporaryDirectory() as td:
            bad_en = os.path.join(td, "wrong_lang.srt")
            with open(bad_en, "w", encoding="utf-8") as f:
                f.write(
                    "1\n00:00:01,000 --> 00:00:03,000\n"
                    "The quick brown fox and you know that this is not Indonesian at all.\n\n"
                    "2\n00:00:04,000 --> 00:00:06,000\n"
                    "What are you doing with that for your own good, they will know.\n"
                )
            passed = sub_eng._downloaded_subtitle_passes_audit(bad_en, "id")
            self.assertFalse(passed)
            self.assertFalse(os.path.exists(bad_en))


if __name__ == "__main__":
    unittest.main()
