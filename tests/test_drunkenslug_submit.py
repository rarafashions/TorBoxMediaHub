"""DrunkenSlug NZB submit and auto-add for mainstream Discovery (v1.11 B5)."""
import unittest
from unittest.mock import patch

import adult_nzb_discovery as adult_nzb
import app as app_module
import discovery_indexers as disc_idx
import routes_discovery


class DrunkenslugSubmitTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()

    def _post(self, body, *, settings=None, fetch=None):
        settings = settings if settings is not None else {"torbox_api_key": "tb-key"}
        fetch = fetch or {}
        if "return_value" not in fetch and "side_effect" not in fetch:
            fetch["return_value"] = ("Release.nzb", b"<nzb/>")
        with patch.object(routes_discovery.db, "get_settings", return_value=settings), \
                patch.object(adult_nzb, "download_nzb", **fetch) as download, \
                patch.object(app_module.meta_eng.HTTP_SESSION, "post") as post, \
                patch.object(routes_discovery.TORBOX_MONITOR, "track") as track:
            post.return_value.status_code = 200
            post.return_value.content = b'{"success": true, "data": {"usenetdownload_id": 4242}}'
            post.return_value.json.return_value = {
                "success": True,
                "data": {"usenetdownload_id": 4242},
            }
            response = self.client.post("/api/download/submit", json=body)
        return response, download, post, track

    def test_mainstream_movie_nzb_is_fetched_server_side_and_tracked(self):
        body = {
            "kind": "usenet",
            "source_key": "mainstream",
            "title": "Dune.Part.Two.2024.1080p.WEB-DL",
            "category": "general_movie",
            "nzb_indexer": "drunkenslug",
            "nzb_item_id": "a1b2c3d4e5f6a7b8",
            "metadata": {
                "name": "Dune: Part Two",
                "tmdb_id": 693134,
                "year": 2024,
                "_metadataSource": "tmdb",
            },
            "poster_url": "https://image.tmdb.org/t/p/w500/dune.jpg",
        }
        response, download, post, track = self._post(body)
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["tracked_id"], "4242")
        self.assertNotIn("tb-key", response.get_data(as_text=True))

        download.assert_called_once_with("drunkenslug", "a1b2c3d4e5f6a7b8")
        self.assertEqual(post.call_count, 1)
        args, kwargs = post.call_args
        self.assertTrue(args[0].endswith("/usenet/createusenetdownload"))
        files = kwargs["files"]
        self.assertEqual(files["file"], ("Release.nzb", b"<nzb/>", "application/x-nzb"))
        self.assertEqual(files["name"], (None, body["title"]))

        track.assert_called_once()
        tracked = track.call_args.kwargs
        self.assertEqual(tracked["kind"], "usenet")
        self.assertEqual(tracked["item_id"], "4242")
        self.assertEqual(tracked["title"], body["title"])
        self.assertEqual(tracked["category"], "general_movie")
        self.assertEqual(tracked["metadata"]["tmdb_id"], 693134)
        self.assertEqual(tracked["metadata"]["_metadataSource"], "tmdb")
        self.assertEqual(tracked["source_label"], "Discovery Hub · TMDb")

    def test_series_episode_keeps_season_and_episode_in_the_track(self):
        body = {
            "kind": "usenet",
            "source_key": "mainstream",
            "title": "Severance.S02E03.1080p.WEB-DL",
            "category": "tv_show",
            "series_title": "Severance",
            "season": 2,
            "episode": 3,
            "nzb_indexer": "drunkenslug",
            "nzb_item_id": "deadbeef00112233",
            "metadata": {"name": "Severance", "tmdb_id": 95396, "_metadataSource": "tmdb"},
        }
        response, download, post, track = self._post(body)
        self.assertEqual(response.status_code, 200)
        download.assert_called_once_with("drunkenslug", "deadbeef00112233")
        tracked = track.call_args.kwargs
        self.assertEqual(tracked["category"], "tv_show")
        self.assertEqual(tracked["series_title"], "Severance")
        self.assertEqual(tracked["season"], 2)
        self.assertEqual(tracked["episode"], 3)
        self.assertEqual(tracked["source_label"], "Discovery Hub · TMDb")

    def test_roxxy_donghua_nzb_keeps_the_addon_category(self):
        body = {
            "kind": "usenet",
            "source_key": "donghua",
            "title": "Soul.Land.S02E05.1080p",
            "series_title": "Soul Land",
            "season": 2,
            "episode": 5,
            "nzb_indexer": "drunkenslug",
            "nzb_item_id": "cafebabe55667788",
            "metadata": {
                "name": "Soul Land",
                "_roxxySource": "donghua",
                "_metadataSource": "drunkenslug",
            },
        }
        response, download, post, track = self._post(body)
        self.assertEqual(response.status_code, 200)
        download.assert_called_once_with("drunkenslug", "cafebabe55667788")
        tracked = track.call_args.kwargs
        self.assertEqual(tracked["category"], "donghua")
        self.assertEqual(tracked["season"], 2)
        self.assertEqual(tracked["episode"], 5)
        self.assertEqual(tracked["metadata"]["_roxxySource"], "donghua")
        self.assertEqual(tracked["source_label"], "Roxxy · Donghua")

    def test_unconfigured_drunkenslug_stops_before_torbox(self):
        body = {
            "kind": "usenet",
            "source_key": "mainstream",
            "title": "Dune.Part.Two.2024.1080p.WEB-DL",
            "category": "general_movie",
            "nzb_indexer": "drunkenslug",
            "nzb_item_id": "a1b2c3d4e5f6a7b8",
        }
        response, download, post, track = self._post(
            body,
            fetch={"side_effect": ValueError("DrunkenSlug is not configured. Set the DrunkenSlug API key in Settings.")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])
        self.assertIn("DrunkenSlug", response.get_json()["error"])
        post.assert_not_called()
        track.assert_not_called()

    def test_indexer_download_failure_is_retryable(self):
        body = {
            "kind": "usenet",
            "source_key": "mainstream",
            "title": "Dune.Part.Two.2024.1080p.WEB-DL",
            "category": "general_movie",
            "nzb_indexer": "drunkenslug",
            "nzb_item_id": "a1b2c3d4e5f6a7b8",
        }
        response, download, post, track = self._post(
            body,
            fetch={"side_effect": disc_idx.NzbDownloadError(
                "The NZB release is no longer available on DrunkenSlug (HTTP 404)."
            )},
        )
        self.assertEqual(response.status_code, 502)
        payload = response.get_json()
        self.assertFalse(payload["ok"])
        self.assertTrue(payload["retryable"])
        self.assertEqual(payload["indexer"], "drunkenslug")
        post.assert_not_called()
        track.assert_not_called()

    def test_nzb_submit_never_needs_a_url_or_key_from_the_browser(self):
        body = {
            "kind": "usenet",
            "source_key": "curated",
            "title": "The.Batman.2022.1080p.WEB-DL",
            "category": "general_movie",
            "nzb_indexer": "drunkenslug",
            "nzb_item_id": "0f1e2d3c4b5a6978",
        }
        response, download, post, track = self._post(body)
        self.assertEqual(response.status_code, 200)
        args, kwargs = post.call_args
        for key in ("files",):
            self.assertNotIn("nzb_url", kwargs[key])
        self.assertEqual(kwargs["headers"], {"Authorization": "Bearer tb-key"})
        files = kwargs["files"]
        self.assertEqual(files["file"][0], "Release.nzb")
        self.assertNotIn("drunkenslug.com", str(files))
        self.assertNotIn("apikey", str(files).lower())
        download.assert_called_once_with("drunkenslug", "0f1e2d3c4b5a6978")
        self.assertEqual(track.call_args.kwargs["category"], "general_movie")


class DrunkenslugCacheStatusTests(unittest.TestCase):
    """On-demand TorBox Usenet cache state for a mainstream DS release."""

    def setUp(self):
        routes_discovery._DS_CACHE_RATE.clear()
        self.client = app_module.app.test_client()

    def _get(self, params, settings, state=None):
        with patch.object(routes_discovery.db, "get_settings", return_value=settings), \
                patch.object(adult_nzb, "drunkenslug_cache_state", return_value=state or {}) as cache:
            response = self.client.get(
                "/api/discovery/nzb/cache-status", query_string=params
            )
        return response, cache

    def _params(self, **overrides):
        params = {
            "indexer": "drunkenslug",
            "id": "a1b2c3d4e5f6a7b8",
            "title": "Dune.Part.Two.2024.1080p.WEB-DL",
        }
        params.update(overrides)
        return params

    def test_rejects_an_unknown_indexer(self):
        response, cache = self._get(
            self._params(indexer="nzbgeek"), {"torbox_api_key": "tb-key"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])
        cache.assert_not_called()

    def test_rejects_an_unsafe_release_id(self):
        for value in ("../etc", "abc&apikey=x", "a b", ""):
            with self.subTest(value=value):
                response, cache = self._get(
                    self._params(id=value), {"torbox_api_key": "tb-key"}
                )
                self.assertEqual(response.status_code, 400)
                cache.assert_not_called()

    def test_missing_torbox_key_is_reported_without_a_lookup(self):
        response, cache = self._get(self._params(), {})
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["ok"])
        self.assertFalse(payload["configured"])
        self.assertEqual(payload["reason"], "missing_api_key")
        self.assertIn("Settings", payload["message"])
        cache.assert_not_called()

    def test_cache_state_uses_the_title_and_hashes_the_nzb_server_side(self):
        state = {
            "ok": True,
            "checked": True,
            "cached": True,
            "hash": "a" * 32,
            "reason": "",
            "usenet_id": "77",
            "download_state": "completed",
            "matched_by": "hash",
        }
        response, cache = self._get(
            self._params(), {"torbox_api_key": "tb-key"}, state
        )
        payload = response.get_json()
        body = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["configured"])
        self.assertTrue(payload["cached"])
        self.assertEqual(payload["matched_by"], "hash")
        self.assertNotIn("tb-key", body)
        cache.assert_called_once_with(
            {
                "nzb_item_id": "a1b2c3d4e5f6a7b8",
                "title": "Dune.Part.Two.2024.1080p.WEB-DL",
            },
            "tb-key",
        )

    def test_cache_reason_never_echoes_either_api_key(self):
        state = {
            "ok": False,
            "checked": False,
            "cached": False,
            "hash": "",
            "reason": "request failed with token ds-key and tb-key, apikey=ds-key",
            "usenet_id": "",
            "download_state": "",
        }
        response, cache = self._get(
            self._params(),
            {"torbox_api_key": "tb-key", "drunkenslug_api_key": "ds-key"},
            state,
        )
        body = response.get_data(as_text=True)
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertFalse(payload["cached"])
        self.assertNotIn("tb-key", body)
        self.assertNotIn("ds-key", body)
        self.assertIn("[redacted]", payload["reason"])

    def test_cache_checks_are_rate_limited(self):
        params = self._params()
        for _ in range(30):
            with patch.object(routes_discovery.db, "get_settings", return_value={}):
                response = self.client.get(
                    "/api/discovery/nzb/cache-status", query_string=params
                )
            self.assertEqual(response.status_code, 200)
        with patch.object(routes_discovery.db, "get_settings", return_value={}):
            blocked = self.client.get(
                "/api/discovery/nzb/cache-status", query_string=params
            )
        self.assertEqual(blocked.status_code, 429)
        self.assertFalse(blocked.get_json()["ok"])


if __name__ == "__main__":
    unittest.main()
