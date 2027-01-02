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

    def test_endpoint_table_names_only_the_dispatcher(self):
        # Fase 13 E3: the client names one endpoint. The old routes stay alive
        # as server shims for addons and stale clients.
        rules = {rule.rule: rule for rule in tbh.app.url_map.iter_rules()}
        self.assertIn("/api/download/submit", rules)
        self.assertIn("POST", rules["/api/download/submit"].methods)
        table = self.module.split("export const DOWNLOAD_ENDPOINTS = {", 1)[1].split("};", 1)[0]
        self.assertEqual(
            [line.strip() for line in table.splitlines() if line.strip()],
            ['submit: "/api/download/submit",'],
        )

    def test_surfaces_do_not_build_download_payloads_inline(self):
        finder = (ROOT / "static" / "ui" / "views" / "finder-manual.js").read_text(encoding="utf-8")
        series = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        surface = self.gui + "\n" + finder + "\n" + series
        for literal in (
            'api("/api/torbox/add-cached"',
            'api("/api/torbox/webdl/add"',
            'api("/api/adult/webdl"',
            'api("/api/adult/link/webdl"',
            'api("/api/roxxy/local/start"',
        ):
            with self.subTest(literal=literal):
                self.assertNotIn(literal, surface)
        self.assertGreaterEqual(self.gui.count("downloadRequest("), 10)
        # Both Roxxy WebDL forms now use the shared builder too.
        self.assertGreaterEqual(self.gui.count('downloadRequest("webdl_hoster"'), 3)
        # The Finder and Series views submit through the same builders.
        self.assertIn('downloadRequest(kind, {', finder)
        self.assertGreaterEqual(series.count('downloadRequest(release.kind === "usenet"'), 2)

    def test_documented_kinds_and_dispatcher(self):
        for needle in (
            "export const DOWNLOAD_ENDPOINTS = {",
            'submit: "/api/download/submit",',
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

    def test_no_builder_knows_a_legacy_endpoint(self):
        for legacy in (
            "/api/torbox/add-cached",
            "/api/torbox/webdl/add",
            "/api/adult/webdl",
            "/api/adult/link/webdl",
            "/api/roxxy/local/start",
        ):
            with self.subTest(legacy=legacy):
                self.assertNotIn(legacy, self.module)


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
            'const body = { kind: "webdl_link", url: spec.url || "", title: spec.title || "" };',
            "if (spec.category) body.category = spec.category;",
            "return submitRequest(body);",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.source)

    def test_adult_feed_webdl_uses_download_submit_identity_contract(self):
        gui = GUI_JS.read_text(encoding="utf-8")
        self.assertIn('downloadRequest("webdl", {', gui)
        self.assertIn('sourceKey: "adult_feed",\n            feedId: data.feed || state.discover.feeds.feedId,\n            itemId: data.id,', gui)
        self.assertIn('api(request.endpoint, jsonBody(request.body))', gui)
        self.assertNotIn('`/api/adult/feeds/${feedId}/${encodeURIComponent(data.id)}/webdl`', gui)
        builder = self.source
        for field in ('body.feed_id = spec.feedId;', 'body.item_id = spec.itemId;'):
            with self.subTest(field=field):
                self.assertIn(field, builder)

    def test_every_builder_sends_its_kind_to_the_dispatcher(self):
        # Explicit `kind` is the E3 contract: the server must never guess which
        # field set a payload uses.
        for needle in (
            'kind: usenet ? "usenet" : "torrent"',
            'const body = { kind: "webdl" };',
            'const body = { kind: "webdl_link", url: spec.url || "", title: spec.title || "" };',
            'const body = { kind: "webdl_hoster", url: spec.url || "", title: spec.title || "" };',
            "kind: \"local\",",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.source)
        self.assertEqual(self.source.count("return submitRequest(body);"), 5)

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
