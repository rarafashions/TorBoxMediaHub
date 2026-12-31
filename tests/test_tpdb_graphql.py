"""ThePornDB GraphQL searchScene provider: mapping, fallback, shared rate gate."""

import json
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


def _scene(title="Massage Czech Hotel Adventure", studio="Massage Czech",
           date="2023-05-01", duration=2100, images=None, tags=None, performers=None,
           details="Scene description."):
    return {
        "id": "abc-123",
        "title": title,
        "details": details,
        "date": date,
        "release_date": date,
        "duration": duration,
        "studio": {"name": studio},
        "tags": tags or [{"name": "Massage"}, {"name": "Czech"}],
        "images": images if images is not None else [{"url": "https://cdn.theporndb.net/scene/x/bg.jpg"}],
        "performers": performers or [{"performer": {"name": "Erika Bella"}}],
    }


def _graphql_ok(scenes):
    return _Resp(200, {"data": {"searchScene": scenes}})


class TpdbGraphqlProviderTests(unittest.TestCase):
    def setUp(self):
        meta._tpdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)

    def test_graphql_match_maps_fields_and_skips_rest(self):
        post = patch.object(meta.HTTP_SESSION, "post", return_value=_graphql_ok([_scene()]))
        get = patch.object(meta.HTTP_SESSION, "get")
        with post as p, get as g:
            result = meta._fetch_tpdb_metadata(
                "Massage Czech Hotel Adventure", "key", studio_hint="Massage Czech",
            )
        g.assert_not_called()
        self.assertEqual(p.call_count, 1)
        self.assertEqual(result["title"], "Massage Czech Hotel Adventure")
        self.assertEqual(result["series_title"], "Massage Czech Hotel Adventure")
        self.assertEqual(result["original_title"], "")
        self.assertEqual(result["year"], 2023)
        self.assertEqual(result["release_date"], "2023-05-01")
        self.assertEqual(result["runtime"], 35)  # 2100s -> 35m
        self.assertEqual(result["studio"], "Massage Czech")
        self.assertEqual(result["plot"], "Scene description.")
        self.assertEqual(result["poster_url"], "https://cdn.theporndb.net/scene/x/bg.jpg")
        self.assertEqual(result["actresses"], ["Erika Bella"])
        self.assertEqual(result["genres"], ["Massage", "Czech"])
        self.assertEqual(result["content_category"], "english_adult")
        self.assertEqual(result["has_metadata"], 1)
        self.assertEqual(result["metadata_source"], "theporndb")
        diag = result["_lookup"]["diagnostics"]
        self.assertIn("graphql", [d.get("endpoint") for d in diag])
        self.assertTrue(any(d.get("status") == "matched" and d.get("endpoint") == "graphql" for d in diag))

    def test_low_confidence_graphql_falls_back_to_rest(self):
        graphql = _graphql_ok([_scene(title="Totally Different Movie", studio="Unrelated Site")])
        rest = _Resp(200, {"data": [{
            "title": "Massage Czech Hotel Adventure", "date": "2023-05-01",
            "duration": 2000, "site": {"name": "Massage Czech"},
            "poster": "https://cdn.theporndb.net/rest.jpg",
            "performers": [{"name": "Erika Bella"}], "tags": [{"name": "Massage"}],
            "description": "Rest desc", "rating": 7.5,
        }]})
        with patch.object(meta.HTTP_SESSION, "post", return_value=graphql), \
                patch.object(meta.HTTP_SESSION, "get", return_value=rest) as g:
            result = meta._fetch_tpdb_metadata(
                "Massage Czech Hotel Adventure", "key", studio_hint="Massage Czech",
            )
        self.assertIsNotNone(result)
        self.assertEqual(result["poster_url"], "https://cdn.theporndb.net/rest.jpg")
        self.assertGreaterEqual(g.call_count, 1)
        self.assertTrue(result["_lookup"]["diagnostics"] and any(
            d.get("endpoint") == "graphql" and d.get("status") == "low_confidence"
            for d in result["_lookup"]["diagnostics"]
        ))

    def test_graphql_http_error_falls_back_to_rest(self):
        rest = _Resp(200, {"data": [{
            "title": "Massage Czech Hotel Adventure", "date": "2023-05-01",
            "duration": 2000, "site": {"name": "Massage Czech"},
            "poster": "https://cdn.theporndb.net/rest.jpg",
            "performers": [], "tags": [], "description": "Rest desc",
        }]})
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_Resp(500)), \
                patch.object(meta.HTTP_SESSION, "get", return_value=rest):
            result = meta._fetch_tpdb_metadata(
                "Massage Czech Hotel Adventure", "key",
                studio_hint="Massage Czech", diagnostics=diag,
            )
        self.assertIsNotNone(result)
        self.assertTrue(any(d.get("endpoint") == "graphql" and d.get("status") == "http_error" for d in diag))

    def test_graphql_error_payload_falls_back_to_rest(self):
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_Resp(200, {"errors": [{"message": "boom"}]})), \
                patch.object(meta.HTTP_SESSION, "get", return_value=_Resp(200, {"data": []})):
            result = meta._fetch_tpdb_metadata(
                "Some Scene Title", "key", diagnostics=diag,
            )
        self.assertIsNone(result)
        self.assertTrue(any(d.get("endpoint") == "graphql" and d.get("status") == "graphql_error" for d in diag))

    def test_graphql_429_opens_shared_circuit_and_defers_rest(self):
        with patch.object(meta.HTTP_SESSION, "post", return_value=_Resp(429)) as p, \
                patch.object(meta.HTTP_SESSION, "get") as g:
            diag = []
            result = meta._fetch_tpdb_metadata("Massage Czech Scene", "key", diagnostics=diag)
        self.assertIsNone(result)
        self.assertEqual(p.call_count, 1)
        # The shared circuit is open: the REST fallback never fires.
        g.assert_not_called()
        self.assertTrue(any(d.get("status") == "rate_limited" for d in diag))
        self.assertGreater(meta._tpdb_rate_gate.remaining_seconds(), 0)

    def test_active_cooldown_blocks_graphql_before_any_http(self):
        meta._tpdb_rate_gate.until = time.monotonic() + 30
        with patch.object(meta.HTTP_SESSION, "post") as p, \
                patch.object(meta.HTTP_SESSION, "get") as g:
            diag = []
            result = meta._fetch_tpdb_metadata("Any Scene", "key", diagnostics=diag)
        self.assertIsNone(result)
        p.assert_not_called()
        g.assert_not_called()
        self.assertTrue(any(d.get("status") == "rate_limited" for d in diag))

    def test_missing_key_skips_graphql_and_rest(self):
        with patch.object(meta.HTTP_SESSION, "post") as p, \
                patch.object(meta.HTTP_SESSION, "get") as g:
            diag = []
            result = meta._fetch_tpdb_metadata("Any Scene", "", diagnostics=diag)
        self.assertIsNone(result)
        p.assert_not_called()
        g.assert_not_called()

    def test_no_results_graphql_falls_back_to_rest(self):
        rest = _Resp(200, {"data": [{
            "title": "Exact Scene Title", "date": "2024-01-01", "duration": 1800,
            "site": {"name": "StudioX"}, "poster": "https://cdn.theporndb.net/r.jpg",
            "performers": [], "tags": [], "description": "d",
        }]})
        diag = []
        with patch.object(meta.HTTP_SESSION, "post", return_value=_graphql_ok([])), \
                patch.object(meta.HTTP_SESSION, "get", return_value=rest):
            result = meta._fetch_tpdb_metadata("Exact Scene Title", "key", diagnostics=diag)
        self.assertIsNotNone(result)
        self.assertTrue(any(d.get("endpoint") == "graphql" and d.get("status") == "no_results" for d in diag))


class TpdbGraphqlEnrichmentTests(unittest.TestCase):
    """The english_adult enrichment branch must use the GraphQL-first path."""

    def setUp(self):
        meta._tpdb_rate_gate.reset()
        self.addCleanup(meta._tpdb_rate_gate.reset)

    def test_enrich_media_item_uses_graphql_for_english_adult(self):
        item = {
            "unique_key": "ea-gql-1", "file_name": "massage_czech_hotel.mkv",
            "normalized_title": "Massage Czech Hotel Adventure",
            "content_category": "english_adult", "is_adult": 1, "poster_is_manual": 0,
        }
        settings = {"tpdb_api_key": "key", "tmdb_api_key": ""}
        graphql = _graphql_ok([_scene()])
        with patch.object(meta.HTTP_SESSION, "post", return_value=graphql) as p, \
                patch.object(meta.HTTP_SESSION, "get") as g, \
                patch.object(meta, "download_poster_image_result", return_value={
                    "local_poster_path": None, "poster_status": "missing", "poster_error": None}):
            result = meta.enrich_media_item(item, settings)
        self.assertEqual(p.call_count, 1)
        g.assert_not_called()
        self.assertEqual(result["content_category"], "english_adult")
        self.assertEqual(result["has_metadata"], 1)
        self.assertEqual(result["metadata_source"], "theporndb")
        self.assertEqual(result["studio"], "Massage Czech")
        self.assertEqual(result["runtime"], 35)
        self.assertEqual(result["actresses"], ["Erika Bella"])


if __name__ == "__main__":
    unittest.main()