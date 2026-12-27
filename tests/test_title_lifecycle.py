"""Whole-lifecycle tests for movie/series/adult title naming convention."""

import json
import os
import tempfile
import unittest
from unittest.mock import patch

import classification_engine as class_eng
import database_manager as db
import library_workers
import metadata_engine as meta_eng
import subtitle_engine as sub_eng


class TitleLifecycleTests(unittest.TestCase):
    """Verify title normalization, persistence, enrichment hints, and subtitle queries."""

    def test_parser_preserves_year_titles_and_strips_domain_and_streaming_noise(self):
        cases = [
            ("2012 (2009).mkv", "2012"),
            ("1917 (2019).mkv", "1917"),
            (
                "www.Example.org - Blade.Runner.2049.2017.1080p.AMZN.WEB-DL.DDP5.1-FLUX.mkv",
                "Blade Runner 2049",
            ),
            ("Movie.Title.2025-FLUX.mkv", "Movie Title"),
            ("[SubsPlease] Solo Leveling - 05 [1080p].mkv", "Solo Leveling"),
        ]
        for filename, expected in cases:
            with self.subTest(filename=filename):
                self.assertEqual(meta_eng.clean_search_title(filename), expected)

        self.assertEqual(class_eng.normalize_media_title("[REC] (2007).mkv"), "REC")
        jav_parsed = meta_eng.parse_release_structure("www.javsite.com@SSIS-001-uncensored-4k.mp4")
        self.assertEqual(jav_parsed["pre_category"], "jav")
        self.assertEqual(jav_parsed["clean_series_title"], "SSIS-001")

    def test_upsert_persists_normalized_title_and_respects_manual_lock(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(db, "DATA_DIR", tmpdir), patch.object(
                db, "DB_PATH", os.path.join(tmpdir, "test.db")
            ):
                db.init_db()
                mid = db.upsert_media_item(
                    {
                        "unique_key": "torbox:torrent:1:0",
                        "source_type": "cloud",
                        "file_name": "Blade.Runner.2049.2017.1080p.WEB-DL.mkv",
                        "title": "Blade Runner 2049",
                        "normalized_title": "Blade Runner 2049",
                    }
                )
                row = db.get_media_item(mid)
                self.assertEqual(row["title"], "Blade Runner 2049")
                self.assertEqual(row["normalized_title"], "Blade Runner 2049")

                # Lock title manually and verify force_meta cannot overwrite it.
                with db.get_connection() as conn:
                    conn.execute(
                        "UPDATE media_items SET title = ?, normalized_title = ?, title_is_manual = 1 WHERE id = ?",
                        ("Custom Locked Title", "Custom Locked Title", mid),
                    )
                    conn.commit()
                db.upsert_media_item(
                    {
                        "unique_key": "torbox:torrent:1:0",
                        "source_type": "cloud",
                        "file_name": "Blade.Runner.2049.2017.1080p.WEB-DL.mkv",
                        "title": "Provider Title",
                        "normalized_title": "Provider Title",
                        "_force_meta": True,
                    }
                )
                locked_row = db.get_media_item(mid)
                self.assertEqual(locked_row["title"], "Custom Locked Title")
                self.assertEqual(locked_row["normalized_title"], "Custom Locked Title")

    def test_scan_local_sets_clean_title_and_normalized_title(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            media_dir = os.path.join(tmpdir, "Movies")
            os.makedirs(media_dir, exist_ok=True)
            video_path = os.path.join(
                media_dir,
                "www.Example.org - Blade.Runner.2049.2017.1080p.AMZN.WEB-DL.DDP5.1-FLUX.mkv",
            )
            with open(video_path, "wb") as handle:
                handle.write(b"\x00" * 128)

            db_dir = os.path.join(tmpdir, "data")
            os.makedirs(db_dir, exist_ok=True)
            with patch.object(db, "DATA_DIR", db_dir), patch.object(
                db, "DB_PATH", os.path.join(db_dir, "test.db")
            ), patch.object(
                library_workers.builtin,
                "inspect_target",
                return_value={"duration_seconds": 9780, "subtitles": [], "artwork": []},
            ), patch.object(
                library_workers,
                "_inventory_post_enrichment",
                return_value={"summary": "", "completed": True},
            ):
                db.init_db()
                db.save_settings({"local_scan_paths": json.dumps([media_dir])})
                library_workers._scan_local_folders_worker(auto_enrich=False, preserve_missing=True)
                with db.get_connection() as conn:
                    row = dict(conn.execute("SELECT * FROM media_items LIMIT 1").fetchone())
                self.assertEqual(row["title"], "Blade Runner 2049")
                self.assertEqual(row["normalized_title"], "Blade Runner 2049")
                self.assertEqual(row["year"], 2017)
                self.assertEqual(
                    row["file_name"],
                    "www.Example.org - Blade.Runner.2049.2017.1080p.AMZN.WEB-DL.DDP5.1-FLUX.mkv",
                )

    def test_subtitle_query_prefers_canonical_or_normalized_title(self):
        unenriched = {
            "has_metadata": 0,
            "title_is_manual": 0,
            "title": "Blade.Runner.2049.1080p.mkv",
            "normalized_title": "Blade Runner 2049",
            "file_name": "Blade.Runner.2049.1080p.mkv",
        }
        self.assertEqual(sub_eng._preferred_subtitle_title(unenriched, False), "Blade Runner 2049")

        enriched = {
            "has_metadata": 1,
            "title_is_manual": 0,
            "title": "Spider-Man: Brand New Day",
            "normalized_title": "Spider-Man 9",
            "file_name": "Spider-Man.9.mkv",
        }
        self.assertEqual(sub_eng._preferred_subtitle_title(enriched, False), "Spider-Man: Brand New Day")

        episodic = {
            "has_metadata": 1,
            "series_title": "Solo Leveling",
            "title": "Solo Leveling S01E05",
            "normalized_title": "Solo Leveling",
            "file_name": "[SubsPlease] Solo Leveling - 05 [1080p].mkv",
        }
        self.assertEqual(sub_eng._preferred_subtitle_title(episodic, True), "Solo Leveling")

    def test_builtin_inspection_nfo_hints_feed_enrichment(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(db, "DATA_DIR", tmpdir), patch.object(
                db, "DB_PATH", os.path.join(tmpdir, "test.db")
            ):
                db.init_db()
                mid = db.upsert_media_item(
                    {
                        "unique_key": "local:sample.mkv",
                        "source_type": "local",
                        "file_name": "sample.mkv",
                        "title": "sample",
                    }
                )
                payload = {
                    "metadata_sidecars": [{"parsed": {"title": "Harakiri", "year": 1962}}],
                    "intrinsic": {"tags": {"title": "Seppuku"}},
                }
                with db.get_connection() as conn:
                    conn.execute(
                        "INSERT INTO media_builtin_inspection (media_id, inspected_at, result_json) VALUES (?, ?, ?)",
                        (mid, "2026-12-25T00:00:00", json.dumps(payload)),
                    )
                    conn.commit()
                hints, year = meta_eng._builtin_title_hints({"id": mid})
                self.assertEqual(hints, ["Harakiri", "Seppuku"])
                self.assertEqual(year, 1962)

    def test_unified_entry_standard_and_jav_series_guard(self):
        import import_policy

        # 1. Unified entry payload for Discovery/Roxxy hint
        hinted = import_policy.normalize_media_entry_payload(
            {"file_name": "Raw.Release.2025.1080p.mkv", "parent_name": "Downloads"},
            hint_metadata={"name": "Canonical Film", "year": 2025, "tmdb_id": 12345},
            is_new=True,
        )
        self.assertEqual(hinted["title"], "Canonical Film")
        self.assertEqual(hinted["normalized_title"], "Canonical Film")
        self.assertEqual(hinted["tmdb_id"], 12345)

        # 2. Existing item (is_new=False) never overwrites title
        existing = import_policy.normalize_media_entry_payload(
            {"file_name": "Raw.Release.2025.1080p.mkv", "title": "Raw.Release.2025.1080p.mkv"},
            is_new=False,
        )
        self.assertNotIn("title", existing)
        self.assertEqual(existing["normalized_title"], "Raw Release")

        # 3. consolidate_series_groups never turns JAV into a Series and keeps Anime episodic
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.object(db, "DATA_DIR", tmpdir), patch.object(
                db, "DB_PATH", os.path.join(tmpdir, "test.db")
            ):
                db.init_db()
                jav_id = db.upsert_media_item(
                    {
                        "unique_key": "torbox:torrent:99:0",
                        "source_type": "cloud",
                        "file_name": "www.javsite.com@SSIS-001.mp4",
                        "title": "SSIS-001",
                        "code_id": "SSIS-001",
                        "content_category": "jav",
                    }
                )
                anime_id = db.upsert_media_item(
                    {
                        "unique_key": "torbox:torrent:100:0",
                        "source_type": "cloud",
                        "file_name": "[SubsPlease] Solo Leveling - 05 [1080p].mkv",
                        "title": "Solo Leveling",
                        "content_category": "uncategorized",
                    }
                )
                db.consolidate_series_groups()
                jav_row = db.get_media_item(jav_id)
                anime_row = db.get_media_item(anime_id)
                self.assertIsNone(jav_row["season_num"])
                self.assertIsNone(jav_row["episode_num"])
                self.assertEqual(jav_row["content_category"], "jav")
                self.assertEqual(anime_row["content_category"], "anime")
                self.assertEqual(anime_row["episode_num"], 5)


if __name__ == "__main__":
    unittest.main()
