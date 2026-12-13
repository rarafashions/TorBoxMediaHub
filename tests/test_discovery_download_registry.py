"""Fase 12.5 (D4): one Discovery download registry."""

import unittest
from pathlib import Path

import app as tbh

ROOT = Path(__file__).resolve().parent.parent
DOWNLOAD_JS = ROOT / "static" / "ui" / "core" / "discovery" / "download.js"
GUI_JS = ROOT / "static" / "ui" / "gui-v6.js"


class DownloadRegistrySourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = DOWNLOAD_JS.read_text(encoding="utf-8")
        cls.gui = GUI_JS.read_text(encoding="utf-8")

    def test_endpoint_table_matches_the_routes(self):
        # The module is the only place that names a download endpoint, so a
        # rename here must be mirrored by Flask. Every entry is POST.
        rules = {rule.rule: rule for rule in tbh.app.url_map.iter_rules()}
        for path in (
            "/api/torbox/add-cached",
            "/api/adult/webdl",
            "/api/adult/link/webdl",
            "/api/torbox/webdl/add",
            "/api/roxxy/local/start",
        ):
            with self.subTest(path=path):
                self.assertIn(path, rules)
                self.assertIn("POST", rules[path].methods)

    def test_surfaces_do_not_build_download_payloads_inline(self):
        for literal in (
            'api("/api/torbox/add-cached"',
            'api("/api/adult/webdl"',
            'api("/api/adult/link/webdl"',
            'api("/api/roxxy/local/start"',
        ):
            with self.subTest(literal=literal):
                self.assertNotIn(literal, self.gui)
        self.assertGreaterEqual(self.gui.count("downloadRequest("), 10)
        # Roxxy's own WebDL form keeps its generic route until D8.
        self.assertIn('api("/api/torbox/webdl/add"', self.gui)

    def test_documented_kinds_and_dispatcher(self):
        for needle in (
            "export const DOWNLOAD_ENDPOINTS = {",
            "export function torboxRequest(",
            "export function webdlPageRequest(",
            "export function webdlLinkRequest(",
            "export function webdlHosterRequest(",
            "export function localRequest(",
            "export function downloadRequest(",
            "export function downloadablePoster(",
            "case \"local\":",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.module)


class DownloadRequestShapeTests(unittest.TestCase):
    """Mirror the JS builders in Python to lock the field contract.

    The client module runs in the browser; this test reads its source so the
    payload shape and the documented HTTPS-only poster rule cannot drift.
    """

    @classmethod
    def setUpClass(cls):
        cls.source = DOWNLOAD_JS.read_text(encoding="utf-8")

    def test_torrent_fields(self):
        for needle in (
            'kind: usenet ? "usenet" : "torrent"',
            'cache_mode: usenet || spec.cacheMode !== "cached" ? "uncached" : "cached"',
            "} else if (spec.magnet) {\n    body.magnet = spec.magnet;\n  }",
            'if (spec.nzbIndexer) body.nzb_indexer = spec.nzbIndexer;',
            'if (spec.nzbItemId) body.nzb_item_id = spec.nzbItemId;',
            'if (spec.subtitles != null) body.subtitles = Array.isArray(spec.subtitles) ? spec.subtitles : [];',
            'if (spec.expectedFilename) body.expected_filename = spec.expectedFilename;',
            'if (spec.seriesTitle) body.series_title = spec.seriesTitle;',
            'if (spec.season != null) body.season = spec.season;',
            'if (spec.episode != null) body.episode = spec.episode;',
            'if (spec.replaceMediaId) body.replace_media_id = spec.replaceMediaId;',
            'if (spec.deleteRemoteOnReplace) body.delete_remote_on_replace = true;',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.source)

    def test_poster_is_https_only(self):
        # The server re-downloads the cover itself, so a proxied /api path or an
        # http URL must never be forwarded as `poster_url`.
        self.assertIn('return /^https:\\/\\//i.test(raw) ? raw : "";', self.source)
        self.assertIn("const poster = downloadablePoster(spec.posterUrl);", self.source)

    def test_webdl_link_carries_the_category(self):
        for needle in (
            "export function webdlLinkRequest(spec = {}) {",
            "const body = { url: spec.url || \"\", title: spec.title || \"\" };",
            "if (spec.category) body.category = spec.category;",
            'webdl_link: "/api/adult/link/webdl"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.source)

    def test_local_request_keeps_the_engine_optional(self):
        # Indo paste lets the server inspect the URL; forcing yt-dlp would
        # change its routing for HLS sources.
        for needle in (
            'if (spec.engine === "yt-dlp" || spec.engine === "aria2c") body.engine = spec.engine;',
            "if (spec.convertMp4) body.convert_mp4 = true;",
            "subtitles: Array.isArray(spec.subtitles) ? spec.subtitles : [],",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.source)

    def test_unknown_kind_falls_back_to_torrent(self):
        self.assertIn('default:\n      return torboxRequest({ ...spec, kind: "torrent" });', self.source)


if __name__ == "__main__":
    unittest.main()
