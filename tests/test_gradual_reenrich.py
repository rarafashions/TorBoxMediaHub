"""Gradual paced re-enrichment worker: chunking, cooldown-aware waits, requeue."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import database_manager as db
import library_workers
import metadata_engine as meta


class _FakeTask:
    def __init__(self, cancel_after=None):
        self.updates = []
        self.finished = []
        self.cancel_after = cancel_after
        self._checks = 0

    def update(self, **kwargs):
        self.updates.append(kwargs)

    def finish(self, message):
        self.finished.append(message)

    def cancellation_requested(self):
        self._checks += 1
        if self.cancel_after is not None and self._checks > self.cancel_after:
            return True
        return False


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

    def _insert_pending(self, key, category="english_adult", complete=False):
        mid = db.upsert_media_item({
            "unique_key": key,
            "source_type": "local",
            "file_name": f"{key}.mkv",
            "title": key,
            "content_category": category,
        })
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET classification_status='classified', has_metadata=? WHERE id=?",
                (1 if complete else 0, mid),
            )
            if complete:
                conn.execute(
                    "UPDATE media_items SET poster_status='found', local_poster_path=?, runtime=90 WHERE id=?",
                    (str(Path(self.tmp.name) / "p.jpg"), mid),
                )
            conn.commit()
        return int(mid)


class GradualReenrichWorkerTests(_TempDbMixin, unittest.TestCase):
    def _run(self, fake_task, chunk_size=20, pause_seconds=90, enrich=None, cooldown=0, sleeps=None):
        task_patch = patch.object(library_workers, "TASK_MGR", fake_task)
        cooldown_patch = patch.object(meta, "tpdb_cooldown_remaining_seconds", return_value=cooldown)
        sleep_patch = patch.object(
            library_workers, "_sleep_interruptible",
            side_effect=lambda seconds: (sleeps.append(seconds) if sleeps is not None else None) or True,
        )
        enrich_patch = patch.object(library_workers, "_enrich_ids_internal", enrich or (lambda ids, force=False: library_workers._EnrichCount(len(ids))))
        with task_patch, cooldown_patch, sleep_patch, enrich_patch:
            return library_workers._gradual_reenrich_worker(chunk_size=chunk_size, pause_seconds=pause_seconds)

    def test_no_targets_finishes_immediately(self):
        result = self._run(_FakeTask())
        self.assertEqual(result["processed"], 0)
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["rounds"], 0)
        self.assertTrue(result["summary"])

    def test_processes_backlog_in_chunks_and_waits_between_rounds(self):
        for index in range(50):
            self._insert_pending(f"grad:{index}")
        chunks = []
        sleeps = []

        def fake_enrich(ids, force=False):
            chunks.append(list(ids))
            # simulate successful enrichment so items leave the pending set
            with db.get_connection() as conn:
                for mid in ids:
                    conn.execute(
                        "UPDATE media_items SET has_metadata=1, poster_status='found', "
                        "local_poster_path=?, runtime=90 WHERE id=?",
                        (str(Path(self.tmp.name) / "p.jpg"), mid),
                    )
                conn.commit()
            return library_workers._EnrichCount(len(ids))

        result = self._run(_FakeTask(), chunk_size=20, pause_seconds=45, enrich=fake_enrich, sleeps=sleeps)
        self.assertEqual([len(c) for c in chunks], [20, 20, 10])
        self.assertEqual(result["processed"], 50)
        self.assertEqual(result["total"], 50)
        self.assertEqual(result["rounds"], 3)
        self.assertEqual(result["remaining"], 0)
        self.assertFalse(result["cancelled"])
        # one pause after each non-final chunk
        self.assertEqual(sleeps, [45, 45])
        self.assertIn("50/50", result["summary"])

    def test_cooldown_aware_wait_exceeds_pause(self):
        for index in range(30):
            self._insert_pending(f"grad:{index}")
        sleeps = []
        result = self._run(
            _FakeTask(), chunk_size=20, pause_seconds=30,
            cooldown=200, sleeps=sleeps,
        )
        self.assertEqual(result["rounds"], 2)
        self.assertEqual(sleeps, [215])  # cooldown 200 + 15 margin beats the 30s pause

    def test_deferred_items_are_requeued_for_later_rounds(self):
        ids = [self._insert_pending(f"grad:{index}") for index in range(10)]
        calls = []

        def fake_enrich(chunk, force=False):
            calls.append(list(chunk))
            # first chunk defers everything (items stay pending), second clears them
            if len(calls) == 1:
                return library_workers._EnrichCount(0, {"deferred": len(chunk), "providers": ("theporndb",), "retry_after_seconds": 120})
            with db.get_connection() as conn:
                for mid in chunk:
                    conn.execute(
                        "UPDATE media_items SET has_metadata=1, poster_status='found', "
                        "local_poster_path=?, runtime=90 WHERE id=?",
                        (str(Path(self.tmp.name) / "p.jpg"), mid),
                    )
                conn.commit()
            return library_workers._EnrichCount(len(chunk))

        result = self._run(_FakeTask(), chunk_size=5, pause_seconds=0, enrich=fake_enrich)
        # 10 targets -> chunk of 5 deferred -> requeued -> later rounds process them
        self.assertEqual(result["deferred"], 5)
        self.assertEqual(result["processed"], 10)
        self.assertEqual(result["remaining"], 0)
        self.assertGreaterEqual(result["rounds"], 3)

    def test_cancellation_stops_after_current_chunk(self):
        for index in range(40):
            self._insert_pending(f"grad:{index}")
        task = _FakeTask(cancel_after=6)  # allow first chunk, then cancel
        result = self._run(task, chunk_size=10, pause_seconds=30)
        self.assertTrue(result["cancelled"])
        self.assertIn("stopped", result["summary"].lower())
        self.assertLessEqual(result["processed"], 40)

    def test_round_summary_reports_enrichment_sources(self):
        for index in range(10):
            self._insert_pending(f"grad:{index}")
        task = _FakeTask()

        def fake_enrich(ids, force=False):
            with db.get_connection() as conn:
                for mid in ids:
                    conn.execute(
                        "UPDATE media_items SET has_metadata=1, poster_status='found', "
                        "local_poster_path=?, runtime=90 WHERE id=?",
                        (str(Path(self.tmp.name) / "p.jpg"), mid),
                    )
                conn.commit()
            return library_workers._EnrichCount(
                len(ids), {"sources": {"stashdb": 7, "theporndb": 3}}
            )

        self._run(task, chunk_size=10, pause_seconds=0, enrich=fake_enrich)
        round_logs = [
            str(u.get("log_line") or "")
            for u in task.updates
            if str(u.get("log_line") or "").startswith("Round ")
        ]
        self.assertEqual(len(round_logs), 1)
        self.assertIn("stashdb=7", round_logs[0])
        self.assertIn("theporndb=3", round_logs[0])

    def test_round_cap_prevents_unbounded_retry(self):
        for index in range(100):
            self._insert_pending(f"grad:{index}")

        def always_defer(chunk, force=False):
            return library_workers._EnrichCount(0, {"deferred": len(chunk), "providers": ("theporndb",), "retry_after_seconds": 1})

        result = self._run(_FakeTask(), chunk_size=5, pause_seconds=0, enrich=always_defer)
        self.assertEqual(result["rounds"], library_workers.GRADUAL_REENRICH_MAX_ROUNDS)
        self.assertGreater(result["remaining"], 0)
        self.assertIn("still pending", result["summary"])

    def test_no_trailing_wait_after_round_cap(self):
        for index in range(100):
            self._insert_pending(f"grad:{index}")
        sleeps = []

        result = self._run(
            _FakeTask(),
            chunk_size=5,
            pause_seconds=30,
            enrich=lambda ids, force=False: library_workers._EnrichCount(len(ids)),
            sleeps=sleeps,
        )
        self.assertEqual(result["rounds"], library_workers.GRADUAL_REENRICH_MAX_ROUNDS)
        self.assertEqual(
            sleeps,
            [30] * (library_workers.GRADUAL_REENRICH_MAX_ROUNDS - 1),
        )

    def test_default_chunk_size_is_50(self):
        self.assertEqual(library_workers.GRADUAL_REENRICH_DEFAULT_CHUNK, 50)
        self.assertEqual(library_workers.GRADUAL_REENRICH_DEFAULT_PAUSE, 90)


if __name__ == "__main__":
    unittest.main()