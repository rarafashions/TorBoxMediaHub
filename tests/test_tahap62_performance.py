"""Regression tests for Tahap 6.2 performance optimizations."""

import json
import os
import tempfile
import unittest
from unittest import mock

import database_manager as db
import library_workers
import routes_subtitle_quality
from task_state import TASK_MGR


class TestTahap62Performance(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmpdir.name, "test.db")
        self._orig_db = db.DB_PATH
        self._orig_cache = db.CACHE_DIR
        db.DB_PATH = self.db_path
        db.CACHE_DIR = os.path.join(self._tmpdir.name, "cache")
        os.makedirs(db.CACHE_DIR, exist_ok=True)
        db.init_db()

    def tearDown(self):
        db.DB_PATH = self._orig_db
        db.CACHE_DIR = self._orig_cache
        self._tmpdir.cleanup()

    def test_update_media_poster_state_accepts_shared_conn(self):
        mid = db.upsert_media_item(
            {
                "unique_key": "torbox:torrent:1:0",
                "source_type": "cloud",
                "torbox_kind": "torrent",
                "torbox_item_id": "1",
                "torbox_file_id": "0",
                "file_name": "Sample.Movie.2024.mkv",
                "title": "Sample Movie",
                "content_category": "general_movie",
            }
        )
        poster_file = os.path.join(db.CACHE_DIR, "sample_poster.png")
        # Valid 1x1 transparent PNG so _is_valid_poster_file accepts it.
        valid_png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        with open(poster_file, "wb") as fh:
            fh.write(valid_png + b"\x00" * 2048)
        with db.get_connection() as conn:
            ok = db.update_media_poster_state(
                mid,
                poster_url="https://example.com/poster.jpg",
                local_poster_path=poster_file,
                status="found",
                source="tmdb",
                conn=conn,
            )
            conn.commit()
        self.assertTrue(ok)
        item = db.get_media_item(mid)
        self.assertEqual(item["poster_status"], "found")
        self.assertEqual(item["local_poster_path"], poster_file)

    def test_scan_local_skips_ffprobe_for_unchanged_completed_files(self):
        scan_dir = os.path.join(self._tmpdir.name, "videos")
        os.makedirs(scan_dir, exist_ok=True)
        video_path = os.path.join(scan_dir, "Test.Movie.2024.mkv")
        with open(video_path, "wb") as fh:
            fh.write(b"0" * 2048)

        db.save_settings({"local_scan_paths": json.dumps([scan_dir])})
        probe_calls = []

        def fake_inspect(target_path):
            probe_calls.append(target_path)
            return {
                "status": "complete",
                "duration_seconds": 5400,
                "streams": [],
                "subtitles": [],
                "artwork": [],
                "metadata": {},
            }

        with mock.patch("builtin_inspection.inspect_target", side_effect=fake_inspect), \
                mock.patch.object(
                    library_workers, "_inventory_post_enrichment",
                    return_value={"summary": "", "completed": True},
                ):
            library_workers._scan_local_folders_worker()
            self.assertEqual(len(probe_calls), 1)
            # Second scan with identical file size and completed inspection must skip ffprobe.
            library_workers._scan_local_folders_worker()
            self.assertEqual(len(probe_calls), 1)
            bp = TASK_MGR.status().get("builtin_progress") or {}
            self.assertEqual((bp.get("cover") or {}).get("skipped"), 1)

            # Modifying file size must trigger ffprobe again.
            with open(video_path, "ab") as fh:
                fh.write(b"1" * 512)
            library_workers._scan_local_folders_worker()
            self.assertEqual(len(probe_calls), 2)

    def test_batch_subtitle_worker_concurrent_completion(self):
        mids = []
        for idx in range(5):
            mids.append(
                db.upsert_media_item(
                    {
                        "unique_key": f"torbox:torrent:{idx + 10}:0",
                        "source_type": "cloud",
                        "torbox_kind": "torrent",
                        "torbox_item_id": str(idx + 10),
                        "torbox_file_id": "0",
                        "file_name": f"Movie.{idx}.2024.mkv",
                        "title": f"Movie {idx}",
                        "content_category": "general_movie",
                    }
                )
            )
        srt_path = os.path.join(db.CACHE_DIR, "dummy.en.srt")
        with open(srt_path, "w", encoding="utf-8") as fh:
            fh.write("1\n00:00:01,000 --> 00:00:02,000\nHello world\n")

        with mock.patch("dual_subtitle_engine.scan_item_subtitles", return_value=[]), mock.patch(
            "subtitle_engine.fetch_subtitle_for_language",
            side_effect=lambda item, lang, **kw: {
                "subtitle_path": srt_path,
                "subtitle_lang": lang,
                "subtitle_source": "opensubtitles",
            }
            if lang == "en"
            else None,
        ):
            TASK_MGR.start("batch_subtitles", "Testing batch subtitles", total=len(mids))
            library_workers._batch_subtitle_worker()
            status = TASK_MGR.status()
            self.assertEqual(status["current"], len(mids))
            self.assertFalse(status["running"])

    def test_subtitle_quality_audit_worker_preserves_order(self):
        mids = []
        for idx in range(4):
            mid = db.upsert_media_item(
                {
                    "unique_key": f"local:audit_{idx}.mkv",
                    "source_type": "local",
                    "file_name": f"Audit.{idx}.mkv",
                    "title": f"Audit {idx}",
                    "content_category": "general_movie",
                }
            )
            srt_path = os.path.join(db.CACHE_DIR, f"audit_{idx}.en.srt")
            with open(srt_path, "w", encoding="utf-8") as fh:
                fh.write(
                    "1\n00:00:01,000 --> 00:00:03,000\n"
                    "The movie and you are here with this love for what they have.\n"
                    "2\n00:00:04,000 --> 00:00:06,000\n"
                    "From that moment we know your world will not be just about here.\n"
                )
            db.upsert_media_subtitle(mid, "en", srt_path, "opensubtitles", verified=True)
            mids.append(mid)

        TASK_MGR.start("subtitle_quality_audit", "Audit", total=len(mids))
        routes_subtitle_quality._subtitle_quality_audit_worker(mids)
        with routes_subtitle_quality._SUBTITLE_AUDIT_BATCH_LOCK:
            results = list(routes_subtitle_quality._SUBTITLE_AUDIT_BATCH_RESULTS)
            summary = dict(routes_subtitle_quality._SUBTITLE_AUDIT_BATCH_SUMMARY)
        self.assertEqual([r["media_id"] for r in results], mids)
        self.assertEqual(summary["audited"], len(mids))
        self.assertEqual(summary["counts"]["healthy"], len(mids))

    def test_sync_cloud_skips_existing_items_and_avoids_stream_ffprobe(self):
        import torbox_sync as sync

        db.save_settings({"torbox_api_key": "synthetic"})
        # Pre-seed an existing cloud item.
        db.upsert_media_item(
            {
                "unique_key": "torbox:torrent:101:1",
                "source_type": "cloud",
                "torbox_kind": "torrent",
                "torbox_item_id": "101",
                "torbox_file_id": "1",
                "file_name": "Existing.Movie.2024.mkv",
                "title": "Existing Movie",
                "content_category": "general_movie",
            }
        )
        entries = [
            {
                "kind": "torrent",
                "item_id": "101",
                "_remote": {
                    "id": 101,
                    "name": "Existing.Movie.2024",
                    "download_finished": True,
                    "download_present": True,
                    "files": [
                        {"id": 1, "short_name": "Existing.Movie.2024.mkv", "name": "Existing.Movie.2024/Existing.Movie.2024.mkv", "size": 1000}
                    ],
                },
            },
            {
                "kind": "torrent",
                "item_id": "102",
                "_remote": {
                    "id": 102,
                    "name": "New.Movie.2025",
                    "download_finished": True,
                    "download_present": True,
                    "files": [
                        {"id": 2, "short_name": "New.Movie.2025.mkv", "name": "New.Movie.2025/New.Movie.2025.mkv", "size": 2000}
                    ],
                },
            },
        ]
        TASK_MGR.start("sync_torbox", "Sync test")
        try:
            with mock.patch("builtin_inspection.inspect_target") as m_target, mock.patch(
                "builtin_inspection.inspect_cloud"
            ) as m_cloud:
                sync._sync_torbox_cloud_worker(entries, False, True)
            m_target.assert_not_called()
            m_cloud.assert_not_called()
            status = TASK_MGR.status()
            # ST-4: an incremental entry already in the Library is a no-op.
            self.assertIn("1 new, 1 already imported skipped", status.get("message", ""))
        finally:
            if TASK_MGR.status().get("running"):
                TASK_MGR.finish("done")


if __name__ == "__main__":
    unittest.main()
