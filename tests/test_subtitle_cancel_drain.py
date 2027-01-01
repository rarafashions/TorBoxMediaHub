"""SUB-09: subtitle batch cancellation drains running workers before return.

Cancellation must not let in-flight pool workers write subtitles, failure
events, or progress updates after the batch returns, and pool workers must stay
bound to their own task even when another (light) task is active or cancelled.
"""

import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import database_manager as db
import library_workers
from task_state import TASK_MGR


class _TempDbMixin:
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name)
        changes = {
            "DB_DIR": str(path / "database"),
            "DB_PATH": str(path / "database" / "torbox_media_hub.db"),
            "BACKUP_DIR": str(path / "backups"),
            "CACHE_DIR": str(path / "cache"),
            "PLAYLIST_DIR": str(path / "playlists"),
        }
        self._db_patches = patch.multiple(db, **changes)
        self._db_patches.start()
        self.addCleanup(self._db_patches.stop)
        os.makedirs(db.CACHE_DIR, exist_ok=True)
        db.init_db()

    def _insert_media(self, key="local:sub-cancel-drain"):
        mid = db.upsert_media_item({
            "unique_key": key,
            "source_type": "local",
            "file_name": "Movie.mkv",
            "title": "Movie",
            "content_category": "general_movie",
        })
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET classification_status='classified' WHERE id=?",
                (mid,),
            )
            conn.commit()
        return int(mid)

    def _db_row_counts(self, mid):
        with db.get_connection() as conn:
            subs = conn.execute(
                "SELECT COUNT(*) FROM media_subtitles WHERE media_id=?", (mid,)
            ).fetchone()[0]
            events = conn.execute(
                "SELECT COUNT(*) FROM media_process_events "
                "WHERE media_id=? AND stage='subtitle'", (mid,)
            ).fetchone()[0]
        return int(subs), int(events)


class _SubtitleBatchTaskMixin:
    def setUp(self):
        super().setUp()
        self._drain_tasks()
        self.addCleanup(self._drain_tasks)

    def _drain_tasks(self):
        for task in TASK_MGR.active_tasks():
            TASK_MGR.mark_cancelled(task["task_id"], "Test cleanup")
        # start() binds the calling thread and leaves a pending id for spawn();
        # clear both so later tests do not inherit this test's task.
        TASK_MGR.unbind_thread()
        TASK_MGR.consume_pending_task_id()

    def _start_task(self, task_type, message):
        self.assertTrue(TASK_MGR.start(task_type, message))
        task_id = TASK_MGR.bound_task_id()
        self.assertTrue(task_id)
        return task_id

    def _run_bound(self, task_id, fn):
        outcome = {}

        def runner():
            TASK_MGR.bind_thread(task_id)
            try:
                outcome["result"] = fn()
            except BaseException as exc:
                outcome["error"] = exc
            finally:
                TASK_MGR.unbind_thread(task_id)

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        return thread, outcome


class SubtitleCancelDrainTests(_TempDbMixin, _SubtitleBatchTaskMixin, unittest.TestCase):
    def test_cancel_waits_for_running_fetch_and_skips_late_writes(self):
        mid = self._insert_media()
        task_id = self._start_task("batch_subtitle", "Subtitle batch")
        fetch_started = threading.Event()
        release_fetch = threading.Event()

        def blocking_fetch(item, language, **kwargs):
            fetch_started.set()
            release_fetch.wait(5)
            return {
                "subtitle_path": os.path.join(db.CACHE_DIR, "sub_late_en.srt"),
                "subtitle_lang": "en",
                "subtitle_source": "auto",
            }

        with patch.object(library_workers.dual_subs, "scan_item_subtitles", return_value=[]), \
                patch.object(library_workers.sub_eng, "fetch_subtitle_for_language",
                             side_effect=blocking_fetch):
            thread, outcome = self._run_bound(
                task_id, lambda: library_workers._batch_subtitle_worker(media_ids=[mid])
            )
            self.assertTrue(fetch_started.wait(5))
            self.assertTrue(TASK_MGR.request_cancel(task_id))
            # The provider call is still running, so the batch worker must not
            # return before that future finishes.
            thread.join(timeout=0.15)
            self.assertTrue(thread.is_alive())
            release_fetch.set()
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())

        self.assertNotIn("error", outcome)
        result = outcome["result"]
        self.assertTrue(result["cancelled"])
        self.assertIn("Subtitle search stopped", result["summary"])
        self.assertEqual(result["processed"], 0)
        self.assertEqual(self._db_row_counts(mid), (0, 0))
        task = TASK_MGR.get_task(task_id)
        self.assertEqual(task["status"], "cancelled")
        self.assertIn("Subtitle search stopped", task["message"])
        self.assertEqual(task["current"], 0)
        self.assertNotIn("Dual subtitles (1/1)", "\n".join(task["logs"]))

    def test_cancel_during_provider_error_records_no_failed_event(self):
        mid = self._insert_media()
        task_id = self._start_task("batch_subtitle", "Subtitle batch")
        fetch_started = threading.Event()
        release_fetch = threading.Event()

        def failing_fetch(item, language, **kwargs):
            fetch_started.set()
            release_fetch.wait(5)
            raise RuntimeError("boom after cancel")

        with patch.object(library_workers.dual_subs, "scan_item_subtitles", return_value=[]), \
                patch.object(library_workers.sub_eng, "fetch_subtitle_for_language",
                             side_effect=failing_fetch):
            thread, outcome = self._run_bound(
                task_id, lambda: library_workers._batch_subtitle_worker(media_ids=[mid])
            )
            self.assertTrue(fetch_started.wait(5))
            self.assertTrue(TASK_MGR.request_cancel(task_id))
            release_fetch.set()
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())

        self.assertNotIn("error", outcome)
        self.assertTrue(outcome["result"]["cancelled"])
        self.assertEqual(outcome["result"]["processed"], 0)
        self.assertEqual(self._db_row_counts(mid), (0, 0))

    def test_cancel_during_scan_skips_track_upsert_and_provider_fetch(self):
        mid = self._insert_media()
        task_id = self._start_task("batch_subtitle", "Subtitle batch")
        fetch_calls = []

        def cancelling_scan(item, torbox_api_key=""):
            TASK_MGR.request_cancel(task_id)
            return [{
                "language": "en",
                "subtitle_path": os.path.join(db.CACHE_DIR, "sidecar.en.srt"),
                "subtitle_source": "local",
                "is_embedded": False,
                "stream_index": None,
                "track_kind": "external",
            }]

        with patch.object(library_workers.dual_subs, "scan_item_subtitles",
                          side_effect=cancelling_scan), \
                patch.object(library_workers.sub_eng, "fetch_subtitle_for_language",
                             side_effect=lambda *a, **k: fetch_calls.append(True)):
            thread, outcome = self._run_bound(
                task_id, lambda: library_workers._batch_subtitle_worker(media_ids=[mid])
            )
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())

        self.assertNotIn("error", outcome)
        self.assertTrue(outcome["result"]["cancelled"])
        self.assertEqual(fetch_calls, [])
        self.assertEqual(self._db_row_counts(mid), (0, 0))

    def test_pool_worker_stays_bound_to_batch_task_when_other_task_cancelled(self):
        mid = self._insert_media()
        batch_id = self._start_task("batch_subtitle", "Subtitle batch")
        self.assertTrue(TASK_MGR.start("news_refresh", "News refresh"))
        news_id = TASK_MGR.bound_task_id()
        self.assertNotEqual(news_id, batch_id)
        self.assertTrue(TASK_MGR.request_cancel(news_id))
        seen = {}

        def fetch(item, language, **kwargs):
            seen["bound_task_id"] = TASK_MGR.bound_task_id()
            seen["cancel_requested"] = TASK_MGR.cancellation_requested()
            return None

        with patch.object(library_workers.dual_subs, "scan_item_subtitles", return_value=[]), \
                patch.object(library_workers.sub_eng, "fetch_subtitle_for_language",
                             side_effect=fetch):
            thread, outcome = self._run_bound(
                batch_id, lambda: library_workers._execute_subtitle_batch(media_ids=[mid])
            )
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())

        self.assertNotIn("error", outcome)
        self.assertEqual(seen.get("bound_task_id"), batch_id)
        self.assertFalse(seen.get("cancel_requested"))
        result = outcome["result"]
        self.assertFalse(result["cancelled"])
        self.assertEqual(result["processed"], 1)
        batch_task = TASK_MGR.get_task(batch_id)
        news_task = TASK_MGR.get_task(news_id)
        self.assertIn("Dual subtitles (1/1)", batch_task["message"])
        self.assertEqual(batch_task["current"], 1)
        self.assertEqual(news_task["current"], 0)
        self.assertNotIn("Dual subtitles", news_task["message"])


if __name__ == "__main__":
    unittest.main()
