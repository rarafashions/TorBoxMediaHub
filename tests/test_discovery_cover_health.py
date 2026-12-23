"""Fase 13 E4: read-only cover health panel.

The poster proxy keeps in-memory counters (hit/fetch/error per host) and the
Library buckets come from the existing ``media_items.poster_status`` column.
There is no new table, no write path, and no URL or error text in the payload.
"""

import json
import unittest
from pathlib import Path

import app as tbh
import routes_discovery

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "static" / "ui"


class CoverHealthEndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_health_payload_has_stable_keys(self):
        response = self.client.get("/api/discovery/cover/health")
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(set(data["library"]), {"found", "pending", "missing"})
        self.assertEqual(set(data["proxy"]), {"hits", "fetches", "errors", "hosts"})
        self.assertEqual(data["retry_endpoint"], "/api/media/<id>/poster/retry")
        self.assertEqual(
            set(data["drunkenslug"]),
            {
                "rows", "cached", "missing", "unchecked", "not_found",
                "batch_size", "sweep",
            },
        )
        self.assertEqual(
            data["drunkenslug"]["missing"],
            data["drunkenslug"]["unchecked"] + data["drunkenslug"]["not_found"],
        )
        self.assertGreaterEqual(data["drunkenslug"]["batch_size"], 1)
        self.assertEqual(
            set(data["drunkenslug"]["sweep"]),
            {
                "running", "stop_requested", "total", "done", "cached",
                "missing", "failed", "batch", "remaining", "started_at",
                "finished_at", "error",
            },
        )
        self.assertFalse(data["drunkenslug"]["sweep"]["running"])
        self.assertFalse(data["drunkenslug"]["sweep"]["stop_requested"])
        self.assertIsInstance(data["items"], list)

    def test_proxy_counter_moves_and_is_per_host(self):
        routes_discovery._cover_proxy_metric("hits", "cdn.example.test")
        data = self.client.get("/api/discovery/cover/health").get_json()
        self.assertGreaterEqual(data["proxy"]["hits"], 1)
        self.assertGreaterEqual(data["proxy"]["hosts"]["cdn.example.test"]["hits"], 1)

    def test_library_rows_leak_no_url_or_error(self):
        data = self.client.get("/api/discovery/cover/health").get_json()
        for item in data["items"]:
            self.assertEqual(set(item), {"id", "title", "poster_status"})
        self.assertNotIn("http", json.dumps(data["items"]))


class CoverHealthWiringTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.settings = (UI / "views" / "settings-entry.js").read_text(encoding="utf-8")
        cls.app = (UI / "gui-v6.js").read_text(encoding="utf-8")
        cls.routes = (ROOT / "routes_discovery.py").read_text(encoding="utf-8")
        cls.routes_adult = (ROOT / "routes_adult.py").read_text(encoding="utf-8")

    def test_settings_panel_reads_the_read_only_endpoint(self):
        self.assertIn('api("/api/discovery/cover/health")', self.settings)
        self.assertIn("coverHealthPanel(ctx),", self.settings)
        self.assertIn("/api/media/${encodeURIComponent(mediaId)}/poster/retry", self.settings)
        self.assertIn(
            "DrunkenSlug: ${numberLabel(ds.cached || 0)} of ${numberLabel(ds.rows || 0)} cached",
            self.settings,
        )
        self.assertIn("coverHealth: { busy: false, sweepBusy: false", self.app)

    def test_cover_sweep_button_and_progress_read_the_health_payload(self):
        self.assertIn('"Try all missing covers"', self.settings)
        self.assertIn('api("/api/adult/drunkenslug/cover/retry-all", { method: "POST" })', self.settings)
        self.assertIn("coverSweepStateOf(h.data)", self.settings)
        self.assertIn("Retrying covers:", self.settings)
        self.assertIn("Last cover retry:", self.settings)
        self.assertIn("Last cover batch", self.settings)
        self.assertIn("left for the next batch.", self.settings)
        self.assertIn('"aria-live": "polite"', self.settings)
        self.assertIn("unchecked", self.settings)
        self.assertIn("not found", self.settings)
        self.assertIn("Retry next ${batchCovers}", self.settings)
        self.assertIn("batch_size", self.settings)
        # One additive payload carries progress; there is no GET status route.
        self.assertNotIn("cover/sweep", self.settings)
        self.assertNotIn('"/api/adult/drunkenslug/cover/sweep"', self.routes_adult)
        self.assertIn("sweepStopBusy: false", self.app)
        self.assertIn('"Stop sweep"', self.settings)
        self.assertIn("Stopping cover retry:", self.settings)
        self.assertIn(
            '"/api/adult/drunkenslug/cover/retry-all/stop"',
            self.settings,
        )
        self.assertIn(
            '"/api/adult/drunkenslug/cover/retry-all/stop"',
            self.routes_adult,
        )

    def test_proxy_counts_every_outcome(self):
        self.assertIn('_cover_proxy_metric("hits", host)', self.routes)
        self.assertIn('_cover_proxy_metric("fetches", host)', self.routes)
        self.assertIn('_cover_proxy_metric("errors", host)', self.routes)


if __name__ == "__main__":
    unittest.main()
