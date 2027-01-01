"""SUB-01/SUB-02: subtitle provider honesty, deferral, and retry backoff."""

import io
import os
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import app as tbh
import database_manager as db
import dual_subtitle_engine as dual_subs
import library_workers
import routes_media
import subtitle_engine as sub_eng
from task_state import BackgroundTaskManager


class _FakeTaskManager:
    def __init__(self):
        self.updates = []
        self.finished = []
        self.cancelled = False

    def update(self, **kwargs):
        self.updates.append(kwargs)

    def finish(self, message):
        self.finished.append(message)

    def cancellation_requested(self):
        return self.cancelled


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

    def _insert_media(self, key="local:sub-reliability"):
        mid = db.upsert_media_item({
            "unique_key": key,
            "source_type": "local",
            "file_name": "Movie.mkv",
            "title": "Movie",
            "content_category": "general_movie",
        })
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_items SET classification_status='classified', has_metadata=1 WHERE id=?",
                (mid,),
            )
            conn.commit()
        return int(mid)


class SubtitleProviderPropagationTests(unittest.TestCase):
    def setUp(self):
        sub_eng.reset_subtitle_provider_state()
        self.addCleanup(sub_eng.reset_subtitle_provider_state)

    def test_fetch_subtitle_for_language_propagates_provider_error(self):
        item = {
            "id": 1,
            "source_type": "remote",
            "content_category": "general_movie",
            "title": "Example",
        }
        diag = []
        with patch.object(
            sub_eng,
            "_search_external_subtitle",
            side_effect=sub_eng.SubtitleProviderError(
                "OpenSubtitles request limit reached (HTTP 429)."
            ),
        ):
            with self.assertRaises(sub_eng.SubtitleProviderError):
                sub_eng.fetch_subtitle_for_language(
                    item, "en", available_tracks=[], diagnostics=diag
                )
        self.assertIn("provider_error", diag)

    def test_external_search_raises_when_subtitledb_reports_provider_failure(self):
        def fake_subtitledb(query, dest, **kwargs):
            kwargs["diagnostics"].append("subtitledb_rate_limited")
            return None

        with patch.object(sub_eng, "_search_subtitledb", side_effect=fake_subtitledb), \
                patch.object(sub_eng, "_search_subdl_api", return_value=None):
            with self.assertRaises(sub_eng.SubtitleProviderError):
                sub_eng._search_external_subtitle(
                    "Example",
                    "fixture",
                    target_language="en",
                    item={"content_category": "general_movie"},
                    diagnostics=[],
                )

    def test_external_search_keeps_genuine_no_match_as_none(self):
        with patch.object(sub_eng, "_search_subtitledb", return_value=None), \
                patch.object(sub_eng, "_search_subdl_api", return_value=None):
            diag = []
            result = sub_eng._search_external_subtitle(
                "Example",
                "fixture",
                target_language="en",
                item={"content_category": "general_movie"},
                diagnostics=diag,
            )
        self.assertIsNone(result)
        self.assertIn("subtitledb_no_match", diag)

    def test_per_item_language_route_returns_503_and_records_failed_event(self):
        manager = BackgroundTaskManager()
        client = tbh.app.test_client()
        item = {
            "id": 1,
            "unique_key": "torbox:torrent:1:0",
            "file_name": "Movie.mkv",
            "title": "Movie",
            "source_type": "cloud",
            "content_category": "general_movie",
            "classification_status": "classified",
        }
        with patch.object(routes_media, "TASK_MGR", manager), \
                patch.object(routes_media.db, "get_media_item", return_value=dict(item)), \
                patch.object(routes_media.db, "get_media_subtitles", return_value=[]), \
                patch.object(routes_media, "_restore_roxxy_manifest_provenance", side_effect=lambda it: it), \
                patch.object(routes_media.db, "get_settings", return_value={"opensubtitles_api_key": "k"}), \
                patch.object(
                    routes_media.sub_eng,
                    "fetch_subtitle_for_language",
                    side_effect=sub_eng.SubtitleProviderError(
                        "OpenSubtitles request limit reached (HTTP 429)."
                    ),
                ), \
                patch.object(
                    routes_media.sub_eng,
                    "subtitle_provider_states",
                    return_value=[{"provider": "OpenSubtitles", "status": "cooling_down",
                                   "retry_after_seconds": 60}],
                ), \
                patch.object(routes_media.db, "record_media_process_event") as event:
            response = client.post("/api/media/1/subtitle/en")
        self.assertEqual(response.status_code, 503)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("OpenSubtitles", body["error"])
        self.assertTrue(body["providers"])
        event.assert_called_once()
        self.assertEqual(event.call_args.args[1:3], ("subtitle", "failed"))


class SubtitleBatchDeferralAndBackoffTests(_TempDbMixin, unittest.TestCase):
    def _run_batch(self, media_id, fetch_mock, provider_states=None):
        task = _FakeTaskManager()
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers.db, "get_settings", return_value={}), \
                patch.object(
                    library_workers.db,
                    "get_subtitle_preferences",
                    return_value={"indonesian_enabled": False},
                ), \
                patch.object(library_workers.dual_subs, "scan_item_subtitles", return_value=[]), \
                patch.object(library_workers.db, "get_subtitle_language_stats",
                             return_value={"ready": 0, "complete": 0}), \
                patch.object(library_workers.sub_eng, "fetch_subtitle_for_language", fetch_mock):
            if provider_states is not None:
                with patch.object(
                    library_workers.sub_eng, "subtitle_provider_states",
                    return_value=provider_states,
                ):
                    return library_workers._execute_subtitle_batch(media_ids=[media_id])
            return library_workers._execute_subtitle_batch(media_ids=[media_id])

    def test_batch_defers_provider_unavailable_items_without_marking_missing(self):
        mid = self._insert_media()
        fetch = unittest.mock.Mock(
            side_effect=sub_eng.SubtitleProviderError(
                "OpenSubtitles request limit reached (HTTP 429)."
            )
        )
        result = self._run_batch(
            mid, fetch, provider_states=[{"provider": "OpenSubtitles", "status": "cooling_down",
                                          "retry_after_seconds": 60}]
        )
        self.assertEqual(result["processed"], 1)
        self.assertEqual(result["deferred"], 1)
        self.assertEqual(result["deferred_media_ids"], [mid])
        self.assertEqual(result["retry_after_seconds"], 60)
        self.assertIn("deferred", result["summary"])
        self.assertIn("60s", result["summary"])
        with db.get_connection() as conn:
            events = conn.execute(
                "SELECT status, message FROM media_process_events "
                "WHERE media_id=? AND stage='subtitle' AND language='en' ORDER BY id",
                (mid,),
            ).fetchall()
        self.assertEqual([row["status"] for row in events], ["failed"])
        self.assertIn("provider_unavailable", events[0]["message"])

    def test_batch_skips_recent_failure_until_backoff_expires(self):
        mid = self._insert_media()
        db.record_media_process_event(
            mid, "subtitle", "missing",
            "Subtitle EN not found. Reason: provider_no_match.",
            language="en",
        )
        fetch = unittest.mock.Mock(return_value=None)
        result = self._run_batch(mid, fetch)
        fetch.assert_not_called()
        self.assertEqual(result["skipped_recent_failures"], 1)
        self.assertIn("Skipped 1 recent failure", result["summary"])

        old = (
            datetime.now()
            - timedelta(seconds=sub_eng.SUBTITLE_NO_MATCH_BACKOFF_SECONDS + 60)
        ).isoformat(timespec="seconds")
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE media_process_events SET created_at=? "
                "WHERE media_id=? AND stage='subtitle' AND language='en'",
                (old, mid),
            )
            conn.commit()
        result = self._run_batch(mid, fetch)
        fetch.assert_called_once()
        self.assertEqual(result["skipped_recent_failures"], 0)

    def test_recent_provider_failure_stays_deferred_without_requery(self):
        mid = self._insert_media()
        db.record_media_process_event(
            mid, "subtitle", "failed",
            "Subtitle provider unavailable for EN. Reason: provider_unavailable.",
            language="en",
        )
        fetch = unittest.mock.Mock(return_value=None)
        result = self._run_batch(mid, fetch)
        fetch.assert_not_called()
        self.assertEqual(result["deferred"], 1)
        self.assertEqual(result["deferred_media_ids"], [mid])
        self.assertGreater(result["retry_after_seconds"], 0)
        with db.get_connection() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM media_process_events "
                "WHERE media_id=? AND stage='subtitle' AND language='en'",
                (mid,),
            ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_failure_backoff_duration_distinguishes_provider_errors(self):
        self.assertEqual(
            library_workers._subtitle_failure_backoff_seconds({"status": "missing", "message": "not found"}),
            sub_eng.SUBTITLE_NO_MATCH_BACKOFF_SECONDS,
        )
        self.assertEqual(
            library_workers._subtitle_failure_backoff_seconds({"status": "failed", "message": "HTTP 500"}),
            sub_eng.SUBTITLE_PROVIDER_FAILURE_BACKOFF_SECONDS,
        )
        self.assertEqual(
            library_workers._subtitle_failure_backoff_seconds({"status": "missing", "message": "Reason: provider_error"}),
            sub_eng.SUBTITLE_PROVIDER_FAILURE_BACKOFF_SECONDS,
        )


class ImportPolicySubtitleErrorTests(unittest.TestCase):
    def test_provider_error_is_reported_not_raised(self):
        import import_policy

        settings = {
            "torbox_api_key": "",
            "opensubtitles_api_key": "k",
            "subdl_api_key": "",
        }
        with patch.object(import_policy.db, "get_media_subtitles", return_value=[]), \
                patch.object(import_policy.dual_subs, "filter_usable_subtitle_tracks", return_value=[]), \
                patch.object(import_policy.dual_subs, "plan_missing_languages", return_value=["en"]), \
                patch.object(import_policy.dual_subs, "scan_item_subtitles", return_value=[]), \
                patch.object(import_policy.dual_subs, "subtitle_status", return_value="Missing"), \
                patch.object(
                    import_policy.sub_eng,
                    "fetch_subtitle_for_language",
                    side_effect=sub_eng.SubtitleProviderError("provider paused"),
                ):
            result = import_policy._process_import_subtitles(
                42, {"id": 42}, settings, indonesian_enabled=False
            )
        self.assertIn("provider_unavailable", result["reasons"])


class InventorySubtitleDeferralTests(_TempDbMixin, unittest.TestCase):
    def test_first_run_subtitle_provider_deferral_blocks_marker_and_queues_pending(self):
        mid = self._insert_media()
        task = _FakeTaskManager()
        deferred_sub = {
            "processed": 1, "downloaded": 0, "cancelled": False,
            "deferred": 1, "deferred_media_ids": [mid],
            "retry_after_seconds": 60, "summary": "deferred",
        }
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal",
                             side_effect=lambda ids, force=False: len(ids)), \
                patch.object(library_workers, "_execute_subtitle_batch",
                             return_value=deferred_sub):
            result = library_workers._inventory_post_enrichment([mid])
        self.assertFalse(result["completed"])
        self.assertEqual(result["subtitle_deferred"], 1)
        self.assertEqual(result["subtitle_retry_after_seconds"], 60)
        self.assertIn("subtitle-provider deferred", result["summary"])
        self.assertIn("next inventory", result["summary"])
        self.assertFalse(db.is_first_run_library_bootstrap_completed())
        self.assertIn(mid, db.get_inventory_followup_pending_ids())

        ok_sub = {
            "processed": 1, "downloaded": 0, "cancelled": False,
            "deferred": 0, "deferred_media_ids": [],
            "retry_after_seconds": 0, "summary": "ok",
        }
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal",
                             side_effect=lambda ids, force=False: len(ids)), \
                patch.object(library_workers, "_execute_subtitle_batch",
                             return_value=ok_sub):
            retry = library_workers._inventory_post_enrichment([])
        self.assertTrue(retry["completed"])
        self.assertTrue(db.is_first_run_library_bootstrap_completed())
        self.assertEqual(db.get_inventory_followup_pending_ids(), [])

    def test_later_follow_on_subtitle_deferral_queues_new_video_for_retry(self):
        db.mark_first_run_library_bootstrap_completed()
        mid = self._insert_media("local:later-deferred")
        task = _FakeTaskManager()
        deferred_sub = {
            "processed": 1, "downloaded": 0, "cancelled": False,
            "deferred": 1, "deferred_media_ids": [mid],
            "retry_after_seconds": 45, "summary": "deferred",
        }
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal",
                             side_effect=lambda ids, force=False: len(ids)), \
                patch.object(library_workers, "_execute_subtitle_batch",
                             return_value=deferred_sub):
            first = library_workers._inventory_post_enrichment([mid])
        self.assertFalse(first["completed"])
        self.assertIn(mid, db.get_inventory_followup_pending_ids())
        self.assertTrue(db.is_first_run_library_bootstrap_completed())

        ok_sub = {
            "processed": 1, "downloaded": 0, "cancelled": False,
            "deferred": 0, "deferred_media_ids": [],
            "retry_after_seconds": 0, "summary": "ok",
        }
        with patch.object(library_workers, "TASK_MGR", task), \
                patch.object(library_workers, "_enrich_ids_internal",
                             side_effect=lambda ids, force=False: len(ids)), \
                patch.object(library_workers, "_execute_subtitle_batch",
                             return_value=ok_sub):
            retry = library_workers._inventory_post_enrichment([])
        self.assertTrue(retry["completed"])
        self.assertEqual(db.get_inventory_followup_pending_ids(), [])


class _FakeResponse:
    def __init__(self, status_code=200, text="", content=b"", payload=None, headers=None):
        self.status_code = status_code
        self.text = text
        self.content = content
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}

    def json(self):
        return self._payload

    def close(self):
        pass


class SubtitleSecurityAndValidationTests(unittest.TestCase):
    def test_subtitlecat_rejects_non_allowlisted_detail_host(self):
        search_html = (
            '<table class="sub-table"><tbody><tr><td>'
            '<a href="http://127.0.0.1:15051/detail">ABC-123</a>'
            '</td></tr></tbody></table>'
        )
        with patch.object(sub_eng.HTTP_SESSION, "get",
                          return_value=_FakeResponse(200, text=search_html)) as get, \
                patch.object(sub_eng, "_provided_subtitle_url_is_public", return_value=True):
            result = sub_eng._search_subtitlecat("ABC-123", "fixture", "en")
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 1)

    def test_subdl_rejects_non_allowlisted_download_host(self):
        api = _FakeResponse(200, payload={
            "status": True,
            "subtitles": [{
                "release_name": "Fixture.2026.en.srt",
                "url": "http://127.0.0.1:15051/evil.zip",
            }],
        }, headers={"content-type": "application/json"})
        with patch.object(sub_eng.HTTP_SESSION, "get", return_value=api) as get, \
                patch.object(sub_eng, "_provided_subtitle_url_is_public", return_value=True):
            result = sub_eng._search_subdl_api(
                "Fixture", "fixture", target_language="en", subdl_api_key="key"
            )
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 1)

    def test_zip_extraction_rejects_oversized_member(self):
        body = b"1\n00:00:01,000 --> 00:00:02,000\n" + (b"A" * (sub_eng.PROVIDED_SUBTITLE_MAX_BYTES + 100))
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("Big.en.srt", body)
        with patch.object(sub_eng, "_save_subtitle_bytes") as save:
            result = sub_eng._extract_subtitle_from_zip(buf.getvalue(), "fixture", target_language="en")
        self.assertIsNone(result)
        save.assert_not_called()

    def test_provider_download_rejects_redirect_to_disallowed_host(self):
        redirect = _FakeResponse(302, headers={"Location": "http://127.0.0.1:15051/x.srt"})
        with patch.object(sub_eng.HTTP_SESSION, "get", return_value=redirect) as get, \
                patch.object(sub_eng, "_provided_subtitle_url_is_public", return_value=True):
            result = sub_eng._download_provider_subtitle(
                "https://dl.subdl.com/start.srt",
                "fixture",
                allowed_hosts=sub_eng.SUBDL_ALLOWED_HOSTS,
            )
        self.assertIsNone(result)
        self.assertEqual(get.call_count, 1)

    def test_provider_download_enforces_size_cap(self):
        big = _FakeResponse(200, content=b"x" * 200)
        with patch.object(sub_eng.HTTP_SESSION, "get", return_value=big), \
                patch.object(sub_eng, "_provided_subtitle_url_is_public", return_value=True), \
                patch.object(sub_eng, "_save_subtitle_bytes") as save:
            result = sub_eng._download_provider_subtitle(
                "https://dl.subdl.com/big.srt",
                "fixture",
                allowed_hosts=sub_eng.SUBDL_ALLOWED_HOSTS,
                max_bytes=100,
            )
        self.assertIsNone(result)
        save.assert_not_called()

    def test_sidecar_corrupt_html_is_skipped(self):
        with tempfile.TemporaryDirectory() as folder:
            video = os.path.join(folder, "Movie.mkv")
            open(video, "wb").close()
            with open(os.path.join(folder, "Movie.en.srt"), "wb") as handle:
                handle.write(b"<html><body>404 Not Found access denied</body></html>")
            with open(os.path.join(folder, "Movie.id.srt"), "wb") as handle:
                handle.write(b"1\n00:00:01,000 --> 00:00:02,000\nHalo dunia\n")
            rows = dual_subs.scan_local_sidecars(video)
        self.assertEqual([row["language"] for row in rows], ["id"])

    def test_filter_usable_does_not_mutate_input_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "Movie.en.srt")
            with open(path, "wb") as handle:
                handle.write(b"1\n00:00:01,000 --> 00:00:02,000\nHello world\n")
            row = {"language": "en", "subtitle_path": path, "subtitle_source": "local_sidecar", "verified": True}
            usable = dual_subs.filter_usable_subtitle_tracks([row], folder)
        self.assertEqual(usable[0]["track_kind"], "full")
        self.assertNotIn("track_kind", row)

    def test_fetch_for_language_filters_raw_scan_when_tracks_not_supplied(self):
        missing_track = {
            "language": "en",
            "subtitle_path": os.path.join(tempfile.gettempdir(), "definitely-missing-sub.srt"),
            "subtitle_source": "local_sidecar",
            "verified": True,
        }
        item = {"id": 1, "source_type": "remote", "content_category": "general_movie", "title": "Example"}
        with patch.object(dual_subs, "scan_item_subtitles", return_value=[missing_track]), \
                patch.object(sub_eng, "_search_external_subtitle", return_value=None) as search:
            result = sub_eng.fetch_subtitle_for_language(item, "en")
        self.assertIsNone(result)
        search.assert_called_once()

    def test_cloud_index_tries_next_candidate_when_top_fails_audit(self):
        item = {
            "id": 1, "unique_key": "cloud:1", "source_type": "cloud",
            "torbox_kind": "torrent", "torbox_item_id": "77", "file_name": "Film.2026.mkv",
        }
        index = {("torrent", "77"): [
            {"file_id": "10", "file_name": "Film.2026.en.srt"},
            {"file_id": "11", "file_name": "Film.2026.en.alt.srt"},
        ]}
        request_resp = _FakeResponse(200, payload={"data": "https://cdn.example/sub"})
        download_resp = _FakeResponse(200, content=b"1\n00:00:01,000 --> 00:00:02,000\nHello\n")
        with patch.object(sub_eng.HTTP_SESSION, "get",
                          side_effect=[request_resp, download_resp, request_resp, download_resp]) as get, \
                patch.object(sub_eng, "_save_subtitle_bytes", side_effect=["/tmp/bad.srt", "/tmp/good.srt"]), \
                patch.object(sub_eng, "_downloaded_subtitle_passes_audit", side_effect=[False, True]) as audit:
            result = sub_eng.download_torbox_cloud_subtitle_from_index(item, "key", index, "en")
        self.assertEqual(result, ("/tmp/good.srt", "en"))
        self.assertEqual(get.call_count, 4)
        self.assertEqual(audit.call_count, 2)

    def test_torbox_subtitle_index_includes_webdl(self):
        by_url = {
            "https://api.torbox.app/v1/api/torrents/mylist": _FakeResponse(200, payload={"data": []}),
            "https://api.torbox.app/v1/api/usenet/mylist": _FakeResponse(200, payload={"data": []}),
            "https://api.torbox.app/v1/api/webdl/mylist": _FakeResponse(200, payload={"data": [
                {"id": 9, "files": [{"id": 1, "short_name": "Film.en.srt"}]}
            ]}),
        }
        with patch.object(sub_eng.HTTP_SESSION, "get", side_effect=lambda url, **kwargs: by_url[url]):
            index = sub_eng.build_torbox_subtitle_index("key")
        self.assertIn(("webdl", "9"), index)
        self.assertEqual(index[("webdl", "9")][0]["file_name"], "Film.en.srt")

    def test_english_adult_sources_hint_matches_actual_providers(self):
        hint = routes_media._subtitle_sources_hint({"content_category": "english_adult"})
        self.assertNotIn("skipped for English Adult", hint)
        self.assertIn("SubtitleCat", hint)
        self.assertIn("SubDL", hint)


if __name__ == "__main__":
    unittest.main()
