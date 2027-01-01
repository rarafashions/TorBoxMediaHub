"""StashDB stash-box provider: mapping, circuit, and primary order before ThePornDB."""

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

    def test_stashdb_tried_before_tpdb(self):
        stash = _scene()
        calls = []

        def fake_sd(*a, **k):
            calls.append("stashdb")
            return {
                "title": stash["title"], "series_title": stash["title"],
                "content_category": "english_adult", "has_metadata": 1,
                "metadata_source": "stashdb", "poster_url": stash["images"][0]["url"],
                "_lookup": {"provider": "stashdb", "status": "metadata_found", "diagnostics": []},
            }

        def fake_tpdb(*a, **k):
            calls.append("theporndb")
            return None

        with patch.object(meta, "_fetch_stashdb_metadata", side_effect=fake_sd) as sd, \
                patch.object(meta, "_fetch_tpdb_metadata", side_effect=fake_tpdb) as tpdb, \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        self.assertEqual(calls, ["stashdb"])
        sd.assert_called_once()
        tpdb.assert_not_called()
        self.assertEqual(result["metadata_source"], "stashdb")
        self.assertEqual(result["has_metadata"], 1)

    def test_tpdb_fallback_after_stashdb_no_match(self):
        calls = []
        tpdb_meta = {
            "title": "TPDB Scene", "series_title": "TPDB Scene",
            "content_category": "english_adult", "has_metadata": 1,
            "metadata_source": "theporndb", "poster_url": "https://cdn.example/tpdb.jpg",
            "_lookup": {"provider": "theporndb", "status": "metadata_found", "diagnostics": []},
        }

        def fake_sd(*a, **k):
            calls.append("stashdb")
            return None

        def fake_tpdb(*a, **k):
            calls.append("theporndb")
            return dict(tpdb_meta)

        with patch.object(meta, "_fetch_stashdb_metadata", side_effect=fake_sd) as sd, \
                patch.object(meta, "_fetch_tpdb_metadata", side_effect=fake_tpdb) as tpdb, \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        self.assertEqual(calls, ["stashdb", "theporndb"])
        sd.assert_called_once()
        tpdb.assert_called_once()
        self.assertEqual(result["metadata_source"], "theporndb")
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
            {"provider": "stashdb", "status": "rate_limited", "http_status": 429},
            {"provider": "theporndb", "status": "rate_limited", "http_status": 429},
        ]
        def fake_sd(*a, **k):
            k["diagnostics"].extend(diags[:1]); return None
        def fake_tpdb(*a, **k):
            k["diagnostics"].extend(diags[1:]); return None
        with patch.object(meta, "_fetch_tpdb_metadata", side_effect=fake_tpdb), \
                patch.object(meta, "_fetch_stashdb_metadata", side_effect=fake_sd), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        self.assertEqual(result["_lookup"]["status"], "provider_unavailable")
        self.assertEqual(result["_lookup"]["provider"], "stashdb+theporndb")
        self.assertIn("StashDB and ThePornDB", result["_lookup"]["message"])

    def test_no_match_attribution_lists_both_providers(self):
        def fake_sd(*a, **k):
            k["diagnostics"].extend([
                {"provider": "stashdb", "endpoint": "graphql", "status": "no_results"}
            ])
            return None
        def fake_tpdb(*a, **k):
            k["diagnostics"].extend([
                {"provider": "theporndb", "endpoint": "graphql", "status": "no_results"}
            ])
            return None
        with patch.object(meta, "_fetch_tpdb_metadata", side_effect=fake_tpdb), \
                patch.object(meta, "_fetch_stashdb_metadata", side_effect=fake_sd), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        lookup = result["_lookup"]
        self.assertEqual(lookup["status"], "not_found")
        self.assertEqual(lookup["provider"], "stashdb+theporndb")
        self.assertIn("StashDB and ThePornDB", lookup["message"])

    def test_no_match_with_only_stashdb_key_names_stashdb(self):
        with patch.object(meta, "_fetch_tpdb_metadata", return_value=None) as tpdb, \
                patch.object(meta, "_fetch_stashdb_metadata", return_value=None), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(self._item(), {"stashdb_api_key": "sd-key"})
        lookup = result["_lookup"]
        tpdb.assert_not_called()
        self.assertEqual(lookup["status"], "not_found")
        self.assertEqual(lookup["provider"], "stashdb")
        self.assertEqual(lookup["message"], "StashDB found no matching metadata.")

    def test_cover_resolution_tries_stashdb_first(self):
        item = {"title": "College Rules S4E3", "category": "english_adult", "site": "College Rules"}
        stash_cover = {"title": "x", "metadata_source": "stashdb",
                       "poster_url": "https://cdn.stashdb.org/cover.jpg"}
        with patch.object(meta, "_fetch_tpdb_metadata", return_value=None) as tpdb, \
                patch.object(meta, "_fetch_stashdb_metadata", return_value=stash_cover) as sd, \
                patch.object(meta, "_poster_url_is_public", return_value=(True, "")), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": "p.jpg", "poster_status": "found", "poster_error": None}):
            result = meta.resolve_cover_url(item, {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        sd.assert_called_once()
        tpdb.assert_not_called()
        self.assertEqual(result["url"], "https://cdn.stashdb.org/cover.jpg")

    def test_cover_resolution_falls_back_to_tpdb(self):
        item = {"title": "College Rules S4E3", "category": "english_adult", "site": "College Rules"}
        tpdb_cover = {"title": "x", "metadata_source": "theporndb",
                      "poster_url": "https://cdn.theporndb.net/cover.jpg"}
        with patch.object(meta, "_fetch_stashdb_metadata", return_value=None) as sd, \
                patch.object(meta, "_fetch_tpdb_metadata", return_value=tpdb_cover) as tpdb, \
                patch.object(meta, "_poster_url_is_public", return_value=(True, "")), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": "p.jpg", "poster_status": "found", "poster_error": None}):
            result = meta.resolve_cover_url(item, {"tpdb_api_key": "k", "stashdb_api_key": "sd-key"})
        sd.assert_called_once()
        tpdb.assert_called_once()
        self.assertEqual(result["url"], "https://cdn.theporndb.net/cover.jpg")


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
    """StashDB is primary; either ready configured provider avoids pre-deferral."""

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

    def test_stashdb_cooling_without_tpdb_key_defers(self):
        meta._stashdb_rate_gate.until = time.monotonic() + 30
        result = meta.provider_cooldown_for_item(self._adult(), {"stashdb_api_key": "sd"})
        self.assertEqual(result["provider"], "stashdb")
        self.assertTrue(1 <= int(result["retry_after_seconds"]) <= 30)
        self.assertFalse(meta.adult_fallback_available({"stashdb_api_key": "sd"}))

    def test_stashdb_cooling_with_ready_tpdb_proceeds(self):
        meta._stashdb_rate_gate.until = time.monotonic() + 30
        settings = {"stashdb_api_key": "sd", "tpdb_api_key": "k"}
        self.assertEqual(meta.provider_cooldown_for_item(self._adult(), settings), {})
        self.assertTrue(meta.adult_fallback_available(settings))

    def test_both_cooling_with_cooling_stashdb_defers_to_sooner_provider(self):
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        meta._stashdb_rate_gate.until = time.monotonic() + 20
        result = meta.provider_cooldown_for_item(self._adult(), {"stashdb_api_key": "sd"})
        self.assertEqual(result["provider"], "stashdb")
        self.assertTrue(1 <= int(result["retry_after_seconds"]) <= 20)
        self.assertFalse(meta.adult_fallback_available({"stashdb_api_key": "sd"}))

    def test_both_cooling_reports_sooner_configured_tpdb(self):
        meta._stashdb_rate_gate.until = time.monotonic() + 40
        meta._tpdb_rate_gate.until = time.monotonic() + 15
        settings = {"stashdb_api_key": "sd", "tpdb_api_key": "k"}
        result = meta.provider_cooldown_for_item(self._adult(), settings)
        self.assertEqual(result["provider"], "theporndb")
        self.assertTrue(1 <= int(result["retry_after_seconds"]) <= 15)

    def test_stale_stashdb_circuit_without_key_is_ignored(self):
        meta._stashdb_rate_gate.until = time.monotonic() + 50
        meta._tpdb_rate_gate.until = time.monotonic() + 20
        result = meta.provider_cooldown_for_item(self._adult(), {"tpdb_api_key": "k"})
        self.assertEqual(result["provider"], "theporndb")
        self.assertTrue(1 <= int(result["retry_after_seconds"]) <= 20)

    def test_ready_wait_uses_sooner_configured_provider(self):
        settings = {"stashdb_api_key": "sd", "tpdb_api_key": "k"}
        self.assertEqual(meta.adult_provider_ready_wait_seconds(settings), 0)
        meta._stashdb_rate_gate.until = time.monotonic() + 40
        self.assertEqual(meta.adult_provider_ready_wait_seconds(settings), 0)
        meta._tpdb_rate_gate.until = time.monotonic() + 15
        wait = meta.adult_provider_ready_wait_seconds(settings)
        self.assertTrue(1 <= wait <= 15)
        stash_only = meta.adult_provider_ready_wait_seconds({"stashdb_api_key": "sd"})
        self.assertTrue(1 <= stash_only <= 40)

    def test_unmatched_adult_fallback_source_never_predefers(self):
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        meta._stashdb_rate_gate.until = time.monotonic() + 30
        item = {"content_category": "english_adult", "metadata_source": "unmatched_adult_fallback"}
        self.assertEqual(meta.provider_cooldown_for_item(item, {"stashdb_api_key": "sd"}), {})


class StashdbJavFallbackTests(unittest.TestCase):
    """JAV fallback: exact-code StashDB after JavDatabase, ThePornDB JAV retained."""

    def setUp(self):
        meta._tpdb_rate_gate.reset()
        meta._stashdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)
        self.addCleanup(meta._stashdb_rate_gate.reset)

    def test_exact_code_token_guard(self):
        self.assertTrue(meta._jav_code_in_title("MIMK-267", "MIMK-267 The Real Title"))
        self.assertTrue(meta._jav_code_in_title("MIMK-267", "mimk 267 The Real Title"))
        self.assertTrue(meta._jav_code_in_title("081326-001", "081326-001 Beautiful Jeans"))
        self.assertFalse(meta._jav_code_in_title("MIMK-267", "MIRD-267 Other Scene"))
        self.assertFalse(meta._jav_code_in_title("SDMM-233", "SDMM-123 Other Scene"))
        self.assertFalse(meta._jav_code_in_title("MIMK-267", "MIMK-2671 Longer Code"))

    def test_rejects_near_code_rows_as_low_confidence(self):
        diag = []
        rows = [
            _scene(title="MIRD-267 Wrong Scene"),
            _scene(title="MIMK-276 Other Code"),
        ]
        with patch.object(meta.HTTP_SESSION, "post", return_value=_ok(rows)) as p:
            result = meta._fetch_stashdb_jav_metadata("MIMK-267", "key", diagnostics=diag)
        self.assertIsNone(result)
        self.assertEqual(p.call_count, 1)
        body = p.call_args.kwargs["json"]
        self.assertEqual(body["variables"], {"term": "MIMK-267"})
        self.assertTrue(any(
            d.get("provider") == "stashdb"
            and d.get("scope") == "jav"
            and d.get("status") == "low_confidence"
            for d in diag
        ), diag)

    def test_maps_exact_code_scene_and_strips_code_prefix(self):
        diag = []
        scene = _scene(
            title="MIMK-267 The Real Title",
            studio="Moodyz",
            date="2024-06-01",
            duration=5400,
            images=[{"url": "https://cdn.stashdb.org/jav.jpg"}],
            tags=[{"name": "JAV"}, {"name": "Drama"}],
            performers=[{"performer": {"name": "Actor One"}}],
            details="JAV description.",
        )
        with patch.object(meta.HTTP_SESSION, "post", return_value=_ok([scene])):
            result = meta._fetch_stashdb_jav_metadata("MIMK-267", "key", diagnostics=diag)
        self.assertIsNotNone(result)
        self.assertEqual(result["code_id"], "MIMK-267")
        self.assertEqual(result["title"], "The Real Title")
        self.assertEqual(result["series_title"], "The Real Title")
        self.assertEqual(result["original_title"], "MIMK-267 The Real Title")
        self.assertEqual(result["year"], 2024)
        self.assertEqual(result["release_date"], "2024-06-01")
        self.assertEqual(result["runtime"], 90)
        self.assertEqual(result["studio"], "Moodyz")
        self.assertEqual(result["plot"], "JAV description.")
        self.assertEqual(result["poster_url"], "https://cdn.stashdb.org/jav.jpg")
        self.assertEqual(result["actresses"], ["Actor One"])
        self.assertEqual(result["genres"], ["JAV", "Drama"])
        self.assertEqual(result["metadata_source"], "stashdb")
        self.assertEqual(result["content_category"], "jav")
        self.assertTrue(any(
            d.get("provider") == "stashdb"
            and d.get("scope") == "jav"
            and d.get("status") == "matched"
            for d in diag
        ), diag)

    def test_missing_key_skips_without_http(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post") as p:
            self.assertIsNone(meta._fetch_stashdb_jav_metadata("MIMK-267", "", diagnostics=diag))
        p.assert_not_called()
        self.assertTrue(any(d.get("status") == "skipped" for d in diag))

    def test_no_results_diagnostic(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_ok([])):
            self.assertIsNone(meta._fetch_stashdb_jav_metadata("MIMK-267", "key", diagnostics=diag))
        self.assertTrue(any(d.get("status") == "no_results" for d in diag))

    class _MissingPage:
        status_code = 404
        text = ""

    def test_jav_ladder_uses_stashdb_after_javdatabase_and_before_tpdb(self):
        stash_meta = {
            "code_id": "MIMK-267", "title": "Stash Scene", "series_title": "Stash Scene",
            "content_category": "jav", "is_adult": 1, "has_metadata": 1,
            "metadata_source": "stashdb", "poster_url": "https://cdn.stashdb.org/jav.jpg",
            "_lookup": {"provider": "stashdb", "status": "metadata_found", "diagnostics": []},
        }
        calls = []

        def fake_stash(*a, **k):
            calls.append("stashdb")
            return dict(stash_meta)

        def fake_tpdb(*a, **k):
            calls.append("theporndb_jav")
            return None

        with patch("javword_catalog_service.get_local_jav_metadata", return_value=None), \
                patch("javword_catalog_service.fetch_and_cache_javword_movie", return_value=None), \
                patch.object(meta.HTTP_SESSION, "get", return_value=self._MissingPage()), \
                patch.object(meta, "_fetch_stashdb_jav_metadata", side_effect=fake_stash) as sd, \
                patch.object(meta, "_fetch_tpdb_jav_metadata", side_effect=fake_tpdb) as tpdb:
            result = meta._fetch_jav_metadata(
                "MIMK-267", "tpdb-key", stashdb_api_key="sd-key"
            )
        self.assertEqual(calls, ["stashdb"])
        sd.assert_called_once()
        tpdb.assert_not_called()
        self.assertEqual(result["metadata_source"], "stashdb")
        self.assertEqual(result["title"], "Stash Scene")

    def test_jav_ladder_falls_back_to_tpdb_when_stashdb_has_no_exact_code(self):
        tpdb_meta = {
            "code_id": "MIMK-267", "title": "TPDB JAV Scene", "series_title": "TPDB JAV Scene",
            "content_category": "jav", "is_adult": 1, "has_metadata": 1,
            "metadata_source": "theporndb_jav", "poster_url": "https://cdn.tpdb.example/jav.jpg",
            "_lookup": {"provider": "theporndb_jav", "status": "metadata_found", "diagnostics": []},
        }
        calls = []

        def fake_stash(*a, **k):
            calls.append("stashdb")
            return None

        def fake_tpdb(*a, **k):
            calls.append("theporndb_jav")
            return dict(tpdb_meta)

        with patch("javword_catalog_service.get_local_jav_metadata", return_value=None), \
                patch("javword_catalog_service.fetch_and_cache_javword_movie", return_value=None), \
                patch.object(meta.HTTP_SESSION, "get", return_value=self._MissingPage()), \
                patch.object(meta, "_fetch_stashdb_jav_metadata", side_effect=fake_stash), \
                patch.object(meta, "_fetch_tpdb_jav_metadata", side_effect=fake_tpdb):
            result = meta._fetch_jav_metadata(
                "MIMK-267", "tpdb-key", stashdb_api_key="sd-key"
            )
        self.assertEqual(calls, ["stashdb", "theporndb_jav"])
        self.assertEqual(result["metadata_source"], "theporndb_jav")

    def test_jav_placeholder_lists_configured_providers(self):
        with patch("javword_catalog_service.get_local_jav_metadata", return_value=None), \
                patch("javword_catalog_service.fetch_and_cache_javword_movie", return_value=None), \
                patch.object(meta.HTTP_SESSION, "get", return_value=self._MissingPage()), \
                patch.object(meta, "_fetch_stashdb_jav_metadata", return_value=None), \
                patch.object(meta, "_fetch_tpdb_jav_metadata", return_value=None):
            result = meta._fetch_jav_metadata(
                "MIMK-267", "tpdb-key", stashdb_api_key="sd-key"
            )
        self.assertEqual(result["metadata_source"], "jav_code_parser")
        self.assertEqual(result["_lookup"]["status"], "not_found")
        self.assertEqual(
            result["_lookup"]["provider"],
            "javdatabase+stashdb+theporndb_jav",
        )

    def test_cover_resolution_tries_stashdb_before_tpdb_for_jav(self):
        item = {"title": "MIMK-267", "category": "jav", "jav_code": "MIMK-267"}
        stash_cover = {
            "metadata_source": "stashdb",
            "poster_url": "https://cdn.stashdb.org/jav.jpg",
        }
        with patch.object(meta, "_fetch_stashdb_jav_metadata", return_value=stash_cover) as sd, \
                patch.object(meta, "_fetch_tpdb_jav_metadata") as tpdb, \
                patch.object(meta, "_poster_url_is_public", return_value=(True, "")), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": "p.jpg", "poster_status": "found", "poster_error": None}):
            result = meta.resolve_cover_url(item, {"stashdb_api_key": "sd", "tpdb_api_key": "k"})
        sd.assert_called_once()
        tpdb.assert_not_called()
        self.assertEqual(result["url"], "https://cdn.stashdb.org/jav.jpg")

    def test_cover_resolution_falls_back_to_tpdb_for_jav(self):
        item = {"title": "MIMK-267", "category": "jav", "jav_code": "MIMK-267"}
        tpdb_cover = {
            "metadata_source": "theporndb_jav",
            "poster_url": "https://cdn.tpdb.example/jav.jpg",
        }
        with patch.object(meta, "_fetch_stashdb_jav_metadata", return_value=None) as sd, \
                patch.object(meta, "_fetch_tpdb_jav_metadata", return_value=tpdb_cover) as tpdb, \
                patch.object(meta, "_poster_url_is_public", return_value=(True, "")), \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": "p.jpg", "poster_status": "found", "poster_error": None}):
            result = meta.resolve_cover_url(item, {"stashdb_api_key": "sd", "tpdb_api_key": "k"})
        sd.assert_called_once()
        tpdb.assert_called_once()
        self.assertEqual(result["url"], "https://cdn.tpdb.example/jav.jpg")

    def test_enrich_jav_poster_rescue_prefers_stashdb_exact_code(self):
        jdb = {
            "title": "JAVDB title", "series_title": "JAVDB title",
            "content_category": "jav", "is_adult": 1, "has_metadata": 1,
            "metadata_source": "javdatabase", "poster_url": "https://jdb.example/dead.jpg",
        }
        stash = {
            "title": "Stash title", "series_title": "Stash title",
            "content_category": "jav", "is_adult": 1, "has_metadata": 1,
            "metadata_source": "stashdb", "poster_url": "https://cdn.stashdb.org/jav.jpg",
        }
        item = {
            "unique_key": "jav-mimk-267", "file_name": "MIMK-267 The Real Title.mp4",
            "parent_name": "MIMK-267 The Real Title", "code_id": "MIMK-267",
            "content_category": "jav", "runtime": 90,
        }
        with patch.object(meta, "_fetch_jav_metadata", return_value=dict(jdb)), \
                patch.object(meta, "_fetch_stashdb_jav_metadata", return_value=dict(stash)) as sd, \
                patch.object(meta, "_fetch_tpdb_jav_metadata") as tpdb, \
                patch.object(meta, "download_poster_image_result", side_effect=[
                    {"local_poster_path": None, "poster_status": "unreachable", "poster_error": "dead"},
                    {"local_poster_path": "stash.jpg", "poster_status": "found", "poster_error": None},
                ]):
            result = meta.enrich_media_item(
                item, {"stashdb_api_key": "sd", "tpdb_api_key": "k"}
            )
        sd.assert_called_once()
        tpdb.assert_not_called()
        self.assertEqual(result["metadata_source"], "stashdb")
        self.assertEqual(result["poster_status"], "found")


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
            any("not_found via stashdb+theporndb" in line for line in task_logs),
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

    def test_wait_respects_stashdb_cooldown_without_tpdb_key(self):
        for index in range(30):
            self._insert_pending(f"passthru:{index}")
        meta._stashdb_rate_gate.until = time.monotonic() + 400
        sleeps = []
        with patch.object(library_workers, "TASK_MGR", _FakeTaskManager()), \
                patch.object(library_workers.db, "get_settings",
                             return_value={"stashdb_api_key": "sd"}), \
                patch.object(library_workers, "_enrich_ids_internal",
                             return_value=library_workers._EnrichCount(20)), \
                patch.object(library_workers, "_sleep_interruptible",
                             side_effect=lambda s: sleeps.append(s) or True):
            library_workers._gradual_reenrich_worker(chunk_size=20, pause_seconds=45)
        self.assertGreaterEqual(sleeps[0], 400)

    def test_wait_uses_pause_when_stashdb_cools_but_tpdb_fallback_ready(self):
        for index in range(30):
            self._insert_pending(f"passthru:{index}")
        meta._stashdb_rate_gate.until = time.monotonic() + 400
        sleeps = []
        with patch.object(library_workers, "TASK_MGR", _FakeTaskManager()), \
                patch.object(library_workers.db, "get_settings",
                             return_value={"stashdb_api_key": "sd", "tpdb_api_key": "k"}), \
                patch.object(library_workers, "_enrich_ids_internal",
                             return_value=library_workers._EnrichCount(20)), \
                patch.object(library_workers, "_sleep_interruptible",
                             side_effect=lambda s: sleeps.append(s) or True):
            library_workers._gradual_reenrich_worker(chunk_size=20, pause_seconds=45)
        self.assertEqual(sleeps, [45])


if __name__ == "__main__":
    unittest.main()
