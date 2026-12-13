"""Fase 12.6 (D5): a download always promises a cover to the Library.

The envelope carries ``poster: {url, source, status}``. A pending promise is
resolved once by the import worker through the shared cover resolver; a
failure is recorded as ``missing`` with a retryable source instead of leaving
the row silently coverless.
"""

import unittest
from pathlib import Path
from unittest.mock import patch

import download_service
import torbox_sync
from torbox_monitor import TorboxDownloadMonitor, _TORBOX_IMPORT_HINTS

ROOT = Path(__file__).resolve().parent.parent


class PosterPromiseTests(unittest.TestCase):
    def test_https_cover_is_kept_and_http_is_dropped(self):
        promise = download_service.poster_promise(
            {"poster_url": "https://cdn.example/cover.jpg", "metadata": {}}
        )
        self.assertEqual(promise["url"], "https://cdn.example/cover.jpg")
        self.assertEqual(promise["status"], "found")

        dropped = download_service.poster_promise(
            {"poster_url": "http://cdn.example/cover.jpg", "metadata": {}}
        )
        self.assertEqual(dropped["url"], "")
        self.assertEqual(dropped["status"], "pending")

        proxied = download_service.poster_promise(
            {"poster_url": "/api/discover/poster-proxy?url=x", "metadata": {}}
        )
        self.assertEqual(proxied["url"], "")

    def test_metadata_poster_is_the_fallback_and_names_the_source(self):
        promise = download_service.poster_promise(
            {
                "metadata": {
                    "poster": "https://image.tmdb.org/t/p/w342/a.jpg",
                    "_metadataSource": "tmdb",
                }
            }
        )
        self.assertEqual(promise["url"], "https://image.tmdb.org/t/p/w342/a.jpg")
        self.assertEqual(promise["source"], "tmdb")
        self.assertEqual(promise["status"], "found")

    def test_envelope_always_carries_the_promise(self):
        envelope = download_service.canonicalize_request(
            {"magnet": "magnet:?xt=urn:btih:" + ("a" * 40), "title": "No Cover"},
            source_type="torrent",
        )
        self.assertEqual(envelope["poster"], {"url": "", "source": "", "status": "pending"})

    def test_legacy_payload_receives_the_same_promise(self):
        payload = download_service.attach_request_envelope(
            {"nzb_indexer": "nzbgeek", "nzb_item_id": "1", "title": "NZB"},
            source_type="usenet",
        )
        self.assertEqual(payload["poster"]["status"], "pending")


class MonitorHintTests(unittest.TestCase):
    def setUp(self):
        _TORBOX_IMPORT_HINTS.clear()

    def tearDown(self):
        _TORBOX_IMPORT_HINTS.clear()

    def test_track_keeps_the_promise_for_the_import_worker(self):
        monitor = TorboxDownloadMonitor()
        monitor._thread_started = True  # never start the polling thread in a test
        with patch("torbox_monitor.db.save_torbox_import_hint"):
            monitor.track(
                kind="webdl",
                item_id="77",
                title="Probe",
                category="general_movie",
                poster={"url": "", "source": "tmdb", "status": "pending"},
            )
        hint = _TORBOX_IMPORT_HINTS["webdl:77"]
        self.assertEqual(hint["metadata"]["poster"]["status"], "pending")
        self.assertEqual(hint["metadata"]["poster"]["source"], "tmdb")
        self.assertEqual(hint["poster_url"], "")

    def test_track_promotes_the_promise_url_to_the_import_poster(self):
        monitor = TorboxDownloadMonitor()
        monitor._thread_started = True
        with patch("torbox_monitor.db.save_torbox_import_hint"):
            monitor.track(
                kind="torrent",
                item_id="88",
                title="Probe",
                category="general_movie",
                poster={"url": "https://cdn.example/c.jpg", "source": "tmdb", "status": "found"},
            )
        self.assertEqual(_TORBOX_IMPORT_HINTS["torrent:88"]["poster_url"], "https://cdn.example/c.jpg")


class ImportResolutionTests(unittest.TestCase):
    def _entry(self, **overrides):
        entry = {
            "kind": "torrent",
            "item_id": "1",
            "file_id": "0",
            "content_category": "general_movie",
            "poster_url": "",
            "poster_promise": {"url": "", "source": "tmdb", "status": "pending"},
            "hint_metadata": {"name": "Movie", "year": 2026},
            "is_new_import": True,
        }
        entry.update(overrides)
        return entry

    def test_pending_promise_is_resolved_once(self):
        entry = self._entry()
        resolved = {
            "url": "https://cdn.example/p.jpg",
            "source": "tmdb",
            "status": "found",
            "error": None,
            "local_poster_path": "static/posters/p.jpg",
        }
        with patch.object(torbox_sync.db, "get_settings", return_value={}), \
                patch.object(torbox_sync.meta_eng, "resolve_cover_url", return_value=resolved) as resolver:
            torbox_sync._resolve_import_posters([entry])
        self.assertEqual(resolver.call_count, 1)
        self.assertEqual(entry["poster_url"], "https://cdn.example/p.jpg")
        self.assertEqual(entry["poster_state"]["status"], "found")
        self.assertEqual(entry["poster_state"]["source"], "tmdb")
        self.assertEqual(entry["poster_state"]["local_poster_path"], "static/posters/p.jpg")

    def test_failed_resolution_is_recorded_as_missing(self):
        entry = self._entry()
        missing = {
            "url": "",
            "source": "none",
            "status": "missing",
            "error": "No cover found for this item.",
        }
        with patch.object(torbox_sync.db, "get_settings", return_value={}), \
                patch.object(torbox_sync.meta_eng, "resolve_cover_url", return_value=missing):
            torbox_sync._resolve_import_posters([entry])
        self.assertEqual(entry["poster_url"], "")
        self.assertEqual(entry["poster_state"]["status"], "missing")
        self.assertEqual(entry["poster_state"]["source"], "none")
        self.assertIn("cover", entry["poster_state"]["error"].lower())

    def test_existing_rows_and_legacy_hints_are_not_touched(self):
        existing = self._entry(is_new_import=False)
        legacy = self._entry(poster_promise={})
        with patch.object(torbox_sync.db, "get_settings", return_value={}), \
                patch.object(torbox_sync.meta_eng, "resolve_cover_url") as resolver:
            torbox_sync._resolve_import_posters([existing, legacy])
        resolver.assert_not_called()
        self.assertNotIn("poster_state", existing)
        self.assertNotIn("poster_state", legacy)

    def test_indonesian_movies_are_left_to_roxxy(self):
        entry = self._entry(content_category="indo")
        with patch.object(torbox_sync.db, "get_settings", return_value={}), \
                patch.object(torbox_sync.meta_eng, "resolve_cover_url") as resolver:
            torbox_sync._resolve_import_posters([entry])
        resolver.assert_not_called()
        self.assertNotIn("poster_state", entry)

    def test_resolver_sees_the_hint_poster_candidates(self):
        entry = self._entry(
            hint_metadata={
                "name": "Movie",
                "thumb": "https://cdn.example/thumb.jpg",
                "page_meta": {"poster": "https://cdn.example/og.jpg"},
            }
        )
        seen = {}

        def fake_resolve(item, _settings):
            seen.update(item)
            return {"url": "", "source": "none", "status": "missing", "error": "x"}

        with patch.object(torbox_sync.db, "get_settings", return_value={}), \
                patch.object(torbox_sync.meta_eng, "resolve_cover_url", side_effect=fake_resolve):
            torbox_sync._resolve_import_posters([entry])
        self.assertEqual(seen["thumb"], "https://cdn.example/thumb.jpg")
        self.assertEqual(seen["page_meta"]["poster"], "https://cdn.example/og.jpg")
        self.assertEqual(seen["content_category"], "general_movie")


class RegistryWiringTests(unittest.TestCase):
    """The promise must be handed to the monitor by both submission surfaces."""

    @classmethod
    def setUpClass(cls):
        cls.discovery = (ROOT / "routes_discovery.py").read_text(encoding="utf-8")
        cls.webdl = (ROOT / "webdl_service.py").read_text(encoding="utf-8")

    def test_both_adapters_pass_the_promise(self):
        self.assertIn('poster=payload.get("poster")', self.discovery)
        self.assertIn('poster=payload.get("poster")', self.webdl)


if __name__ == "__main__":
    unittest.main()
