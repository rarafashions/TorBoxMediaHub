"""StashDB stash-box provider: mapping, circuit, and fallback order after ThePornDB."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import database_manager as db
import library_workers
import metadata_engine as meta


class _Resp:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}

    def json(self):
        return self._payload


def _scene(title="College Rules Season 4 Episode 3", studio="College Rules",
           date="2024-03-10", duration=2400, images=None, tags=None, performers=None,
           details="StashDB description."):
    return {
        "id": "sd-1",
        "title": title,
        "details": details,
        "date": date,
        "release_date": date,
        "duration": duration,
        "studio": {"name": studio},
        "tags": tags if tags is not None else [{"name": "College"}, {"name": "Petite"}],
        "images": images if images is not None else [{"url": "https://cdn.stashdb.org/cover.jpg"}],
        "performers": performers if performers is not None else [{"performer": {"name": "Jane Doe"}}],
    }


def _ok(scenes):
    return _Resp(200, {"data": {"searchScenes": {"count": len(scenes), "scenes": scenes}}})


class StashdbQueryShapeTests(unittest.TestCase):
    """Regression: StashDB must be queried with searchScenes, not queryScenes.

    Live verification (2027-01-01) showed ``queryScenes(input:{title})`` returns
    0 rows for studio-name queries and ``parentStudio`` with a studio *name*
    raises a UUID SQL error, so the provider silently never matched.
    """

    def setUp(self):
        meta._clear_stashdb_response_cache()
        meta._tpdb_rate_gate.reset()
        meta._stashdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)
        self.addCleanup(meta._stashdb_rate_gate.reset)

    def test_uses_searchscenes_and_sends_no_parentstudio(self):
        with patch.object(meta.HTTP_SESSION, "post", return_value=_ok([_scene()])) as p:
            result = meta._fetch_stashdb_metadata(
                "College Rules Season 4 Episode 3", "key", studio_hint="College Rules",
            )
        self.assertIsNotNone(result)
        body = p.call_args.kwargs["json"]
        self.assertIn("searchScenes(", body["query"])
        self.assertNotIn("queryScenes", body["query"])
        self.assertNotIn("parentStudio", body["query"])
        self.assertNotIn("parentStudio", body["variables"])
        # clean_search_title strips episode/season tokens, as intended.
        self.assertEqual(body["variables"], {"term": "College Rules"})

    def test_graphql_error_shape_is_recorded(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_Resp(
                200, {"errors": [{"message": 'invalid input syntax for type uuid: "Brazzers"'}]})):
            self.assertIsNone(meta._fetch_stashdb_metadata("Any", "key", diagnostics=diag))
        hit = [d for d in diag if d.get("status") == "graphql_error"]
        self.assertTrue(hit)
        self.assertIn("uuid", hit[0]["error"])


class StashdbProviderTests(unittest.TestCase):
    def setUp(self):
        meta._clear_stashdb_response_cache()
        meta._tpdb_rate_gate.reset()
        meta._stashdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)
        self.addCleanup(meta._stashdb_rate_gate.reset)

    def test_match_maps_fields(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_ok([_scene()])) as p:
            result = meta._fetch_stashdb_metadata(
                "College Rules Season 4 Episode 3", "key", studio_hint="College Rules",
                diagnostics=diag,
            )
        self.assertEqual(p.call_count, 1)
        self.assertEqual(p.call_args.kwargs["headers"]["ApiKey"], "key")
        self.assertEqual(result["title"], "College Rules Season 4 Episode 3")
        self.assertEqual(result["original_title"], "")
        self.assertEqual(result["year"], 2024)
        self.assertEqual(result["release_date"], "2024-03-10")
        self.assertEqual(result["runtime"], 40)
        self.assertEqual(result["studio"], "College Rules")
        self.assertEqual(result["plot"], "StashDB description.")
        self.assertEqual(result["poster_url"], "https://cdn.stashdb.org/cover.jpg")
        self.assertEqual(result["actresses"], ["Jane Doe"])
        self.assertEqual(result["genres"], ["College", "Petite"])
        self.assertEqual(result["metadata_source"], "stashdb")
        self.assertEqual(result["content_category"], "english_adult")
        self.assertTrue(any(d.get("provider") == "stashdb" and d.get("status") == "matched" for d in diag))

    def test_identical_search_uses_local_response_cache(self):
        first_diag, second_diag = [], []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_ok([_scene()])) as post:
            first = meta._fetch_stashdb_metadata("College Rules S4E3", "key", diagnostics=first_diag)
            second = meta._fetch_stashdb_metadata("College Rules S4E3", "key", diagnostics=second_diag)
        self.assertIsNotNone(first)
        self.assertIsNotNone(second)
        self.assertEqual(post.call_count, 1)
        match = next(row for row in second_diag if row.get("status") == "matched")
        self.assertTrue(match["cache_hit"])

    def test_no_results_are_cached_briefly(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_ok([])) as post:
            self.assertIsNone(meta._fetch_stashdb_metadata("No Such Scene", "key", diagnostics=diag))
            cached_diag = []
            self.assertIsNone(meta._fetch_stashdb_metadata("No Such Scene", "key", diagnostics=cached_diag))
        self.assertEqual(post.call_count, 1)
        no_result = next(row for row in cached_diag if row.get("status") == "no_results")
        self.assertTrue(no_result["cache_hit"])

    def test_provider_errors_are_not_cached(self):
        with patch.object(meta.HTTP_SESSION, "post", side_effect=[
                _Resp(200, {"errors": [{"message": "temporary error"}]}),
                _ok([_scene()]),
        ]) as post:
            self.assertIsNone(meta._fetch_stashdb_metadata("College Rules S4E3", "key"))
            result = meta._fetch_stashdb_metadata("College Rules S4E3", "key")
        self.assertIsNotNone(result)
        self.assertEqual(post.call_count, 2)

    def test_stashdb_requests_are_spaced_by_configured_interval(self):
        gate = meta._TpdbRateGate(min_interval_seconds=1.5)
        clock_values = iter((100.0, 100.0, 100.4, 100.4, 101.5))
        with patch.object(meta.time, "monotonic", side_effect=lambda: next(clock_values)), \
                patch.object(meta.time, "sleep") as sleep, \
                patch.object(meta.HTTP_SESSION, "post", return_value=_Resp()) as post:
            gate.post("https://stashdb.org/graphql", [], "stashdb")
            gate.post("https://stashdb.org/graphql", [], "stashdb")
        self.assertEqual(post.call_count, 2)
        sleep.assert_called_once()
        self.assertAlmostEqual(sleep.call_args.args[0], 1.1)

    def test_missing_key_skips_without_http(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post") as p:
            result = meta._fetch_stashdb_metadata("Any Scene", "", diagnostics=diag)
        self.assertIsNone(result)
        p.assert_not_called()
        self.assertTrue(any(d.get("status") == "skipped" for d in diag))

    def test_low_confidence_returns_none(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_ok([_scene(title="Unrelated Movie", studio="Other")])):
            result = meta._fetch_stashdb_metadata("College Rules S4E3", "key", diagnostics=diag)
        self.assertIsNone(result)
        self.assertTrue(any(d.get("status") == "low_confidence" for d in diag))

    def test_graphql_error_and_http_error_diags(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_Resp(200, {"errors": [{"message": "bad"}]})):
            self.assertIsNone(meta._fetch_stashdb_metadata("Scene", "key", diagnostics=diag))
        self.assertTrue(any(d.get("status") == "graphql_error" for d in diag))
        with patch.object(meta.HTTP_SESSION, "post", return_value=_Resp(500)):
            self.assertIsNone(meta._fetch_stashdb_metadata("Scene", "key", diagnostics=diag))
        self.assertTrue(any(d.get("status") == "http_error" for d in diag))

    def test_429_opens_stashdb_circuit_only(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_Resp(429, headers={"Retry-After": "30"})):
            self.assertIsNone(meta._fetch_stashdb_metadata("Scene", "key", diagnostics=diag))
        self.assertGreater(meta._stashdb_rate_gate.remaining_seconds(), 0)
        self.assertEqual(meta._tpdb_rate_gate.remaining_seconds(), 0)
        # Second call never hits HTTP while the circuit is open.
        with patch.object(meta.HTTP_SESSION, "post") as p:
            self.assertIsNone(meta._fetch_stashdb_metadata("Scene", "key", diagnostics=diag))
        p.assert_not_called()

    def test_tpdb_circuit_does_not_block_stashdb(self):
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        with patch.object(meta.HTTP_SESSION, "post", return_value=_ok([_scene()])) as p:
            result = meta._fetch_stashdb_metadata("College Rules Season 4 Episode 3", "key")
        self.assertIsNotNone(result)
        self.assertEqual(p.call_count, 1)


class StashdbEnrichmentOrderTests(unittest.TestCase):
    def setUp(self):
        meta._clear_stashdb_response_cache()
        meta._tpdb_rate_gate.reset()
        meta._stashdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)
        self.addCleanup(meta._stashdb_rate_gate.reset)

    def _item(self):
        return {
            "unique_key": "ea-sd-1", "file_name": "College Rules S4E3.mkv",
            "normalized_title": "College Rules Season 4 Episode 3",
            "content_category": "english_adult", "is_adult": 1, "poster_is_manual": 0,
        }

    def test_stashdb_tried_after_tpdb_no_match(self):
        stash = _scene()
        with patch.object(meta, "_fetch_tpdb_metadata", return_value=None) as tpdb, \
                patch.object(meta, "_fetch_stashdb_metadata", return_value={
                    "title": stash["title"], "series_title": stash["title"],
                    "content_category": "english_adult", "has_metadata": 1,
                    "metadata_source": "stashdb", "poster_url": stash["images"][0]["url"],
                    "_lookup": {"provider": "stashdb", "status": "metadata_found", "diagnostics": []},
                }) as sd, \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        tpdb.assert_called_once()
        sd.assert_called_once()
        self.assertEqual(result["metadata_source"], "stashdb")
        self.assertEqual(result["has_metadata"], 1)

    def test_stashdb_skipped_without_key(self):
        with patch.object(meta, "_fetch_tpdb_metadata", return_value=None), \
                patch.object(meta, "_fetch_stashdb_metadata") as sd, \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"tpdb_api_key": "k"})
        sd.assert_not_called()
        self.assertEqual(result["metadata_source"], "adult_scene_parser")
        self.assertEqual(result["_lookup"]["status"], "not_found")

    def test_stashdb_rate_limit_marks_provider_unavailable(self):
        # Both providers failed with rate limits: honest provider_unavailable,
        # never a false no-match.
        diags = [
            {"provider": "theporndb", "status": "rate_limited", "http_status": 429},
            {"provider": "stashdb", "status": "rate_limited", "http_status": 429},
        ]
        def fake_tpdb(*a, **k):
            k["diagnostics"].extend(diags[:1]); return None
        def fake_sd(*a, **k):
            k["diagnostics"].extend(diags[1:]); return None
        with patch.object(meta, "_fetch_tpdb_metadata", side_effect=fake_tpdb), \
                patch.object(meta, "_fetch_stashdb_metadata", side_effect=fake_sd), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        self.assertEqual(result["_lookup"]["status"], "provider_unavailable")
        self.assertEqual(result["_lookup"]["provider"], "theporndb+stashdb")
        self.assertIn("ThePornDB and StashDB", result["_lookup"]["message"])

    def test_no_match_attribution_lists_both_providers(self):
        def fake_tpdb(*a, **k):
            k["diagnostics"].extend([
                {"provider": "theporndb", "endpoint": "graphql", "status": "no_results"}
            ])
            return None
        def fake_sd(*a, **k):
            k["diagnostics"].extend([
                {"provider": "stashdb", "endpoint": "graphql", "status": "no_results"}
            ])
            return None
        with patch.object(meta, "_fetch_tpdb_metadata", side_effect=fake_tpdb), \
                patch.object(meta, "_fetch_stashdb_metadata", side_effect=fake_sd), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        lookup = result["_lookup"]
        self.assertEqual(lookup["status"], "not_found")
        self.assertEqual(lookup["provider"], "theporndb+stashdb")
        self.assertIn("ThePornDB and StashDB", lookup["message"])

    def test_no_match_with_only_stashdb_key_names_stashdb(self):
        with patch.object(meta, "_fetch_tpdb_metadata", return_value=None), \
                patch.object(meta, "_fetch_stashdb_metadata", return_value=None), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"stashdb_api_key": "sd-key"})
        lookup = result["_lookup"]
        self.assertEqual(lookup["status"], "not_found")
        self.assertEqual(lookup["provider"], "stashdb")
        self.assertEqual(lookup["message"], "StashDB found no matching metadata.")

    def test_cover_resolution_falls_back_to_stashdb(self):
        item = {"title": "College Rules S4E3", "category": "english_adult", "site": "College Rules"}
        tpdb_no_cover = {"title": "x", "metadata_source": "theporndb", "poster_url": None}
        stash_cover = {"title": "x", "metadata_source": "stashdb",
                       "poster_url": "https://cdn.stashdb.org/cover.jpg"}
        with patch.object(meta, "_fetch_tpdb_metadata", return_value=tpdb_no_cover), \
                patch.object(meta, "_fetch_stashdb_metadata", return_value=stash_cover) as sd, \
                patch.object(meta, "_poster_url_is_public", return_value=(True, "")), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": "p.jpg", "poster_status": "found", "poster_error": None}):
            result = meta.resolve_cover_url(item, {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        sd.assert_called_once()
        self.assertEqual(result["url"], "https://cdn.stashdb.org/cover.jpg")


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

    def _insert_pending(self, key, category="english_adult"):
        return self._insert_media(key, category, source="adult_scene_parser")

    def _metadata_events(self, media_id):
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT status, message, source FROM media_process_events "
                "WHERE media_id=? AND stage='metadata' ORDER BY id",
                (media_id,),
            ).fetchall()
        return [tuple(r) for r in rows]


class StashdbCooldownPassthroughTests(unittest.TestCase):
    """TPDB cooling must not pre-defer when the StashDB fallback is ready."""

    def setUp(self):
        meta._clear_stashdb_response_cache()
        meta._tpdb_rate_gate.reset()
        meta._stashdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)
        self.addCleanup(meta._stashdb_rate_gate.reset)

    def _adult(self):
        return {"content_category": "english_adult", "metadata_source": "adult_scene_parser"}

    def test_tpdb_cooling_without_key_still_defers(self):
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        self.assertEqual(meta.provider_cooldown_for_item(self._adult(), {})["provider"], "theporndb")
        self.assertEqual(meta.provider_cooldown_for_item(self._adult())["provider"], "theporndb")

    def test_tpdb_cooling_with_ready_stashdb_proceeds(self):
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        self.assertEqual(meta.provider_cooldown_for_item(self._adult(), {"stashdb_api_key": "sd"}), {})
        self.assertTrue(meta.adult_fallback_available({"stashdb_api_key": "sd"}))

    def test_tpdb_cooling_with_cooling_stashdb_defers(self):
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        meta._stashdb_rate_gate.until = time.monotonic() + 20
        result = meta.provider_cooldown_for_item(self._adult(), {"stashdb_api_key": "sd"})
        self.assertEqual(result["provider"], "theporndb")
        self.assertFalse(meta.adult_fallback_available({"stashdb_api_key": "sd"}))

    def test_unmatched_adult_fallback_source_never_predefers(self):
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        item = {"content_category": "english_adult", "metadata_source": "unmatched_adult_fallback"}
        self.assertEqual(meta.provider_cooldown_for_item(item, {"stashdb_api_key": "sd"}), {})


class StashdbPassthroughEnrichmentTests(_TempDbMixin, unittest.TestCase):
    """End-to-end: TPDB cooling, StashDB answers or honestly defers."""

    def setUp(self):
        super().setUp()
        meta._clear_stashdb_response_cache()
        meta._tpdb_rate_gate.reset()
        meta._stashdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)
        self.addCleanup(meta._stashdb_rate_gate.reset)

    def _insert_adult(self, key, scene_title):
        mid = db.upsert_media_item({
            "unique_key": key,
            "source_type": "local",
            "file_name": scene_title.replace(" ", ".") + ".mkv",
            "title": scene_title,
            "normalized_title": scene_title,
            "content_category": "english_adult",
            "metadata_source": "adult_scene_parser",
        })
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET classification_status='classified', has_metadata=0 WHERE id=?",
                (mid,),
            )
            conn.commit()
        return int(mid)

    def test_tpdb_cooling_stashdb_match_saves_item(self):
        mid = self._insert_adult("local:passthrough-1", "College Rules Season 4 Episode 3")
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        task = _FakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers.db, "get_settings",
                             return_value={"tpdb_api_key": "k", "stashdb_api_key": "sd"}), \
                patch.object(meta.HTTP_SESSION, "post", return_value=_ok([_scene()])), \
                patch.object(meta.HTTP_SESSION, "get") as g, \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            count = library_workers._enrich_ids_internal([mid])
        g.assert_not_called()  # ThePornDB short-circuited by its own gate
        self.assertEqual(int(count), 1)
        self.assertEqual(count.stats["deferred"], 0)
        self.assertEqual(count.stats["sources"], {"stashdb": 1})
        item = db.get_media_item(mid)
        self.assertEqual(item["metadata_source"], "stashdb")
        self.assertEqual(item["has_metadata"], 1)

    def test_no_match_task_log_surfaces_stashdb_attempt(self):
        mid = self._insert_adult("local:tasklog-nomatch", "College Rules Season 4 Episode 3")
        task = _FakeTaskManager()
        def fake_tpdb(*a, **k):
            k["diagnostics"].extend([
                {"provider": "theporndb", "endpoint": "graphql", "status": "no_results"}
            ])
            return None
        def fake_sd(*a, **k):
            k["diagnostics"].extend([
                {"provider": "stashdb", "endpoint": "graphql", "status": "no_results"}
            ])
            return None
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers.db, "get_settings",
                             return_value={"tpdb_api_key": "k", "stashdb_api_key": "sd"}), \
                patch.object(meta, "_fetch_tpdb_metadata", side_effect=fake_tpdb), \
                patch.object(meta, "_fetch_stashdb_metadata", side_effect=fake_sd), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}), \
                self.assertLogs(library_workers.logger.name, level="INFO") as logs:
            count = library_workers._enrich_ids_internal([mid])
        self.assertEqual(int(count), 1)
        self.assertEqual(count.stats["sources"], {"adult_scene_parser": 1})
        task_logs = [str(u.get("log_line") or "") for u in task.updates]
        self.assertTrue(
            any("not_found via theporndb+stashdb" in line for line in task_logs),
            task_logs,
        )
        self.assertIn("stashdb:graphql:no_results", "\n".join(logs.output))

    def test_tpdb_cooling_stashdb_no_match_defers_without_failed_event(self):
        mid = self._insert_adult("local:passthrough-2", "College Rules Season 4 Episode 3")
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        before = self._metadata_events(mid)
        task = _FakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers.db, "get_settings",
                             return_value={"tpdb_api_key": "k", "stashdb_api_key": "sd"}), \
                patch.object(meta.HTTP_SESSION, "post", return_value=_ok([])), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            count = library_workers._enrich_ids_internal([mid])
        self.assertEqual(int(count), 0)
        self.assertEqual(count.stats["deferred"], 1)
        self.assertEqual(self._metadata_events(mid), before)  # no false failed record
        item = db.get_media_item(mid)
        self.assertEqual(item["has_metadata"], 0)

    def test_both_circuits_cooling_predefers_without_http(self):
        mid = self._insert_adult("local:passthrough-3", "College Rules Season 4 Episode 3")
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        meta._stashdb_rate_gate.until = time.monotonic() + 20
        task = _FakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers.db, "get_settings",
                             return_value={"tpdb_api_key": "k", "stashdb_api_key": "sd"}), \
                patch.object(meta.HTTP_SESSION, "post") as p, \
                patch.object(meta.HTTP_SESSION, "get") as g:
            count = library_workers._enrich_ids_internal([mid])
        p.assert_not_called()
        g.assert_not_called()
        self.assertEqual(count.stats["deferred"], 1)


class GradualReenrichPassthroughTests(_TempDbMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        meta._clear_stashdb_response_cache()
        meta._tpdb_rate_gate.reset()
        meta._stashdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)
        self.addCleanup(meta._stashdb_rate_gate.reset)

    def test_wait_uses_pause_only_when_stashdb_ready(self):
        for index in range(30):
            self._insert_pending(f"passthru:{index}")
        meta._tpdb_rate_gate.until = time.monotonic() + 400
        sleeps = []
        with patch.object(library_workers, "TASK_MGR", _FakeTaskManager()), \
                patch.object(library_workers.db, "get_settings", return_value={"stashdb_api_key": "sd"}), \
                patch.object(library_workers, "_enrich_ids_internal",
                             return_value=library_workers._EnrichCount(20)), \
                patch.object(library_workers, "_sleep_interruptible",
                             side_effect=lambda s: sleeps.append(s) or True):
            library_workers._gradual_reenrich_worker(chunk_size=20, pause_seconds=45)
        self.assertEqual(sleeps, [45])  # not 415: StashDB absorbs the load meanwhile

    def test_wait_respects_cooldown_without_fallback(self):
        for index in range(30):
            self._insert_pending(f"passthru:{index}")
        meta._tpdb_rate_gate.until = time.monotonic() + 400
        sleeps = []
        with patch.object(library_workers, "TASK_MGR", _FakeTaskManager()), \
                patch.object(library_workers.db, "get_settings", return_value={}), \
                patch.object(library_workers, "_enrich_ids_internal",
                             return_value=library_workers._EnrichCount(20)), \
                patch.object(library_workers, "_sleep_interruptible",
                             side_effect=lambda s: sleeps.append(s) or True):
            library_workers._gradual_reenrich_worker(chunk_size=20, pause_seconds=45)
        self.assertGreaterEqual(sleeps[0], 400)


if __name__ == "__main__":
    unittest.main()
