"""Offline tests for the Trakt routes (status, feeds, callback, list)."""

import unittest
from unittest.mock import patch

import app as tbh
import trakt_client as trakt


class TraktRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_status_returns_shape(self):
        r = self.client.get("/api/trakt/status")
        self.assertEqual(r.status_code, 200)
        data = r.get_json()
        self.assertIn("connected", data)
        self.assertIn("configured", data)
        self.assertIn("username", data)

    def test_unknown_feed_rejected(self):
        r = self.client.get("/api/trakt/feeds?feed=bogus")
        self.assertEqual(r.status_code, 400)

    def test_feeds_require_client_id(self):
        with patch.object(trakt, "feed_rows", side_effect=trakt.TraktError("Trakt Client ID belum diatur.", status=400, code="missing_client_id")):
            r = self.client.get("/api/trakt/feeds?feed=recommended")
        self.assertEqual(r.status_code, 400)
        self.assertIn("Client ID", r.get_json()["error"])

    def test_callback_missing_state_redirects_to_error(self):
        r = self.client.get("/api/trakt/callback?code=abc&state=none")
        self.assertEqual(r.status_code, 302)
        self.assertIn("trakt=error", r.headers.get("Location", ""))

    def test_callback_success_redirects_connected(self):
        with patch.object(trakt, "take_pending", return_value={"verifier": "v", "redirect_uri": "http://127.0.0.1:5050/api/trakt/callback"}), \
             patch.object(trakt, "exchange_code", return_value={} ), \
             patch.object(trakt, "fetch_username", return_value="me"):
            r = self.client.get("/api/trakt/callback?code=abc&state=st")
        self.assertEqual(r.status_code, 302)
        self.assertIn("trakt=connected", r.headers.get("Location", ""))

    def test_list_endpoint_requires_safe_slugs(self):
        r = self.client.get("/api/trakt/list?user=ok&slug=../escape")
        self.assertEqual(r.status_code, 400)

    def test_list_items_returns_rows(self):
        rows = [{"id": "trakt:movie:1", "title": "Dune"}]
        with patch.object(trakt, "fetch_list_items", return_value=rows):
            r = self.client.get("/api/trakt/list?user=ok&slug=best&limit=50")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["count"], 1)

    def test_search_validates_query_and_type(self):
        self.assertEqual(self.client.get("/api/trakt/search?q=x&type=movie").status_code, 400)
        self.assertEqual(self.client.get("/api/trakt/search?q=dune&type=person").status_code, 400)

    def test_search_returns_normalized_rows(self):
        rows = [{"id": "trakt:movie:1", "title": "Dune"}]
        with patch.object(trakt, "search_media", return_value=rows):
            r = self.client.get("/api/trakt/search?q=dune&type=movie")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["results"], rows)

    def test_sync_watched_is_explicit_and_scoped(self):
        self.assertEqual(self.client.post("/api/trakt/sync", json=[]).status_code, 400)
        self.assertEqual(
            self.client.post("/api/trakt/sync", json={"scope": "watchlist"}).status_code,
            400,
        )
        with patch.object(trakt, "sync_watched_library", return_value={"submitted": 2, "added": 2}):
            r = self.client.post("/api/trakt/sync", json={"scope": "watched"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["added"], 2)

    def test_sync_two_way_scope_is_explicit(self):
        with patch.object(trakt, "sync_watched_two_way", return_value={"added": 1, "pulled": 2}):
            r = self.client.post("/api/trakt/sync", json={"scope": "two_way"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.get_json()["scope"], "two_way")
        self.assertEqual(r.get_json()["pulled"], 2)


if __name__ == "__main__":
    unittest.main()
