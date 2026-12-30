"""Fase 12.4 (D3): shared detail shell and server cover resolution."""

import unittest
from pathlib import Path
from unittest.mock import patch

import app as tbh
import metadata_engine as meta

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "static" / "ui"


class ResolveCoverUrlTests(unittest.TestCase):
    def _found(self, path="/tmp/poster.jpg"):
        return {"local_poster_path": path, "poster_status": "found", "poster_error": None}

    def test_item_url_wins_and_is_downloaded(self):
        item = {"title": "Example", "poster_url": "https://cdn.example/a.jpg"}
        with patch.object(meta, "_poster_url_is_public", return_value=(True, "")), \
                patch.object(meta, "download_poster_image_result", return_value=self._found()) as dl, \
                patch.object(meta, "_fetch_tmdb_metadata") as tmdb:
            result = meta.resolve_cover_url(item, {"tmdb_api_key": "k"})
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["url"], "https://cdn.example/a.jpg")
        self.assertEqual(result["source"], "poster_url")
        tmdb.assert_not_called()
        dl.assert_called_once()

    def test_documented_key_order(self):
        # `background_url` comes after `thumb`; the first usable key labels the source.
        item = {"title": "Example", "thumb": "https://cdn.example/t.jpg",
                "background_url": "https://cdn.example/b.jpg"}
        with patch.object(meta, "_poster_url_is_public", return_value=(True, "")), \
                patch.object(meta, "download_poster_image_result", return_value=self._found()):
            result = meta.resolve_cover_url(item)
        self.assertEqual(result["url"], "https://cdn.example/t.jpg")
        self.assertEqual(result["source"], "thumb")

    def test_invalid_item_url_falls_back_to_provider(self):
        item = {"title": "Example", "category": "english_adult",
                "poster_url": "http://127.0.0.1/a.jpg", "site": "ExampleSite"}
        provider = {"poster_url": "https://cdn.example/p.jpg", "metadata_source": "theporndb"}

        def allowed(url):
            return (False, "private") if "127.0.0.1" in url else (True, "")

        with patch.object(meta, "_poster_url_is_public", side_effect=allowed), \
                patch.object(meta, "download_poster_image_result", return_value=self._found()) as dl, \
                patch.object(meta, "_fetch_tpdb_metadata", return_value=provider) as tpdb:
            result = meta.resolve_cover_url(item, {"tpdb_api_key": "k"})
        self.assertEqual(result["status"], "found")
        self.assertEqual(result["url"], "https://cdn.example/p.jpg")
        self.assertEqual(result["source"], "theporndb")
        tpdb.assert_called_once()
        self.assertEqual(dl.call_count, 1)
        self.assertEqual(result["attempts"][0]["status"], "invalid_url")

    def test_nothing_found_reports_missing_and_attempts(self):
        item = {"title": "Example", "poster_url": "https://cdn.example/a.jpg"}
        miss = {"local_poster_path": None, "poster_status": "unreachable", "poster_error": "HTTP 404"}
        with patch.object(meta, "_poster_url_is_public", return_value=(True, "")), \
                patch.object(meta, "download_poster_image_result", return_value=miss), \
                patch.object(meta, "_fetch_tmdb_metadata", return_value=None) as tmdb:
            result = meta.resolve_cover_url(item, {"tmdb_api_key": "k"})
        self.assertEqual(result["status"], "missing")
        self.assertEqual(result["url"], "")
        self.assertTrue(result["attempts"])
        tmdb.assert_called_once()

    def test_jav_uses_the_jav_provider(self):
        item = {"title": "ABC-123", "category": "jav", "jav_code": "ABC-123"}
        provider = {"poster_url": "https://cdn.example/j.jpg", "metadata_source": "theporndb_jav"}
        with patch.object(meta, "_poster_url_is_public", return_value=(True, "")), \
                patch.object(meta, "download_poster_image_result", return_value=self._found()), \
                patch.object(meta, "_fetch_tpdb_jav_metadata", return_value=provider) as jav, \
                patch.object(meta, "_fetch_tmdb_metadata") as tmdb:
            result = meta.resolve_cover_url(item, {"tpdb_api_key": "k"})
        self.assertEqual(result["url"], "https://cdn.example/j.jpg")
        jav.assert_called_once()
        tmdb.assert_not_called()


class CoverResolveRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_requires_a_title(self):
        res = self.client.post("/api/discovery/cover/resolve", json={"item": {"poster_url": "https://x/y.jpg"}})
        self.assertEqual(res.status_code, 400)
        self.assertFalse(res.get_json()["ok"])

    def test_route_is_thin_over_the_engine(self):
        engine = {"url": "https://cdn.example/a.jpg", "source": "poster_url",
                  "status": "found", "error": None, "attempts": []}
        with patch.object(tbh.meta_eng, "resolve_cover_url", return_value=engine) as resolver, \
                patch.object(tbh.db, "get_settings", return_value={"tmdb_api_key": "k"}):
            res = self.client.post("/api/discovery/cover/resolve",
                                   json={"item": {"title": "Example", "category": "english_adult"}})
        self.assertEqual(res.status_code, 200)
        body = res.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["url"], engine["url"])
        resolver.assert_called_once()
        self.assertEqual(resolver.call_args.args[0]["title"], "Example")

    def test_miss_returns_404_without_raising(self):
        engine = {"url": "", "source": "none", "status": "missing",
                  "error": "No cover found for this item.", "attempts": []}
        with patch.object(tbh.meta_eng, "resolve_cover_url", return_value=engine), \
                patch.object(tbh.db, "get_settings", return_value={}), \
                patch("routes_discovery.reference_discovery.search_catalog", return_value={"items": []}):
            res = self.client.post("/api/discovery/cover/resolve", json={"item": {"title": "Example"}})
        self.assertEqual(res.status_code, 404)
        self.assertFalse(res.get_json()["ok"])

    def test_reference_cover_search_never_falls_back_to_tmdb(self):
        candidate = {"title": "Example", "poster_url": "https://example.com/cover.jpg"}
        with patch("routes_discovery.reference_discovery.search_catalog", return_value={"items": [candidate]}), \
                patch.object(tbh.meta_eng, "resolve_cover_url", return_value={"status": "found", "url": candidate["poster_url"]}) as resolver, \
                patch.object(tbh.db, "get_settings", return_value={"tmdb_api_key": "test"}):
            res = self.client.post("/api/discovery/cover/resolve", json={"item": {"title": "Example", "category": "general_movie"}})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(resolver.call_args.args[0]["poster_url"], candidate["poster_url"])
        self.assertFalse(resolver.call_args.kwargs["allow_tmdb"])

    def test_engine_respects_no_tmdb_fallback(self):
        with patch.object(tbh.meta_eng, "_fetch_tmdb_metadata") as lookup:
            result = tbh.meta_eng.resolve_cover_url({"title": "Example", "category": "general_movie"}, {"tmdb_api_key": "test"}, allow_tmdb=False)
        lookup.assert_not_called()
        self.assertEqual(result["status"], "missing")


class DetailShellContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = (UI / "gui-v6.js").read_text(encoding="utf-8")
        cls.detail = (UI / "core" / "discovery" / "detail.js").read_text(encoding="utf-8")

    def test_shell_owns_poster_and_proxy_policy(self):
        for needle in (
            "export function detailPoster(",
            "export function setDetailCover(",
            "export function detailHead(",
            "export function detailInfo(",
            "export function detailTagRow(",
            "export function detailSection(",
            "export function coverSearchNode(",
            "const src = coverSrc(spec.url);",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.detail)

    def test_no_detail_painter_repeats_the_poster_markup(self):
        self.assertNotIn('class: "v6-detail__poster"', self.app)
        self.assertNotIn('class: "v6-detail__head"', self.app)
        self.assertNotIn('class: "v6-detail__info"', self.app)

    def test_every_detail_painter_uses_the_shell(self):
        for name in (
            "function openDiscoverDetail(item)",
            "function paintFinderDetail(",
            "function paintIndoSiteDetail(",
            "function paintAdultDetail(",
            "function openFeedItem(",
            "function paintRoxxyMeta(",
        ):
            block = self.app.split(name, 1)[1].split("\n  function ", 1)[0]
            with self.subTest(painter=name):
                self.assertIn("detailPoster(", block)

    def test_detail_sheets_offer_cover_search(self):
        for name in (
            "function openDiscoverDetail(item)",
            "function paintFinderDetail(",
            "function paintIndoSiteDetail(",
            "function paintAdultDetail(",
            "function openFeedItem(",
            "function paintRoxxyMeta(",
        ):
            block = self.app.split(name, 1)[1].split("\n  function ", 1)[0]
            with self.subTest(painter=name):
                self.assertIn("coverSearchFor(", block)
        self.assertIn('"/api/discovery/cover/resolve"', self.app)

    def test_removed_legacy_image_helper(self):
        self.assertNotIn("function displayImageUrl(", self.app)


if __name__ == "__main__":
    unittest.main()
