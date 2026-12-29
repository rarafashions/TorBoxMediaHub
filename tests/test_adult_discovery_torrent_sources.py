"""CR-2026-12-28-ADULT-SOURCE-TORRENTS: adult/JAV torrent candidates in the
shared Discovery cache search.

``/api/discover/search-cache`` used to call ``_search_universal_torrent_candidates``
for every category, but that function only had branches for general_movie and
tv_show/anime/donghua, so AI Curator / Discovery source lookups could never
return adult/JAV torrents. The adult branch reuses the adult torrent providers
with the same fast/configured stage split and preserves provider diagnostics and
TorBox cache-state distinction.
"""

import unittest
from unittest.mock import MagicMock, patch

import app as app_module
import adult_torrent_discovery as adult_tor
import discovery_indexers as disc_idx
import routes_discovery
import search_providers

HASH_A = "a" * 40
HASH_B = "b" * 40


def _adult_payload():
    return {
        "ok": True,
        "query": "Test Scene",
        "items": [
            {
                "kind": "torrent",
                "hash": HASH_A,
                "title": "Test Scene 1080p WEB-DL",
                "magnet": f"magnet:?xt=urn:btih:{HASH_A}&dn=Test+Scene",
                "source": "Sukebei",
                "sources": ["Sukebei"],
                "seeders": 42,
                "leechers": 3,
                "peers": 45,
                "size_bytes": 1234567890,
                "url": "https://sukebei.nyaa.net/",
            },
            {
                "kind": "torrent",
                "hash": HASH_B,
                "title": "Test Scene 720p",
                "magnet": f"magnet:?xt=urn:btih:{HASH_B}&dn=Test+Scene+720p",
                "source": "Prowlarr",
                "sources": ["Prowlarr"],
                "seeders": 7,
                "leechers": None,
                "peers": None,
                "size_bytes": 987654321,
                "url": "",
            },
        ],
        "providers": [
            {"provider": "Sukebei", "status": "results", "count": 1},
            {"provider": "Prowlarr", "status": "results", "count": 1},
        ],
    }


class AdultTorrentSearchTests(unittest.TestCase):
    def setUp(self):
        disc_idx.reset_breakers()
        disc_idx.clear_prowlarr_cache()

    def test_adult_and_jav_categories_use_adult_torrent_providers(self):
        for category in ("english_adult", "jav"):
            with self.subTest(category=category):
                diagnostics = []
                with patch.object(adult_tor, "search", return_value=_adult_payload()) as search:
                    rows = search_providers._search_universal_torrent_candidates(
                        "Test Scene", category=category, diagnostics=diagnostics
                    )
                search.assert_called_once_with("Test Scene", stage="all")
                by_hash = {row["hash"]: row for row in rows}
                self.assertIn(HASH_A, by_hash)
                self.assertIn(HASH_B, by_hash)
                row = by_hash[HASH_A]
                self.assertEqual(row["kind"], "torrent")
                self.assertEqual(row["seeders"], 42)
                self.assertEqual(row["size"], 1234567890)
                self.assertIn(f"urn:btih:{HASH_A}", row["magnet"])
                self.assertEqual(row["source"], "Sukebei")
                # Diagnostics preserved for both result-bearing providers.
                statuses = {d["provider"]: d["status"] for d in diagnostics}
                self.assertEqual(statuses.get("Sukebei"), "results")
                self.assertEqual(statuses.get("Prowlarr"), "results")

    def test_stage_split_matches_general_categories(self):
        cases = [
            ({"include_configured": False}, "local"),
            ({"configured_only": True}, "configured"),
            ({}, "all"),
        ]
        for kwargs, expected_stage in cases:
            with self.subTest(expected_stage=expected_stage):
                with patch.object(adult_tor, "search", return_value=_adult_payload()) as search:
                    search_providers._search_universal_torrent_candidates(
                        "Test Scene", category="english_adult", **kwargs
                    )
                search.assert_called_once_with("Test Scene", stage=expected_stage)

    def test_duplicate_hashes_are_merged_with_all_sources(self):
        payload = _adult_payload()
        payload["items"].append(
            {
                "kind": "torrent",
                "hash": HASH_A,
                "title": "Test Scene 1080p duplicate",
                "magnet": f"magnet:?xt=urn:btih:{HASH_A}",
                "source": "Knaben",
                "sources": ["Knaben"],
                "seeders": 99,
                "leechers": 5,
                "peers": 104,
                "size_bytes": 1234567890,
                "url": "",
            }
        )
        with patch.object(adult_tor, "search", return_value=payload):
            rows = search_providers._search_universal_torrent_candidates(
                "Test Scene", category="english_adult"
            )
        matching = [row for row in rows if row["hash"] == HASH_A]
        self.assertEqual(len(matching), 1)
        self.assertEqual(set(matching[0]["sources"]), {"Sukebei", "Knaben"})
        # Higher health stats win when merging duplicates.
        self.assertEqual(matching[0]["seeders"], 99)

    def test_provider_error_and_no_result_are_distinct_diagnostics(self):
        payload = _adult_payload()
        payload["items"] = []
        payload["providers"] = [
            {"provider": "Prowlarr", "status": "error", "error": "HTTP 500"},
            {"provider": "Sukebei", "status": "no_results", "count": 0},
        ]
        diagnostics = []
        with patch.object(adult_tor, "search", return_value=payload):
            rows = search_providers._search_universal_torrent_candidates(
                "Test Scene", category="english_adult", diagnostics=diagnostics
            )
        self.assertEqual(rows, [])
        by_provider = {d["provider"]: d for d in diagnostics}
        self.assertEqual(by_provider["Prowlarr"]["status"], "request_error")
        self.assertEqual(by_provider["Sukebei"]["status"], "no_results")
        self.assertIn("could not be reached", disc_idx.provider_notice_text(by_provider["Prowlarr"]))
        self.assertEqual(disc_idx.provider_notice_text(by_provider["Sukebei"]), "")

    def test_provider_failure_does_not_raise_and_is_diagnosed(self):
        diagnostics = []
        with patch.object(adult_tor, "search", side_effect=RuntimeError("boom")):
            rows = search_providers._search_universal_torrent_candidates(
                "Test Scene", category="english_adult", diagnostics=diagnostics
            )
        self.assertEqual(rows, [])
        self.assertTrue(diagnostics)
        self.assertEqual(diagnostics[-1]["status"], "request_error")

    def test_general_categories_do_not_use_adult_providers(self):
        with patch.object(adult_tor, "search", side_effect=AssertionError("adult search must not run")):
            with patch.object(search_providers.disc_idx, "run_provider_jobs", return_value=([], [])):
                search_providers._search_universal_torrent_candidates(
                    "Film 2025", category="general_movie", year=2025, include_configured=False
                )


class AdultSearchCacheRouteTests(unittest.TestCase):
    def setUp(self):
        disc_idx.reset_breakers()
        disc_idx.clear_prowlarr_cache()
        self.client = app_module.app.test_client()

    def _post(self, payload, cached_hashes, cache_diagnostics=None):
        settings = {"torbox_api_key": "tb-key", "tmdb_api_key": ""}
        cache_diagnostics = {} if cache_diagnostics is None else cache_diagnostics

        def _check(_key, kind, hashes, diagnostics=None):
            if diagnostics is not None and isinstance(cache_diagnostics, dict):
                diagnostics.update(cache_diagnostics)
            return set(cached_hashes)

        with patch.object(routes_discovery.db, "get_settings", return_value=settings), \
                patch.object(routes_discovery, "_get_torbox_user_info", return_value={"is_pro": False, "plan": 0}), \
                patch.object(adult_tor, "search", return_value=_adult_payload()) as search, \
                patch.object(routes_discovery, "_check_torbox_cached_hashes", side_effect=_check) as check:
            response = self.client.post("/api/discover/search-cache", json=payload)
        return response, search, check

    def test_adult_torrent_results_keep_torbox_cache_state(self):
        response, search, check = self._post(
            {"query": "Test Scene", "category": "english_adult", "stage": "fast"},
            cached_hashes={HASH_A},
            cache_diagnostics={"ok": True},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["stage"], "fast")
        search.assert_called_once_with("Test Scene", stage="local")
        # The TorBox hash check receives the normalized infohashes.
        self.assertEqual(set(check.call_args.args[2]), {HASH_A, HASH_B})
        by_hash = {row["hash"]: row for row in data["results"]}
        self.assertTrue(by_hash[HASH_A]["cached"])
        self.assertFalse(by_hash[HASH_B]["cached"])
        self.assertEqual(data["cached_count"], 1)

    def test_unknown_cache_state_is_not_reported_as_uncached(self):
        response, _search, _check = self._post(
            {"query": "Test Scene", "category": "english_adult", "stage": "configured"},
            cached_hashes=set(),
            cache_diagnostics={},
        )
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(len(data["results"]), 2)
        self.assertFalse(data["cache_check_ok"])
        self.assertEqual(data["cached_count"], 0)
        # When TorBox cannot verify cache, cached stays unknown (None) per row.
        for row in data["results"]:
            self.assertIsNone(row["cached"])


if __name__ == "__main__":
    unittest.main()
