"""Automatic inventory follow-on and source-driven auto-add classification."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import classification_engine as class_eng
import database_manager as db
import library_workers
import torbox_sync


class _FakeTaskManager:
    def __init__(self):
        self.updates = []
        self.message = ""
        self.cancelled = False

    def update(self, **kwargs):
        self.updates.append(kwargs)

    def finish(self, message):
        self.message = message

    def fail(self, message):
        self.message = message

    def raise_if_cancelled(self):
        if self.cancelled:
            raise RuntimeError("cancelled")

    def cancellation_requested(self):
        return self.cancelled

    def begin_builtin_progress(self, total):
        pass

    def record_builtin_inspection(self, probe):
        pass


class _FakeHttpResponse:
    def __init__(self, data):
        self.status_code = 200
        self._data = data
        self.text = ""

    def json(self):
        return {"success": True, "data": self._data}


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

    def _set_api_key(self):
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO settings(key,value) VALUES('torbox_api_key','synthetic')"
            )
            conn.commit()

    def _insert_media(self, key, category, status, has_metadata=0):
        mid = db.upsert_media_item({
            "unique_key": key,
            "source_type": "local",
            "file_name": f"{key.split(':')[-1]}.mkv",
            "title": key.split(":")[-1],
            "content_category": category,
        })
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET classification_status=?, has_metadata=? WHERE id=?",
                (status, has_metadata, mid),
            )
            conn.commit()
        return int(mid)

    def _complete_inspection(self):
        return (
            {
                "status": "complete",
                "duration_seconds": 0,
                "streams": [],
                "subtitles": [],
                "artwork": [],
                "metadata": {},
            },
            None,
        )


class InventoryPostEnrichmentTests(_TempDbMixin, unittest.TestCase):
    def test_first_inventory_enriches_and_searches_subtitles_once(self):
        classified = self._insert_media("local:classified", "general_movie", "classified")
        manual = self._insert_media("local:manual", "tv_show", "manually_classified")
        review = self._insert_media("local:review", "anime", "needs_review")
        uncategorized = self._insert_media("local:uncat", "uncategorized", "classified")

        task = _FakeTaskManager()
        enrich_calls = []
        subtitle_calls = []

        def fake_enrich(ids, force=False):
            enrich_calls.append(list(ids))
            return len(ids)

        def fake_subtitles(ids=None):
            subtitle_calls.append(list(ids or []))
            return {
                "processed": len(ids or []),
                "downloaded": 1,
                "cancelled": False,
                "summary": "ok",
            }

        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal", side_effect=fake_enrich), \
                patch.object(library_workers, "_execute_subtitle_batch", side_effect=fake_subtitles):
            first = library_workers._inventory_post_enrichment([classified])

        self.assertTrue(first["first_run"])
        self.assertTrue(first["completed"])
        self.assertEqual(set(enrich_calls[0]), {classified, manual})
        self.assertEqual(set(subtitle_calls[0]), {classified, manual})
        self.assertNotIn(review, enrich_calls[0])
        self.assertNotIn(uncategorized, subtitle_calls[0])
        self.assertTrue(db.is_first_run_library_bootstrap_completed())
        self.assertIn("First-run library setup", first["summary"])

        # Normal settings saves cannot clear the persistent first-run marker.
        db.save_settings({db.FIRST_RUN_BOOTSTRAP_SETTING: ""})
        self.assertTrue(db.is_first_run_library_bootstrap_completed())

        # Later inventories only process newly discovered, confirmed items.
        new_id = self._insert_media("local:new", "general_movie", "classified")
        enrich_calls.clear()
        subtitle_calls.clear()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal", side_effect=fake_enrich), \
                patch.object(library_workers, "_execute_subtitle_batch", side_effect=fake_subtitles):
            later = library_workers._inventory_post_enrichment([review, new_id])

        self.assertFalse(later["first_run"])
        self.assertTrue(later["completed"])
        self.assertEqual(enrich_calls, [[new_id]])
        self.assertEqual(subtitle_calls, [[new_id]])
        self.assertIn("New videos", later["summary"])

        # A later inventory with no new external videos does no provider work.
        enrich_calls.clear()
        subtitle_calls.clear()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal", side_effect=fake_enrich), \
                patch.object(library_workers, "_execute_subtitle_batch", side_effect=fake_subtitles):
            noop = library_workers._inventory_post_enrichment([])

        self.assertTrue(noop["completed"])
        self.assertEqual(noop["summary"], "")
        self.assertEqual(enrich_calls, [])
        self.assertEqual(subtitle_calls, [])

    def test_cancelled_first_run_does_not_set_completion_marker(self):
        self._insert_media("local:cancel", "general_movie", "classified")
        task = _FakeTaskManager()

        def cancelling_subtitles(ids=None):
            task.cancelled = True
            return {
                "processed": 0,
                "downloaded": 0,
                "cancelled": True,
                "summary": "stopped",
            }

        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(
                    library_workers,
                    "_enrich_ids_internal",
                    side_effect=lambda ids, force=False: len(ids),
                ), \
                patch.object(
                    library_workers,
                    "_execute_subtitle_batch",
                    side_effect=cancelling_subtitles,
                ):
            result = library_workers._inventory_post_enrichment([])

        self.assertFalse(result["completed"])
        self.assertFalse(db.is_first_run_library_bootstrap_completed())

    def test_failed_first_run_chain_does_not_set_completion_marker(self):
        self._insert_media("local:error", "general_movie", "classified")
        task = _FakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(
                    library_workers,
                    "_enrich_ids_internal",
                    side_effect=RuntimeError("provider unavailable"),
                ), \
                patch.object(library_workers, "_execute_subtitle_batch") as subtitles:
            result = library_workers._inventory_post_enrichment([])

        self.assertFalse(result["completed"])
        self.assertEqual(result["error"], "RuntimeError")
        subtitles.assert_not_called()
        self.assertFalse(db.is_first_run_library_bootstrap_completed())

    def test_cancelled_later_follow_on_keeps_pending_and_next_inventory_retries(self):
        db.mark_first_run_library_bootstrap_completed()
        new_id = self._insert_media("local:pending", "general_movie", "classified")
        db.add_inventory_followup_pending_ids([new_id])
        task = _FakeTaskManager()

        def cancelling_subtitles(ids=None):
            task.cancelled = True
            return {
                "processed": 0,
                "downloaded": 0,
                "cancelled": True,
                "summary": "stopped",
            }

        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(
                    library_workers,
                    "_enrich_ids_internal",
                    side_effect=lambda ids, force=False: len(ids),
                ), \
                patch.object(
                    library_workers,
                    "_execute_subtitle_batch",
                    side_effect=cancelling_subtitles,
                ):
            first = library_workers._inventory_post_enrichment([])

        self.assertFalse(first["completed"])
        self.assertEqual(db.get_inventory_followup_pending_ids(), [new_id])

        retry_task = _FakeTaskManager()
        enrich_calls = []

        def fake_enrich(ids, force=False):
            enrich_calls.append(list(ids))
            return len(ids)

        def fake_subtitles(ids=None):
            return {
                "processed": len(ids or []),
                "downloaded": 0,
                "cancelled": False,
                "summary": "ok",
            }

        with patch.object(library_workers, "TASK_MGR", retry_task), \
                patch.object(library_workers, "_enrich_ids_internal", side_effect=fake_enrich), \
                patch.object(library_workers, "_execute_subtitle_batch", side_effect=fake_subtitles):
            second = library_workers._inventory_post_enrichment([])

        self.assertTrue(second["completed"])
        self.assertEqual(enrich_calls, [[new_id]])
        self.assertEqual(db.get_inventory_followup_pending_ids(), [])
        self.assertIn("New videos", second["summary"])


class ScanLocalAutoFollowOnTests(_TempDbMixin, unittest.TestCase):
    def test_scan_runs_classification_and_passes_only_new_ids(self):
        scan_dir = os.path.join(self.tmp.name, "videos")
        os.makedirs(scan_dir, exist_ok=True)
        with open(os.path.join(scan_dir, "Test.Movie.2024.mkv"), "wb") as fh:
            fh.write(b"0" * 2048)
        db.save_settings({"local_scan_paths": json.dumps([scan_dir])})

        task = _FakeTaskManager()
        class_calls = []
        helper_calls = []

        def fake_classification():
            class_calls.append(True)
            return {"total": 0, "classified": 0, "review": 0, "skipped": 0}

        def fake_inventory_post(ids=None):
            helper_calls.append(list(ids or []))
            return {"summary": "", "completed": True}

        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(
                    library_workers.builtin,
                    "inspect_target",
                    return_value={
                        "status": "complete",
                        "duration_seconds": 5400,
                        "streams": [],
                        "subtitles": [],
                        "artwork": [],
                        "metadata": {},
                    },
                ), \
                patch.object(
                    library_workers, "_run_classification_pass",
                    side_effect=fake_classification,
                ), \
                patch.object(
                    library_workers, "_inventory_post_enrichment",
                    side_effect=fake_inventory_post,
                ):
            library_workers._scan_local_folders_worker()
            self.assertEqual(len(class_calls), 1)
            self.assertEqual(len(helper_calls), 1)
            self.assertEqual(len(helper_calls[0]), 1)
            mid = helper_calls[0][0]
            self.assertIsNotNone(db.get_media_item(mid))

            # Unchanged second scan discovers no new local video.
            library_workers._scan_local_folders_worker()
            self.assertEqual(len(class_calls), 2)
            self.assertEqual(helper_calls[1], [])

    def test_classification_failure_skips_follow_on_and_leaves_first_run_pending(self):
        scan_dir = os.path.join(self.tmp.name, "videos_fail")
        os.makedirs(scan_dir, exist_ok=True)
        with open(os.path.join(scan_dir, "Broken.Movie.2024.mkv"), "wb") as fh:
            fh.write(b"0" * 2048)
        db.save_settings({"local_scan_paths": json.dumps([scan_dir])})

        task = _FakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(
                    library_workers.builtin,
                    "inspect_target",
                    return_value={
                        "status": "complete",
                        "duration_seconds": 5400,
                        "streams": [],
                        "subtitles": [],
                        "artwork": [],
                        "metadata": {},
                    },
                ), \
                patch.object(
                    library_workers,
                    "_run_classification_pass",
                    side_effect=RuntimeError("classifier unavailable"),
                ), \
                patch.object(library_workers, "_inventory_post_enrichment") as auto_follow:
            library_workers._scan_local_folders_worker()

        auto_follow.assert_not_called()
        self.assertFalse(db.is_first_run_library_bootstrap_completed())
        self.assertIn("Warnings:", task.message)
        # The new local file stays queued so the next inventory retries the
        # follow-on instead of treating the row as an unchanged file.
        self.assertEqual(len(db.get_inventory_followup_pending_ids()), 1)


class TorboxSyncAutoFollowOnTests(_TempDbMixin, unittest.TestCase):
    def _patch_sync_deps(self):
        return (
            patch.object(
                torbox_sync.builtin,
                "inspect_cloud",
                side_effect=lambda *args, **kwargs: self._complete_inspection(),
            ),
            patch.object(torbox_sync.sub_eng, "_get_torbox_temp_stream_url", return_value=None),
            patch.dict(torbox_sync._TORBOX_IMPORT_HINTS, {}, clear=True),
        )

    def test_incremental_auto_add_classifies_each_file_from_source_without_hint_metadata(self):
        self._set_api_key()
        db.save_torbox_import_hint("torrent", "555", "donghua", "", {})
        parent_with_hint = {
            "id": 555,
            "name": "Donghua Pack",
            "download_finished": True,
            "download_present": True,
            "files": [
                {"id": 1, "short_name": "Donghua.Ep01.mp4",
                 "name": "Donghua/Donghua.Ep01.mp4", "size": 100},
                {"id": 2, "short_name": "Donghua.Ep02.mp4",
                 "name": "Donghua/Donghua.Ep02.mp4", "size": 100},
            ],
        }
        parent_without_hint = {
            "id": 556,
            "name": "Some.Movie.2024.1080p",
            "download_finished": True,
            "download_present": True,
            "files": [
                {"id": 3, "short_name": "Some.Movie.2024.1080p.mkv",
                 "name": "Some.Movie.2024.1080p.mkv", "size": 200},
            ],
        }
        task = _FakeTaskManager()
        inspect_patch, stream_patch, hints_patch = self._patch_sync_deps()
        with inspect_patch, stream_patch, hints_patch, \
                patch.object(torbox_sync, "TASK_MGR", task), \
                patch.object(torbox_sync, "TORBOX_MONITOR", MagicMock()), \
                patch.object(torbox_sync, "_run_classification_pass") as classification_pass, \
                patch.object(torbox_sync, "_inventory_post_enrichment") as auto_follow:
            torbox_sync._sync_torbox_cloud_worker(
                incremental_entries=[
                    {"kind": "torrent", "item_id": "555", "_remote": parent_with_hint},
                    {"kind": "torrent", "item_id": "556", "_remote": parent_without_hint},
                ],
            )

        classification_pass.assert_called_once_with()
        auto_follow.assert_not_called()
        self.assertEqual(db.get_inventory_followup_pending_ids(), [])
        with db.get_connection() as conn:
            rows = {
                row["file_name"]: dict(row)
                for row in conn.execute("SELECT * FROM media_items").fetchall()
            }
        for name in ("Donghua.Ep01.mp4", "Donghua.Ep02.mp4"):
            row = rows[name]
            self.assertEqual(row["content_category"], "donghua")
            self.assertEqual(row["classification_status"], "classified")
            self.assertEqual(row["classification_method"], "discovery_source_donghua")
        movie = rows["Some.Movie.2024.1080p.mkv"]
        self.assertNotEqual(movie["classification_status"], "pending")
        self.assertTrue(movie["classifier_version"])

    def test_incremental_sync_reclassifies_stale_rows_without_provider_follow_on(self):
        self._set_api_key()
        stale_id = self._insert_media("torbox:usenet:900:1", "uncategorized", "classified")
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET file_name=?, parent_name=?, title=?, "
                "classification_method='legacy_import', classifier_version='d2-multicat-0', "
                "metadata_source='none' WHERE id=?",
                (
                    "Apocalypse.Z.New.World.2024.1080p.mkv",
                    "Apocalypse Z New World 2024",
                    "Apocalypse Z New World",
                    int(stale_id),
                ),
            )
            conn.commit()
        locked_id = self._insert_media("torbox:usenet:901:1", "tv_show", "manually_classified")
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET classification_locked=1, classification_method='manual', "
                "classifier_version='d2-multicat-0' WHERE id=?",
                (int(locked_id),),
            )
            conn.commit()
        parent = {
            "id": 902,
            "name": "Fresh Movie 2026 1080p",
            "download_finished": True,
            "download_present": True,
            "files": [{"id": 1, "short_name": "Fresh.Movie.2026.1080p.mkv", "size": 300}],
        }
        task = _FakeTaskManager()
        inspect_patch, stream_patch, hints_patch = self._patch_sync_deps()
        with inspect_patch, stream_patch, hints_patch, \
                patch.object(torbox_sync, "TASK_MGR", task), \
                patch.object(library_workers, "TASK_MGR", task), \
                patch.object(torbox_sync, "TORBOX_MONITOR", MagicMock()), \
                patch.object(torbox_sync, "_inventory_post_enrichment") as auto_follow:
            torbox_sync._sync_torbox_cloud_worker(
                incremental_entries=[
                    {"kind": "torrent", "item_id": "902", "_remote": parent},
                ],
            )
        auto_follow.assert_not_called()
        self.assertEqual(db.get_inventory_followup_pending_ids(), [])
        stale = db.get_media_item(int(stale_id)) or {}
        self.assertEqual(stale.get("classifier_version"), class_eng.CLASSIFIER_VERSION)
        self.assertFalse(
            stale.get("content_category") == "uncategorized"
            and stale.get("classification_status") == "classified"
        )
        locked = db.get_media_item(int(locked_id)) or {}
        self.assertEqual(locked.get("classification_status"), "manually_classified")
        self.assertEqual(locked.get("classifier_version"), "d2-multicat-0")

    def test_full_sync_runs_classification_and_post_enrichment_for_new_imports(self):
        self._set_api_key()
        title = "Fresh Movie 2026 1080p"
        parent = {
            "id": 777,
            "name": title,
            "download_finished": True,
            "download_present": True,
            "files": [{"id": 9, "short_name": f"{title}.mkv", "size": 300}],
        }

        def fake_get(url, **_kwargs):
            if url.endswith("torrents/mylist"):
                return _FakeHttpResponse([parent])
            return _FakeHttpResponse([])

        task = _FakeTaskManager()
        inspect_patch, stream_patch, hints_patch = self._patch_sync_deps()
        auto_result = {
            "summary": "First-run library setup: 1 metadata-enriched.",
            "completed": True,
        }
        with inspect_patch, stream_patch, hints_patch, \
                patch.object(torbox_sync, "TASK_MGR", task), \
                patch.object(torbox_sync, "TORBOX_MONITOR", MagicMock()), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get", side_effect=fake_get), \
                patch.object(torbox_sync, "_run_classification_pass") as classification_pass, \
                patch.object(
                    torbox_sync,
                    "_inventory_post_enrichment",
                    return_value=auto_result,
                ) as auto_follow:
            torbox_sync._sync_torbox_cloud_worker()

        classification_pass.assert_called_once_with()
        auto_follow.assert_called_once()
        new_ids = auto_follow.call_args.args[0]
        self.assertEqual(len(new_ids), 1)
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT id FROM media_items WHERE unique_key=?",
                ("torbox:torrent:777:9",),
            ).fetchone()
        self.assertEqual(int(row["id"]), int(new_ids[0]))
        self.assertIn("First-run library setup", task.message)

    def test_full_sync_classifies_manifest_item_after_source_item_without_sqlite_lock(self):
        """Mixed classify batches must not deadlock on SQLite's write lock.

        Roxxy manifest provenance uses its own connection; it must not run
        while the shared classify connection still holds an uncommitted write
        transaction from earlier discovery-source items.
        """
        self._set_api_key()
        db.save_torbox_import_hint(
            "torrent", "802", "english_adult", "",
            {"meta": {"name": "Roxxy Feature", "_roxxySource": "english_adult"}},
        )
        db.save_torbox_import_hint(
            "torrent", "803", "tv_show", "",
            {"meta": {"name": "Regular Show"}},
        )
        parents = [
            {
                "id": 800,
                "name": "Fresh Movie 2026 1080p",
                "download_finished": True,
                "download_present": True,
                "files": [{"id": 1, "short_name": "Fresh.Movie.2026.1080p.mkv", "size": 300}],
            },
            {
                "id": 802,
                "name": "Roxxy Feature",
                "download_finished": True,
                "download_present": True,
                "files": [{"id": 2, "short_name": "Roxxy.Feature.2026.mp4", "size": 300}],
            },
            {
                "id": 803,
                "name": "Regular Show",
                "download_finished": True,
                "download_present": True,
                "files": [{"id": 3, "short_name": "Regular.Show.S01E01.1080p.mkv", "size": 300}],
            },
        ]

        def fake_get(url, **_kwargs):
            if url.endswith("torrents/mylist"):
                return _FakeHttpResponse(parents)
            return _FakeHttpResponse([])

        real_get_connection = db.get_connection

        def short_lock_wait_connection():
            conn = real_get_connection()
            conn.execute("PRAGMA busy_timeout = 200;")
            return conn

        task = _FakeTaskManager()
        inspect_patch, stream_patch, hints_patch = self._patch_sync_deps()
        with inspect_patch, stream_patch, hints_patch, \
                patch.object(db, "get_connection", side_effect=short_lock_wait_connection), \
                patch.object(torbox_sync, "TASK_MGR", task), \
                patch.object(torbox_sync, "TORBOX_MONITOR", MagicMock()), \
                patch.object(torbox_sync.meta_eng.HTTP_SESSION, "get", side_effect=fake_get), \
                patch.object(torbox_sync, "_run_classification_pass") as classification_pass, \
                patch.object(
                    torbox_sync,
                    "_inventory_post_enrichment",
                    return_value={"summary": "", "completed": True},
                ) as auto_follow:
            torbox_sync._sync_torbox_cloud_worker()

        classification_pass.assert_called_once_with()
        auto_follow.assert_called_once()
        with db.get_connection() as conn:
            rows = {
                row["unique_key"]: dict(row)
                for row in conn.execute("SELECT * FROM media_items").fetchall()
            }
        self.assertEqual(len(rows), 3)
        movie = rows["torbox:torrent:800:1"]
        self.assertNotEqual(movie["classification_status"], "pending")
        self.assertTrue(movie["classifier_version"])
        manifest = rows["torbox:torrent:802:2"]
        self.assertEqual(manifest["content_category"], "english_adult")
        self.assertEqual(manifest["classification_status"], "classified")
        self.assertEqual(manifest["classification_method"], "roxxy_source_english_adult")
        show = rows["torbox:torrent:803:3"]
        self.assertEqual(show["content_category"], "tv_show")
        self.assertEqual(show["classification_status"], "classified")
        self.assertEqual(show["classification_method"], "discovery_source_tv_show")


class _StartableFakeTaskManager(_FakeTaskManager):
    def __init__(self):
        super().__init__()
        self.started = []

    def start(self, task_type, message, **kwargs):
        self.started.append((task_type, message))
        return True


class ClassifierUpgradeAutoReclassifyTests(_TempDbMixin, unittest.TestCase):
    def _insert_stale_row(self):
        mid = self._insert_media("local:stale-upgrade", "uncategorized", "classified")
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET file_name=?, parent_name=?, title=?, "
                "classification_method='legacy_import', classifier_version='d2-multicat-0', "
                "metadata_source='none' WHERE id=?",
                ("Battle.in.Heaven.2005.1080p.mkv", "Battle in Heaven 2005",
                 "Battle in Heaven", int(mid)),
            )
            conn.commit()
        return int(mid)

    def test_startup_records_marker_without_task_when_nothing_is_stale(self):
        fake = _StartableFakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", fake), \
                patch.object(library_workers.job_registry, "spawn") as spawn:
            started = library_workers.maybe_start_classifier_upgrade_reclassification()
        self.assertFalse(started)
        self.assertEqual(db.get_classifier_version_applied(), class_eng.CLASSIFIER_VERSION)
        self.assertEqual(fake.started, [])
        spawn.assert_not_called()

    def test_startup_skips_when_marker_matches_active_classifier(self):
        mid = self._insert_stale_row()
        db.mark_classifier_version_applied(class_eng.CLASSIFIER_VERSION)
        fake = _StartableFakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", fake), \
                patch.object(library_workers.job_registry, "spawn") as spawn:
            started = library_workers.maybe_start_classifier_upgrade_reclassification()
        self.assertFalse(started)
        self.assertEqual(fake.started, [])
        spawn.assert_not_called()
        row = db.get_media_item(mid) or {}
        self.assertEqual(row.get("classifier_version"), "d2-multicat-0")

    def test_startup_runs_one_auto_pass_and_writes_marker_after_success(self):
        mid = self._insert_stale_row()
        fake = _StartableFakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", fake), \
                patch.object(library_workers.job_registry, "spawn") as spawn:
            started = library_workers.maybe_start_classifier_upgrade_reclassification()
        self.assertTrue(started)
        self.assertEqual(len(fake.started), 1)
        self.assertEqual(fake.started[0][0], "naming_classification")
        spawn.assert_called_once()
        self.assertEqual(spawn.call_args.args[0], "classifier-upgrade-reclassify")
        self.assertIs(
            spawn.call_args.args[1],
            library_workers._classifier_upgrade_reclassify_worker,
        )
        # The marker is written by the worker only after the pass completes.
        self.assertEqual(db.get_classifier_version_applied(), "")
        with patch.object(library_workers, "TASK_MGR", fake):
            result = library_workers._classifier_upgrade_reclassify_worker()
        self.assertEqual(result["task"], "naming_classification")
        self.assertEqual(db.get_classifier_version_applied(), class_eng.CLASSIFIER_VERSION)
        row = db.get_media_item(mid) or {}
        self.assertEqual(row.get("classifier_version"), class_eng.CLASSIFIER_VERSION)
        self.assertFalse(
            row.get("content_category") == "uncategorized"
            and row.get("classification_status") == "classified"
        )
        self.assertIn("applied", fake.message)
        # Once the marker matches, later startups do nothing.
        fake2 = _StartableFakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", fake2), \
                patch.object(library_workers.job_registry, "spawn") as spawn2:
            again = library_workers.maybe_start_classifier_upgrade_reclassification()
        self.assertFalse(again)
        self.assertEqual(fake2.started, [])
        spawn2.assert_not_called()

    def test_cancelled_upgrade_pass_does_not_write_marker(self):
        mid = self._insert_stale_row()
        fake = _StartableFakeTaskManager()
        fake.cancelled = True
        with patch.object(library_workers, "TASK_MGR", fake):
            result = library_workers._classifier_upgrade_reclassify_worker()
        self.assertTrue(result.get("cancelled"))
        self.assertEqual(db.get_classifier_version_applied(), "")
        row = db.get_media_item(mid) or {}
        self.assertEqual(row.get("classifier_version"), "d2-multicat-0")

    def test_skipped_rows_leave_marker_for_next_startup_retry(self):
        self._insert_stale_row()
        fake = _StartableFakeTaskManager()
        partial = {"total": 1, "classified": 0, "review": 0, "skipped": 1}
        with patch.object(library_workers, "TASK_MGR", fake), \
                patch.object(library_workers, "_run_classification_pass", return_value=partial):
            result = library_workers._classifier_upgrade_reclassify_worker()
        self.assertIn("incomplete", result["summary"])
        self.assertEqual(db.get_classifier_version_applied(), "")

    def test_marker_survives_normal_settings_saves(self):
        db.mark_classifier_version_applied("v-test")
        db.save_settings({"classifier_version_applied": "", "ai_provider": "disabled"})
        self.assertEqual(db.get_classifier_version_applied(), "v-test")


if __name__ == "__main__":
    unittest.main()
