"""DrunkenSlug NZB sources in Roxxy / Video Feeds (v1.11 Workstream B4)."""
import unittest
from unittest.mock import patch

import adult_nzb_discovery as adult_nzb
import app as app_module
import discovery_indexers as disc_idx
import roxxy_module as rm
import torbox_api
import torbox_monitor


def _row(item_id="ds-hash-1", title="Show S01E01 1080p WEB-DL"):
    return {
        "kind": "usenet",
        "source": "DrunkenSlug",
        "indexer": "drunkenslug",
        "indexer_label": "DrunkenSlug",
        "nzb_indexer": "drunkenslug",
        "nzb_item_id": item_id,
        "title": title,
        "size": 1024 ** 3,
        "file_size": 1024 ** 3,
        "published": "Tue, 01 Dec 2026 12:00:00 +0000",
        "tags": ["1080p"],
        "grabs": 4,
    }


class RoxxyDrunkenslugSearchTests(unittest.TestCase):
    def setUp(self):
        rm._drunkenslug_reset_caches()
        self.client = app_module.app.test_client()

    def test_search_reports_unconfigured_key_without_network(self):
        with patch.object(rm.db, "get_settings", return_value={}), \
                patch.object(disc_idx, "search_drunkenslug") as search:
            response = self.client.get(
                "/api/roxxy/drunkenslug/search?q=Dune&source=donghua"
            )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["configured"])
        self.assertEqual(payload["rows"], [])
        self.assertIn("Settings", payload["message"])
        search.assert_not_called()

    def test_search_rejects_short_queries(self):
        with patch.object(rm.db, "get_settings", return_value={
                "drunkenslug_api_key": "ds-key",
        }), patch.object(disc_idx, "search_drunkenslug") as search:
            response = self.client.get("/api/roxxy/drunkenslug/search?q=a")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])
        search.assert_not_called()

    def test_search_maps_each_roxxy_source_to_the_newznab_endpoint(self):
        cases = (
            ("english_adult", "english_adult", "search", None, None),
            ("jav", "english_adult", "search", None, None),
            ("onlyfans", "english_adult", "search", None, None),
            ("indo_movie", "general_movie", "movie", None, None),
            ("donghua", "donghua", "tvsearch", 2, 5),
        )
        for source, category, search_type, season, episode in cases:
            with self.subTest(source=source):
                rm._drunkenslug_reset_caches()
                params = {"q": "Soul Land", "source": source}
                if season:
                    params["season"] = str(season)
                if episode:
                    params["episode"] = str(episode)
                settings = {"drunkenslug_api_key": "ds-key"}
                with patch.object(rm.db, "get_settings", return_value=settings), \
                        patch.object(disc_idx, "search_drunkenslug",
                                     return_value=[_row()]) as search:
                    response = self.client.get(
                        "/api/roxxy/drunkenslug/search", query_string=params
                    )
                self.assertEqual(response.status_code, 200)
                self.assertEqual(search.call_count, 1)
                kwargs = search.call_args.kwargs
                self.assertEqual(kwargs["category"], category)
                self.assertEqual(kwargs["search_type"], search_type)
                self.assertEqual(kwargs["season"], season)
                self.assertEqual(kwargs["episode"], episode)
                self.assertEqual(kwargs["api_key"], "ds-key")

    def test_search_shape_is_opaque_and_never_leaks_the_key(self):
        settings = {"drunkenslug_api_key": "ds-secret-key"}
        with patch.object(rm.db, "get_settings", return_value=settings), \
                patch.object(disc_idx, "search_drunkenslug", return_value=[_row()]):
            response = self.client.get(
                "/api/roxxy/drunkenslug/search?q=Soul%20Land&source=donghua"
            )
        body = response.get_data(as_text=True)
        payload = response.get_json()
        self.assertNotIn("ds-secret-key", body)
        self.assertTrue(payload["configured"])
        row = payload["rows"][0]
        self.assertEqual(row["nzb_indexer"], "drunkenslug")
        self.assertEqual(row["nzb_item_id"], "ds-hash-1")
        self.assertEqual(row["source"], "DrunkenSlug")
        self.assertEqual(row["kind"], "usenet")
        self.assertEqual(row["release_url"], "https://drunkenslug.com/details/ds-hash-1")
        self.assertEqual(row["source_key"], "donghua")
        self.assertEqual(row["source_card"]["type"], "usenet")
        self.assertNotIn("apikey", body.lower())

    def test_repeated_search_is_served_from_the_short_cache(self):
        settings = {"drunkenslug_api_key": "ds-key"}
        with patch.object(rm.db, "get_settings", return_value=settings), \
                patch.object(disc_idx, "search_drunkenslug", return_value=[_row()]) as search:
            first = self.client.get(
                "/api/roxxy/drunkenslug/search?q=Show&source=tv_show"
            )
            second = self.client.get(
                "/api/roxxy/drunkenslug/search?q=Show&source=tv_show"
            )
        self.assertEqual(search.call_count, 1)
        self.assertEqual(first.get_json()["rows"], second.get_json()["rows"])

    def test_provider_failure_is_a_safe_generic_error(self):
        settings = {"drunkenslug_api_key": "ds-key"}
        with patch.object(rm.db, "get_settings", return_value=settings), \
                patch.object(disc_idx, "search_drunkenslug",
                             side_effect=RuntimeError("boom apikey=ds-key")):
            response = self.client.get(
                "/api/roxxy/drunkenslug/search?q=Show&source=english_adult"
            )
        payload = response.get_json()
        self.assertEqual(response.status_code, 502)
        self.assertFalse(payload["ok"])
        self.assertNotIn("ds-key", str(payload))
        self.assertEqual(payload["error"], "DrunkenSlug could not be reached right now. Try again shortly.")

    def test_rejected_key_message_is_redacted(self):
        settings = {"drunkenslug_api_key": "ds-key"}
        with patch.object(rm.db, "get_settings", return_value=settings), \
                patch.object(disc_idx, "search_drunkenslug",
                             side_effect=ValueError("DrunkenSlug rejected the key apikey=ds-key")):
            response = self.client.get(
                "/api/roxxy/drunkenslug/search?q=Show&source=english_adult"
            )
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 502)
        self.assertNotIn("ds-key", body)
        self.assertIn("[redacted]", body)


class RoxxyDrunkenslugSourcesTests(unittest.TestCase):
    def setUp(self):
        rm._drunkenslug_reset_caches()
        self.client = app_module.app.test_client()

    def _remember(self, source="english_adult"):
        settings = {"drunkenslug_api_key": "ds-key"}
        with patch.object(rm.db, "get_settings", return_value=settings), \
                patch.object(disc_idx, "search_drunkenslug", return_value=[_row()]):
            response = self.client.get(
                "/api/roxxy/drunkenslug/search", query_string={"q": "Show", "source": source}
            )
        self.assertEqual(response.status_code, 200)
        return response.get_json()["rows"][0]

    def test_unknown_release_is_not_rebuilt_from_the_browser(self):
        response = self.client.get(
            "/api/roxxy/drunkenslug/sources?guid=never-seen&source=english_adult"
        )
        self.assertEqual(response.status_code, 404)
        self.assertFalse(response.get_json()["ok"])

    def test_sources_show_cache_state_and_play_url(self):
        self._remember()
        cache_state = {
            "ok": True,
            "checked": True,
            "cached": True,
            "hash": "a" * 32,
            "reason": "",
            "usenet_id": "42",
            "download_state": "completed",
            "matched_by": "title",
        }
        snapshot = {"active": [], "syncing": [], "newly_imported": []}
        with patch.object(rm.db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(adult_nzb, "drunkenslug_cache_state", return_value=cache_state), \
                patch.object(torbox_monitor.TORBOX_MONITOR, "status", return_value=snapshot), \
                patch.object(torbox_api, "usenet_stream_url",
                             return_value="https://tb-cdn.example/dld/file"):
            response = self.client.get(
                "/api/roxxy/drunkenslug/sources?guid=ds-hash-1&source=english_adult"
            )
        body = response.get_data(as_text=True)
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["configured"])
        self.assertEqual(payload["item"]["nzb_item_id"], "ds-hash-1")
        self.assertTrue(payload["cache"]["cached"])
        self.assertEqual(payload["play_url"], "https://tb-cdn.example/dld/file")
        self.assertNotIn("tb-key", body)

    def test_missing_torbox_key_still_returns_the_nzb_source(self):
        self._remember()
        with patch.object(rm.db, "get_settings", return_value={}), \
                patch.object(adult_nzb, "drunkenslug_cache_state") as cache:
            response = self.client.get(
                "/api/roxxy/drunkenslug/sources?guid=ds-hash-1&source=english_adult"
            )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(payload["configured"])
        self.assertEqual(payload["cache"]["reason"], "missing_api_key")
        self.assertEqual(payload["play_url"], "")
        cache.assert_not_called()

    def test_cache_reason_never_echoes_the_torbox_key(self):
        self._remember()
        cache_state = {
            "ok": False,
            "checked": False,
            "cached": False,
            "hash": "",
            "reason": "request failed https://api.torbox.app/v1/api?token=tb-key",
            "usenet_id": "",
            "download_state": "",
        }
        snapshot = {"active": [], "syncing": [], "newly_imported": []}
        with patch.object(rm.db, "get_settings", return_value={"torbox_api_key": "tb-key"}), \
                patch.object(adult_nzb, "drunkenslug_cache_state", return_value=cache_state), \
                patch.object(torbox_monitor.TORBOX_MONITOR, "status", return_value=snapshot):
            response = self.client.get(
                "/api/roxxy/drunkenslug/sources?guid=ds-hash-1&source=english_adult"
            )
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("tb-key", body)
        self.assertIn("[redacted]", body)


if __name__ == "__main__":
    unittest.main()
