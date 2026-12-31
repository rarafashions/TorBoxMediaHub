"""Provider rate-limit handling: backoff, batch deferral, honest records."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import database_manager as db
import library_workers
import metadata_engine as meta


class _Resp:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {}

    def json(self):
        return self._payload


class _FakeTaskManager:
    def __init__(self):
        self.updates = []
        self.finished = []

    def update(self, **kwargs):
        self.updates.append(kwargs)

    def finish(self, message):
        self.finished.append(message)

    def cancellation_requested(self):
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

    def _insert_media(self, key, category, status="classified", source=""):
        mid = db.upsert_media_item({
            "unique_key": key,
            "source_type": "local",
            "file_name": f"{key.split(':')[-1]}.mkv",
            "title": key.split(":")[-1],
            "content_category": category,
            "metadata_source": source,
        })
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET classification_status=?, has_metadata=0 WHERE id=?",
                (status, mid),
            )
            conn.commit()
        return int(mid)

    def _metadata_events(self, media_id):
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT status, message, source FROM media_process_events "
                "WHERE media_id=? AND stage='metadata' ORDER BY id",
                (int(media_id),),
            ).fetchall()
        return [dict(r) for r in rows]


class RateGateBackoffTests(unittest.TestCase):
    def setUp(self):
        meta._tpdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)

    def test_repeated_429_without_retry_after_backs_off_and_success_resets(self):
        gate = meta._tpdb_rate_gate
        responses = [_Resp(429), _Resp(429), _Resp(429), _Resp(200, {"data": []}), _Resp(429)]
        with patch.object(meta.HTTP_SESSION, "get", side_effect=responses) as fetch:
            retry_values = []
            for _ in range(3):
                diag = []
                self.assertIsNone(gate.get("https://api.theporndb.net/scenes", diag, "theporndb"))
                retry_values.append(diag[-1]["retry_after_seconds"])
                gate.until = 0.0
            self.assertEqual(retry_values, [60, 120, 240])

            self.assertIsNotNone(gate.get("https://api.theporndb.net/scenes", [], "theporndb"))
            gate.until = 0.0
            diag = []
            self.assertIsNone(gate.get("https://api.theporndb.net/scenes", diag, "theporndb"))
        self.assertEqual(diag[-1]["retry_after_seconds"], 60)
        self.assertEqual(fetch.call_count, 5)

    def test_retry_after_header_is_honored_and_cooldown_skips_http(self):
        gate = meta._tpdb_rate_gate
        diagnostics = []
        with patch.object(
            meta.HTTP_SESSION, "get", return_value=_Resp(429, headers={"Retry-After": "45"})
        ) as fetch:
            self.assertIsNone(gate.get("https://api.theporndb.net/scenes", diagnostics, "theporndb"))
            self.assertEqual(diagnostics[-1]["retry_after_seconds"], 45)
            self.assertTrue(1 <= gate.remaining_seconds() <= 45)
            skipped = []
            self.assertIsNone(gate.get("https://api.theporndb.net/scenes", skipped, "theporndb"))
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(skipped[-1]["status"], "rate_limited")
        self.assertGreater(skipped[-1]["retry_after_seconds"], 0)
        gate.reset()
        self.assertEqual(gate.remaining_seconds(), 0)

    def test_provider_cooldown_only_predefers_english_adult_from_theporndb(self):
        gate = meta._tpdb_rate_gate
        gate.until = time.monotonic() + 30
        adult = {"content_category": "english_adult", "metadata_source": "adult_scene_parser"}
        cooldown = meta.provider_cooldown_for_item(adult)
        self.assertEqual(cooldown.get("provider"), "theporndb")
        self.assertTrue(1 <= int(cooldown.get("retry_after_seconds") or 0) <= 30)
        self.assertEqual(meta.provider_cooldown_for_item({"content_category": "general_movie"}), {})
        self.assertEqual(meta.provider_cooldown_for_item({"content_category": "jav"}), {})
        self.assertEqual(
            meta.provider_cooldown_for_item({
                "content_category": "english_adult",
                "metadata_source": "unmatched_adult_fallback",
            }),
            {},
        )
        gate.reset()
        self.assertEqual(meta.provider_cooldown_for_item(adult), {})


class TmdbCooldownHonestyTests(unittest.TestCase):
    def setUp(self):
        meta._tmdb_rate_gate.reset()
        self.addCleanup(meta._tmdb_rate_gate.reset)

    def test_rate_limit_status_is_a_hard_failure_not_a_no_match(self):
        failure = meta._provider_hard_failure(
            [{"provider": "tmdb", "status": "rate_limited", "http_status": 429}]
        )
        self.assertEqual(failure, {"status": "rate_limited", "http_status": 429})

    def test_tmdb_cooldown_is_provider_unavailable_not_not_found(self):
        meta._tmdb_rate_gate.until = time.monotonic() + 30
        item = {
            "unique_key": "tmdb-cooldown",
            "file_name": "Fixture Film 2025 1080p.mkv",
            "content_category": "general_movie",
            "classification_status": "classified",
        }
        poster = {"local_poster_path": None, "poster_status": "missing", "poster_error": "No URL"}
        with patch.object(meta, "download_poster_image_result", return_value=poster), \
                patch.object(meta.HTTP_SESSION, "get") as fetch:
            result = meta.enrich_media_item(item, {"tmdb_api_key": "key"})
        self.assertEqual(result["content_category"], "general_movie")
        self.assertEqual(int(result["is_adult"]), 0)
        self.assertEqual(result["metadata_source"], "tmdb_unavailable")
        self.assertEqual(result["_lookup"]["status"], "provider_unavailable")
        fetch.assert_not_called()


class EnrichBatchDeferralTests(_TempDbMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        meta._tpdb_rate_gate.reset()
        meta._tmdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)
        self.addCleanup(meta._tmdb_rate_gate.reset)

    def test_active_cooldown_predefers_adult_items_but_processes_other_categories(self):
        adult_one = self._insert_media(
            "local:adult-one", "english_adult", source="adult_scene_parser"
        )
        adult_two = self._insert_media(
            "local:adult-two", "english_adult", source="adult_scene_parser"
        )
        indo = self._insert_media("local:indo", "indo", source="indo_keyword_classifier")
        before = {mid: self._metadata_events(mid) for mid in (adult_one, adult_two)}
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        task = _FakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(
                    library_workers.db, "get_settings",
                    return_value={"tpdb_api_key": "test-key", "tmdb_api_key": "test-key"},
                ), \
                patch.object(
                    library_workers.meta_eng, "enrich_media_item",
                    wraps=meta.enrich_media_item,
                ) as enrich, \
                patch.object(meta.HTTP_SESSION, "get") as fetch:
            count = library_workers._enrich_ids_internal([adult_one, adult_two, indo])

        self.assertEqual(int(count), 1)
        self.assertEqual(count.stats["deferred"], 2)
        self.assertEqual(count.stats["providers"], ("theporndb",))
        self.assertGreaterEqual(count.stats["retry_after_seconds"], 1)
        # Only the Indo item entered enrichment; neither adult item touched HTTP.
        self.assertEqual(enrich.call_count, 1)
        self.assertEqual(enrich.call_args.args[0]["id"], indo)
        fetch.assert_not_called()
        for mid in (adult_one, adult_two):
            self.assertEqual(self._metadata_events(mid), before[mid])
        updates = [
            u for u in task.updates if "rate limit" in str(u.get("log_line") or "")
        ]
        self.assertEqual(len(updates), 1)
        self.assertIn("deferred", updates[0]["log_line"])
        with self.assertLogs(library_workers.logger.name, level="INFO") as logs:
            meta._tpdb_rate_gate.until = time.monotonic() + 10
            with patch.object(library_workers, "TASK_MGR", task), \
                    patch.object(library_workers.db, "get_settings", return_value={}):
                library_workers._enrich_ids_internal([adult_one, adult_two])
        self.assertTrue(any("deferring" in line for line in logs.output))

    def test_shared_429_defers_all_adult_items_without_failed_events(self):
        ids = [
            self._insert_media(
                f"local:scene-{index}", "english_adult", source="adult_scene_parser"
            )
            for index in range(3)
        ]
        before = {mid: self._metadata_events(mid) for mid in ids}
        task = _FakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(
                    library_workers.db, "get_settings",
                    return_value={"tpdb_api_key": "test-key"},
                ), \
                patch.object(meta, "_fetch_tpdb_graphql_metadata", return_value=None), \
                patch.object(
                    meta.HTTP_SESSION, "get",
                    return_value=_Resp(429, headers={"Retry-After": "30"}),
                ) as fetch, \
                self.assertLogs(library_workers.logger.name, level="INFO") as logs:
            count = library_workers._enrich_ids_internal(ids)

        self.assertEqual(int(count), 0)
        self.assertEqual(count.stats["deferred"], 3)
        self.assertEqual(count.stats["retry_after_seconds"], 30)
        self.assertEqual(fetch.call_count, 1)
        for mid in ids:
            self.assertEqual(self._metadata_events(mid), before[mid])
        self.assertTrue(any("rate limited by theporndb" in line for line in logs.output))
        self.assertTrue(any("deferred 3/3" in line for line in logs.output))

    def test_throttled_lookup_result_is_deferred_without_saving_placeholder(self):
        ids = [
            self._insert_media(f"local:jav-{index}", "jav", source="jav_code_parser")
            for index in range(2)
        ]
        before = {mid: self._metadata_events(mid) for mid in ids}

        def throttled(item, settings, preserve_category=True):
            return {
                "title": item["title"],
                "content_category": item["content_category"],
                "metadata_source": "jav_code_parser",
                "has_metadata": 0,
                "_lookup": {
                    "provider": "javdatabase+theporndb_jav",
                    "status": "provider_unavailable",
                    "diagnostics": [{
                        "provider": "theporndb_jav",
                        "status": "rate_limited",
                        "http_status": 429,
                        "retry_after_seconds": 45,
                    }],
                },
            }

        task = _FakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers.db, "get_settings", return_value={}), \
                patch.object(library_workers.meta_eng, "enrich_media_item", side_effect=throttled) as enrich, \
                patch.object(library_workers.db, "upsert_media_item") as save:
            count = library_workers._enrich_ids_internal(ids)

        self.assertEqual(int(count), 0)
        self.assertEqual(count.stats["deferred"], 2)
        self.assertEqual(count.stats["retry_after_seconds"], 45)
        self.assertEqual(enrich.call_count, 2)
        save.assert_not_called()
        for mid in ids:
            self.assertEqual(self._metadata_events(mid), before[mid])

    def test_batch_worker_summary_reports_deferred_and_retry_after(self):
        task = _FakeTaskManager()
        count = library_workers._EnrichCount(1, {
            "deferred": 2,
            "retry_after_seconds": 30,
            "providers": ("theporndb",),
        })
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal", return_value=count):
            result = library_workers._batch_enrich_worker(force=False, media_ids=[1, 2, 3])
        self.assertEqual(result["deferred"], 2)
        self.assertEqual(result["retry_after_seconds"], 30)
        self.assertIn("2 deferred", result["summary"])
        self.assertIn("theporndb", result["summary"])
        self.assertIn("30 seconds", result["summary"])
        self.assertEqual(task.finished[-1], result["summary"])

    def test_inventory_follow_on_summary_reports_deferred_items(self):
        mid = self._insert_media("local:first-run", "general_movie")
        task = _FakeTaskManager()
        count = library_workers._EnrichCount(0, {
            "deferred": 1,
            "retry_after_seconds": 45,
            "providers": ("theporndb",),
        })
        subtitles = {"processed": 1, "downloaded": 0, "cancelled": False, "summary": "ok"}
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal", return_value=count), \
                patch.object(library_workers, "_execute_subtitle_batch", return_value=subtitles):
            result = library_workers._inventory_post_enrichment([mid])
        self.assertEqual(result["enrich_deferred"], 1)
        self.assertEqual(result["enrich_retry_after_seconds"], 45)
        self.assertIn("1 deferred for provider rate limit (retry after 45s)", result["summary"])
        self.assertIn("next inventory", result["summary"])
        # Deferred first-run bootstrap is incomplete: no marker, queued for retry.
        self.assertFalse(result["completed"])
        self.assertFalse(db.is_first_run_library_bootstrap_completed())
        self.assertIn(mid, db.get_inventory_followup_pending_ids())

        retry_count = library_workers._EnrichCount(1, {"enriched": 1})
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal", return_value=retry_count), \
                patch.object(library_workers, "_execute_subtitle_batch", return_value=subtitles):
            retry = library_workers._inventory_post_enrichment([])
        self.assertTrue(retry["first_run"])
        self.assertTrue(retry["completed"])
        self.assertTrue(db.is_first_run_library_bootstrap_completed())
        self.assertEqual(db.get_inventory_followup_pending_ids(), [])

    def test_later_follow_on_defers_new_video_and_retries_from_pending_queue(self):
        db.mark_first_run_library_bootstrap_completed()
        mid = self._insert_media("local:new-deferred", "general_movie")
        task = _FakeTaskManager()
        subtitles = {"processed": 1, "downloaded": 0, "cancelled": False, "summary": "ok"}
        deferred = library_workers._EnrichCount(0, {
            "deferred": 1,
            "retry_after_seconds": 60,
            "providers": ("theporndb",),
        })
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal", return_value=deferred), \
                patch.object(library_workers, "_execute_subtitle_batch", return_value=subtitles):
            first = library_workers._inventory_post_enrichment([mid])
        self.assertFalse(first["completed"])
        self.assertEqual(first["enrich_deferred"], 1)
        self.assertIn(mid, db.get_inventory_followup_pending_ids())
        self.assertIn("next inventory", first["summary"])

        calls = []

        def retry_enrich(ids, force=False):
            calls.append(list(ids))
            return library_workers._EnrichCount(len(ids), {"enriched": len(ids)})

        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal", side_effect=retry_enrich), \
                patch.object(library_workers, "_execute_subtitle_batch", return_value=subtitles):
            second = library_workers._inventory_post_enrichment([])
        self.assertTrue(second["completed"])
        self.assertEqual(calls, [[mid]])
        self.assertEqual(db.get_inventory_followup_pending_ids(), [])
        self.assertIn("New videos", second["summary"])


if __name__ == "__main__":
    unittest.main()
