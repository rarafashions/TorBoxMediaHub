"""StashDB stash-box provider: mapping, circuit, and fallback order after ThePornDB."""

import time
import unittest
from unittest.mock import patch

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
    return _Resp(200, {"data": {"queryScenes": {"count": len(scenes), "scenes": scenes}}})


class StashdbProviderTests(unittest.TestCase):
    def setUp(self):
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


if __name__ == "__main__":
    unittest.main()