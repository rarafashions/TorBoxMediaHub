"""Tests for direct media extraction from the curated Indonesian sites."""

import json
import unittest
from unittest.mock import patch

import indo_media


PAGE_WITH_SOURCE = """
<html><body>
<video id="wpst-video" poster="https://vdn.bokepking.cam/p.jpg">
  <source src="https://vdn.bokepking.cam/wp-content/uploads/2025/09/abc123.mp4" type="video/mp4">
</video>
</body></html>
"""

PAGE_WITH_HLS = """
<html><body>
<video src="https://stream.kingbokep.video/judul/playlist.m3u8"></video>
</body></html>
"""

PAGE_WITH_FOREIGN_MEDIA = """
<html><body>
<source src="https://evil.example.com/video.mp4" type="video/mp4">
</body></html>
"""

PAGE_WITH_PLUGIN_IFRAME = """
<html><body>
<iframe src="https://bokepmontok.com/wp-content/plugins/clean-tube-player/public/player-x.php?q=SC9WUyUyMDBhYmMubXA0JTIy"></iframe>
</body></html>
"""

PAGE_WITH_EMBED = """
<html><body>
<iframe class="lazyload" data-src="https://fem.pemersatu.link/e/k9q7h8x5dh35"></iframe>
</body></html>
"""

EMBED_HTML = '<script>window.__PLAYER_CONFIG__ = {"playId":"k9q7h8x5dh35","configPath":"\\/e\\/k9q7h8x5dh35\\/config?_ce=1\\u0026_cs=abc"};</script>'

CONFIG_JSON = (
    '{"title":"X","urls":['
    '{"url":"https:\\/\\/fragment-cdn02.drstream.cc\\/9dea\\/index.m3u8","label":"Main"},'
    '{"url":"https:\\/\\/havenfile.cc\\/e\\/abc","label":"Havenfile"}]}'
)

PAGE_WITH_PORNONE = """
<html><body>
<video>
  <source src="https://s3106.pornone.com/vid2/token/1/279830569/279830569_1920x1080_4000k.mp4?lang=en" type="video/mp4">
  <source src="https://s1004.pornone.com/vid2/token/2/279830569/279830569_720x406_500k.mp4?lang=en" type="video/mp4">
</video>
</body></html>
"""


class ExtractTests(unittest.TestCase):
    def test_video_source_tag_is_read(self):
        rows = indo_media._media_from_markup(PAGE_WITH_SOURCE, ("bokepking.cam",))
        self.assertEqual(
            rows, ["https://vdn.bokepking.cam/wp-content/uploads/2025/09/abc123.mp4"]
        )

    def test_hls_manifest_is_read(self):
        rows = indo_media._media_from_markup(PAGE_WITH_HLS, ("kingbokep.video",))
        self.assertEqual(
            rows,
            ["https://stream.kingbokep.video/judul/playlist.m3u8"],
        )

    def test_foreign_media_host_is_dropped(self):
        rows = indo_media._media_from_markup(
            PAGE_WITH_FOREIGN_MEDIA, ("bokepking.cam",)
        )
        self.assertEqual(rows, [])

    def test_private_media_host_is_dropped(self):
        markup = '<source src="https://127.0.0.1/v.mp4">'
        self.assertEqual(indo_media._media_from_markup(markup, ("127.0.0.1",)), [])

    def test_http_media_is_dropped(self):
        markup = '<source src="http://vdn.bokepking.cam/v.mp4">'
        self.assertEqual(indo_media._media_from_markup(markup, ("bokepking.cam",)), [])

    def test_pornone_reports_each_resolution(self):
        rows = indo_media._media_from_markup(PAGE_WITH_PORNONE, ("pornone.com",))
        self.assertEqual(len(rows), 2)

    def test_plugin_payload_is_base64_decoded(self):
        iframe = (
            "https://bokepmontok.com/wp-content/plugins/clean-tube-player/public/player-x.php"
            "?q=PHZpZGVvPjxzb3VyY2Ugc3JjPSJodHRwczovL3N0cmVhbXNpbGsuZnlpL2EubXA0Ij48L3ZpZGVvPg=="
        )
        decoded = indo_media._decode_plugin_payload(iframe)
        self.assertIn("streamsilk.fyi/a.mp4", decoded)

    def test_plugin_iframes_are_scoped_to_site_host(self):
        iframes = indo_media._plugin_iframes(
            PAGE_WITH_PLUGIN_IFRAME, "/wp-content/plugins/", ("bokepmontok.com",)
        )
        self.assertEqual(len(iframes), 1)

    def test_config_path_is_unescaped(self):
        urls = indo_media._config_urls(EMBED_HTML)
        self.assertEqual(urls, ["/e/k9q7h8x5dh35/config?_ce=1&_cs=abc"])

    def test_config_media_keeps_only_media_on_allowlist(self):
        rows = indo_media._config_media(CONFIG_JSON, ("drstream.cc",))
        self.assertEqual(
            rows, ["https://fragment-cdn02.drstream.cc/9dea/index.m3u8"]
        )

    def test_quality_is_read_from_the_path(self):
        url = "https://s3106.pornone.com/vid2/x/1/2/279830569_1920x1080_4000k.mp4"
        self.assertEqual(indo_media._quality_of(url), "1080p")

    def test_stream_card_uses_aria2_for_mp4_and_ytdlp_for_hls(self):
        mp4 = indo_media._stream_card("bokepking", "Judul", "https://vdn.bokepking.cam/a.mp4")
        hls = indo_media._stream_card("kingbokep", "Judul", "https://stream.kingbokep.video/a.m3u8")
        self.assertEqual(mp4["route_hint"], "aria2_candidate")
        self.assertEqual(hls["route_hint"], "yt_dlp_candidate")
        self.assertTrue(mp4["behaviorHints"]["filename"].endswith(".mp4"))
        self.assertTrue(hls["behaviorHints"]["filename"].endswith(".m3u8"))

    def test_stream_card_flags_hls_state_explicitly(self):
        # PornOne publishes progressive MP4 behind a query string; the proxy URL
        # hides the real extension, so the player must not have to guess.
        mp4 = indo_media._stream_card(
            "pornone",
            "Judul",
            "https://s3106.pornone.com/vid2/x/279830569_1920x1080_4000k.mp4?lang=en",
        )
        hls = indo_media._stream_card("kingbokep", "Judul", "https://stream.kingbokep.video/a.m3u8")
        self.assertIs(mp4["is_hls"], False)
        self.assertIs(hls["is_hls"], True)
        # The proxy URL percent-encodes ``.mp4?`` into ``.mp4%3F``, which is
        # exactly the shape the browser has to decode before matching.
        self.assertIn(".mp4%3Flang%3Den", mp4["proxy_url"])


PASARBOKEP_API_JSON = (
    '{"success":true,"data":{"id":1996,"title":"Judul Uji",'
    '"slug":"bokep-indo-judul-uji","sources":['
    '{"type":"ftp","label":"Player 1","embedUrl":'
    '"https://player.sebokep.vip/pasarbokep/NDUtYm9rZXAtaW5kby11cGRhdGUtc2thbmRhbC1mdWxsLWR1cmFzaS1taXNzLWphc21pbmVlYW5zLW5nZW50b3QtZGktZGFwdXI6Nzg0NA"},'
    '{"type":"mxdrop","label":"mxdrop","embedUrl":"https://mxdrop.sx/e/abc"}'
    ']}}'
)

PASARBOKEP_TOKEN = (
    "NDUtYm9rZXAtaW5kby11cGRhdGUtc2thbmRhbC1mdWxsLWR1cmFzaS1taXNzLWphc21pbmVl"
    "YW5zLW5nZW50b3QtZGktZGFwdXI6Nzg0NA"
)


class PasarBokepTests(unittest.TestCase):
    """PasarBokep: HLS manifest derived from the site's own public API."""

    def setUp(self):
        indo_media.reset_state_for_tests()

    def test_token_is_read_from_the_api_sources(self):
        token = indo_media._pasarbokep_play_token(PASARBOKEP_API_JSON)
        self.assertEqual(token, PASARBOKEP_TOKEN)

    def test_token_rejects_short_or_foreign_values(self):
        self.assertEqual(indo_media._pasarbokep_play_token("{}"), "")
        self.assertEqual(
            indo_media._pasarbokep_play_token(
                '{"embedUrl":"https://player.sebokep.vip/pasarbokep/abc"}'
            ),
            "",
        )

    def test_manifest_url_points_at_the_site_cdn(self):
        self.assertEqual(
            indo_media._pasarbokep_manifest(PASARBOKEP_TOKEN),
            "https://cdn.pasarbokep.co/%s/master.m3u8" % PASARBOKEP_TOKEN,
        )

    def test_watch_page_id_is_parsed_from_the_url(self):
        self.assertEqual(
            indo_media._pasarbokep_video_id(
                "https://www.pasarbokep.co/watch/1996/bokep-indo-judul-uji"
            ),
            "1996",
        )
        self.assertEqual(
            indo_media._pasarbokep_video_id("https://www.pasarbokep.co/videos"), ""
        )

    def _fetched(self, url, site):
        if "/api/videos/1996" in url:
            return {"ok": True, "text": PASARBOKEP_API_JSON}
        if "master.m3u8" in url:
            return {"ok": True, "text": "#EXTM3U\n#EXT-X-STREAM-INF:...\n720p/index.m3u8\n"}
        # The release page itself carries no media URL on PasarBokep.
        return {"ok": True, "text": "<html><body>Nasod</body></html>"}

    def test_streams_for_builds_the_manifest_from_the_api(self):
        with patch.object(indo_media.base, "_fetch", side_effect=self._fetched), \
                patch.object(
                    indo_media, "_media_from_markup", return_value=[]
                ) as markup_scan:
            payload = indo_media.streams_for(
                "pasarbokep",
                "https://www.pasarbokep.co/watch/1996/bokep-indo-judul-uji",
            )
        markup_scan.assert_called_once()
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["streams"]), 1)
        stream = payload["streams"][0]
        self.assertEqual(stream["route_hint"], "yt_dlp_candidate")
        self.assertEqual(
            stream["url"], "https://cdn.pasarbokep.co/%s/master.m3u8" % PASARBOKEP_TOKEN
        )
        self.assertIn("site=pasarbokep", stream["proxy_url"])

    def test_stream_is_dropped_when_the_cdn_does_not_serve_it(self):
        def fetched(url, site):
            if "/api/videos/1996" in url:
                return {"ok": True, "text": PASARBOKEP_API_JSON}
            if "master.m3u8" in url:
                return {"ok": False, "code": "http_error", "status": 404}
            return {"ok": True, "text": "<html><body>Nasod</body></html>"}

        with patch.object(indo_media.base, "_fetch", side_effect=fetched), \
                patch.object(indo_media, "_media_from_markup", return_value=[]):
            payload = indo_media.streams_for(
                "pasarbokep",
                "https://www.pasarbokep.co/watch/1996/bokep-indo-judul-uji",
            )
        self.assertEqual(payload["streams"], [])
        self.assertEqual(payload["warnings"][0]["code"], "no_direct_media")

    def test_foreign_media_host_is_not_proxied_for_pasarbokep(self):
        self.assertEqual(
            indo_media.media_allowed(
                "pasarbokep", "https://evil.example.com/%s/master.m3u8" % PASARBOKEP_TOKEN
            ),
            "",
        )
        self.assertEqual(
            indo_media.media_allowed(
                "pasarbokep", "https://cdn.pasarbokep.co/%s/master.m3u8" % PASARBOKEP_TOKEN
            ),
            "https://cdn.pasarbokep.co/%s/master.m3u8" % PASARBOKEP_TOKEN,
        )


class NextWatchSitesTests(unittest.TestCase):
    """Kayatan / LootedPinay share PasarBokep's Next.js API + CDN scheme."""

    KAYATAN_TOKEN = (
        "Nzc0LWlzYW5nLW1hc3dlcnRlbmcta3VtYWctYW5nLW5ha2FkYWxpLXNhLWFuYWstbmkta2Fn"
        "YXdhZDo2MTQ4"
    )
    LOOTED_TOKEN = "MzQzOTA3OjYzNg"
    KAYATAN_API = (
        '{"success":true,"data":{"id":10649,"slug":"judul-kayatan","sources":['
        '{"type":"ftp","label":"Player 1","embedUrl":'
        '"https://player.kayatan.vip/kayatan/%s"},'
        '{"type":"luluvid","label":"LuluV","embedUrl":"https://luluvid.com/e/abc"}'
        ']}}' % KAYATAN_TOKEN
    )
    LOOTED_API = (
        '{"success":true,"data":{"id":5549,"slug":"judul-looted","sources":['
        '{"type":"ftp","label":"Player 1","embedUrl":'
        '"https://vids.lootedpinay.cc/?src=https%%3A%%2F%%2Fcdn.lootedpinay.cc%%2F%s%%2F"}'
        ']}}' % LOOTED_TOKEN
    )

    def setUp(self):
        indo_media.reset_state_for_tests()

    def test_kayatan_token_and_manifest(self):
        self.assertEqual(
            indo_media._next_watch_token(
                self.KAYATAN_API, indo_media._NEXT_WATCH["kayatan"][1]
            ),
            self.KAYATAN_TOKEN,
        )
        self.assertEqual(
            indo_media._next_watch_manifest(self.KAYATAN_TOKEN, "cdn.kayatan.vip"),
            "https://cdn.kayatan.vip/%s/master.m3u8" % self.KAYATAN_TOKEN,
        )

    def test_lootedpinay_token_is_read_from_the_escaped_src_param(self):
        self.assertEqual(
            indo_media._next_watch_token(
                self.LOOTED_API, indo_media._NEXT_WATCH["lootedpinay"][1]
            ),
            self.LOOTED_TOKEN,
        )
        self.assertEqual(
            indo_media._next_watch_manifest(self.LOOTED_TOKEN, "cdn.lootedpinay.cc"),
            "https://cdn.lootedpinay.cc/%s/master.m3u8" % self.LOOTED_TOKEN,
        )

    def test_token_rejects_foreign_players(self):
        for site_id in ("kayatan", "lootedpinay"):
            with self.subTest(site=site_id):
                pattern = indo_media._NEXT_WATCH[site_id][1]
                self.assertEqual(
                    indo_media._next_watch_token(
                        '{"embedUrl":"https://player.evil.example/x/abc1234567"}', pattern
                    ),
                    "",
                )

    def test_streams_for_builds_the_manifest_per_site(self):
        cases = (
            ("kayatan", "https://kayatan.vip/watch/10649/judul-kayatan",
             self.KAYATAN_API, "https://cdn.kayatan.vip/%s/master.m3u8" % self.KAYATAN_TOKEN),
            ("lootedpinay", "https://lootedpinay.ph/watch/5549/judul-looted",
             self.LOOTED_API,
             "https://cdn.lootedpinay.cc/%s/master.m3u8" % self.LOOTED_TOKEN),
        )
        for site_id, page, api_text, expected in cases:
            with self.subTest(site=site_id):
                def fetched(url, site, _api=api_text):
                    if "/api/videos/" in url:
                        return {"ok": True, "text": _api}
                    if "master.m3u8" in url:
                        return {"ok": True, "text": "#EXTM3U\n"}
                    return {"ok": True, "text": "<html></html>"}

                with patch.object(indo_media.base, "_fetch", side_effect=fetched), \
                        patch.object(indo_media, "_media_from_markup", return_value=[]):
                    payload = indo_media.streams_for(site_id, page)
                self.assertTrue(payload["ok"])
                self.assertEqual(len(payload["streams"]), 1)
                stream = payload["streams"][0]
                self.assertEqual(stream["route_hint"], "yt_dlp_candidate")
                self.assertEqual(stream["url"], expected)
                self.assertIn("site=%s" % site_id, stream["proxy_url"])

    def test_media_allowlist_uses_the_cdn_host(self):
        self.assertEqual(
            indo_media.media_allowed(
                "lootedpinay",
                "https://cdn.lootedpinay.cc/%s/master.m3u8" % self.LOOTED_TOKEN,
            ),
            "https://cdn.lootedpinay.cc/%s/master.m3u8" % self.LOOTED_TOKEN,
        )
        # The page host is not a media host.
        self.assertEqual(
            indo_media.media_allowed(
                "lootedpinay",
                "https://lootedpinay.ph/%s/master.m3u8" % self.LOOTED_TOKEN,
            ),
            "",
        )


class SebokepTests(unittest.TestCase):
    """Sebokep: pemersatu.link player config -> drstream HLS manifest."""

    PAGE = (
        '<html><body><div class="video-player">'
        '<iframe src="https://fem.pemersatu.link/e/gn1qbvv3e7ix" allowfullscreen></iframe>'
        '</div></body></html>'
    )
    EMBED = (
        '<script>window.__PLAYER_CONFIG__ = {"playId":"gn1qbvv3e7ix",'
        '"configPath":"\\/e\\/gn1qbvv3e7ix\\/config?_ce=1796649702\\u0026_cs=abc"};</script>'
    )
    CONFIG = (
        '{"title":"X","poster":"https://vid-media-1.drstream.cc/files/480-poster.jpg",'
        '"urls":[{"url":"https://fragment-cdn02.drstream.cc/'
        '08f46efd-9b24-4c9f-bf50-8694e4c684d6/index.m3u8","label":"Main"},'
        '{"url":"https://havenfile.cc/e/IxKVspMugYMY7yOi","label":"Havenfile"},'
        '{"url":"https://voe.sx/e/9dunzeiwnta1","label":"Voe"}]}'
    )
    MANIFEST = (
        "https://fragment-cdn02.drstream.cc/"
        "08f46efd-9b24-4c9f-bf50-8694e4c684d6/index.m3u8"
    )

    def setUp(self):
        indo_media.reset_state_for_tests()

    def test_config_path_is_unescaped(self):
        self.assertEqual(
            indo_media._config_urls(self.EMBED),
            ["/e/gn1qbvv3e7ix/config?_ce=1796649702&_cs=abc"],
        )

    def test_config_media_keeps_only_the_drstream_manifest(self):
        self.assertEqual(
            indo_media._config_media(self.CONFIG, ("drstream.cc",)), [self.MANIFEST]
        )

    def test_streams_for_resolves_the_embedded_player(self):
        def fetched(url, site):
            if "/config" in url:
                return {"ok": True, "text": self.CONFIG}
            if "/e/gn1qbvv3e7ix" in url:
                return {"ok": True, "text": self.EMBED}
            return {"ok": True, "text": self.PAGE}

        with patch.object(indo_media.base, "_fetch", side_effect=fetched):
            payload = indo_media.streams_for(
                "sebokep", "https://www.sebokep.com/judul-sebokep-30377/"
            )
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["streams"]), 1)
        stream = payload["streams"][0]
        self.assertEqual(stream["url"], self.MANIFEST)
        self.assertEqual(stream["route_hint"], "yt_dlp_candidate")
        self.assertIn("site=sebokep", stream["proxy_url"])

    def test_ts_segments_and_manifest_are_proxied(self):
        self.assertEqual(indo_media.media_allowed("sebokep", self.MANIFEST), self.MANIFEST)
        segment = (
            "https://fragment-cdn02.drstream.cc/"
            "08f46efd-9b24-4c9f-bf50-8694e4c684d6/master_001.ts"
        )
        self.assertEqual(indo_media.media_allowed("sebokep", segment), segment)
        unknown = "https://evil.example.com/08f46efd/master_001.ts"
        self.assertEqual(indo_media.media_allowed("sebokep", unknown), "")

    def test_non_drstream_backup_servers_are_dropped(self):
        config = json.dumps({"urls": [
            {"url": "https://havenfile.cc/e/abc", "label": "Havenfile"},
            {"url": "https://voe.sx/e/abc", "label": "Voe"},
        ]})
        self.assertEqual(indo_media._config_media(config, ("drstream.cc",)), [])


class StreamsForTests(unittest.TestCase):
    def setUp(self):
        indo_media.reset_state_for_tests()

    def test_unknown_site_is_rejected(self):
        with self.assertRaises(indo_media.MediaError):
            indo_media.streams_for("unknown_site", "https://example.com/video/x")

    def test_foreign_url_is_rejected(self):
        with self.assertRaises(indo_media.MediaError):
            indo_media.streams_for("bokepking", "https://evil.example.com/x")

    def test_streams_are_returned_for_a_plain_mp4_page(self):
        with patch.object(
            indo_media.base, "_fetch", return_value={"ok": True, "text": PAGE_WITH_SOURCE}
        ):
            payload = indo_media.streams_for(
                "bokepking", "https://bokepking.cam/judul/"
            )
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["streams"]), 1)
        self.assertEqual(payload["warnings"], [])

    def test_page_without_media_reports_an_honest_warning(self):
        with patch.object(
            indo_media.base,
            "_fetch",
            return_value={"ok": True, "text": "<html><body>nada</body></html>"},
        ):
            payload = indo_media.streams_for(
                "bokepking", "https://bokepking.cam/judul/"
            )
        self.assertEqual(payload["streams"], [])
        self.assertEqual(payload["warnings"][0]["code"], "no_direct_media")

    def test_fetch_failure_becomes_a_media_error(self):
        with patch.object(
            indo_media.base, "_fetch", return_value={"ok": False, "code": "timeout"}
        ):
            with self.assertRaises(indo_media.MediaError):
                indo_media.streams_for("bokepking", "https://bokepking.cam/judul/")

    def test_player_config_route_extracts_hls(self):
        calls = []

        def fake_fetch(url, site):
            calls.append(url)
            if url == "https://drbokep18.org/video1/x/":
                return {"ok": True, "text": PAGE_WITH_EMBED}
            if url == "https://fem.pemersatu.link/e/k9q7h8x5dh35":
                return {"ok": True, "text": EMBED_HTML}
            if "config" in url:
                return {"ok": True, "text": CONFIG_JSON}
            return {"ok": False, "code": "network"}

        with patch.object(indo_media.base, "_fetch", side_effect=fake_fetch):
            payload = indo_media.streams_for(
                "drbokep18", "https://drbokep18.org/video1/x/"
            )
        self.assertEqual(len(payload["streams"]), 1)
        self.assertTrue(payload["streams"][0]["url"].endswith("index.m3u8"))
        self.assertTrue(any("config" in url for url in calls))

    def test_repeat_call_is_cached(self):
        with patch.object(
            indo_media.base, "_fetch", return_value={"ok": True, "text": PAGE_WITH_SOURCE}
        ) as mocked:
            indo_media.streams_for("bokepking", "https://bokepking.cam/judul/")
            second = indo_media.streams_for("bokepking", "https://bokepking.cam/judul/")
        self.assertEqual(mocked.call_count, 1)
        self.assertTrue(second["cached"])


class RouteTests(unittest.TestCase):
    def setUp(self):
        import app as app_module
        import routes_adult

        self.client = app_module.app.test_client()
        indo_media.reset_state_for_tests()
        routes_adult._reset_manual_rate_limit()

    def test_route_requires_a_registered_site(self):
        response = self.client.get(
            "/api/adult/indo-site/streams?site=nope&url=https://evil.example.com/x"
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])

    def test_route_returns_streams(self):
        with patch.object(
            indo_media.base, "_fetch", return_value={"ok": True, "text": PAGE_WITH_SOURCE}
        ):
            response = self.client.get(
                "/api/adult/indo-site/streams?site=bokepking&url=https://bokepking.cam/judul/"
            )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(len(body["streams"]), 1)


class SiteRegistryTests(unittest.TestCase):
    def test_direct_media_flag_matches_the_media_policy(self):
        import indo_sites

        for site_id in indo_media.SUPPORTED_SITE_IDS:
            with self.subTest(site=site_id):
                self.assertTrue(indo_sites.SITE_BY_ID[site_id]["direct_media"])

    def test_websitebokep_and_indoav_are_supported_direct_media(self):
        import indo_sites

        for site_id in ("websitebokep", "indoav"):
            with self.subTest(site=site_id):
                self.assertTrue(indo_sites.SITE_BY_ID[site_id]["direct_media"])
                self.assertIn(site_id, indo_media.SUPPORTED_SITE_IDS)

    def test_rc4_js_decodes_known_key(self):
        raw = "rqpSaEddZ156f342cjwOD8vc4/SYtI0ILIo5UUj45apkqA06FzRKvr92GErrdKGZozMV1L52EueOl7B7yO1efjk8uBhSzLOf"
        decoded = indo_media._decode_rc4_embed_key(raw)
        self.assertEqual(decoded, "AD()*@Eak2930:F><AFZxmvnyucnf03-=+!@%(^_#%&)$*(%akhad")


if __name__ == "__main__":
    unittest.main()
