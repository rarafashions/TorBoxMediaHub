"""Tests for the Indonesian site media proxy and playback route.

The proxy exists only because the resolvable sites' CDNs send no CORS
headers.  These tests pin the two properties that keep it safe: every
request is validated against a site's media allowlist, and HLS playlists
are rewritten so segments flow through the proxy too.
"""

import unittest
from unittest.mock import patch

import app as tbh
import indo_media
import indo_play


MANIFEST = """#EXTM3U
#EXT-X-VERSION:3
#EXT-X-TARGETDURATION:10
#EXT-X-MEDIA-SEQUENCE:0
#EXT-X-PLAYLIST-TYPE:VOD
#EXTINF:10.094578,
segment_0.ts
#EXTINF:9.788689,
segment_1.ts
#EXT-X-ENDLIST
"""

MASTER = """#EXTM3U
#EXT-X-STREAM-INF:BANDWIDTH=325744,RESOLUTION=272x480
master_480p.m3u8
"""


class RewriteManifestTests(unittest.TestCase):
    def test_segments_are_routed_through_the_proxy(self):
        out = indo_play.rewrite_manifest(
            "kingbokep",
            "https://stream.kingbokep.video/judul/playlist.m3u8",
            MANIFEST,
        )
        self.assertIn("/api/adult/indo-site/stream?site=kingbokep&url=", out)
        self.assertIn("segment_0.ts", out)
        # The relative segment is resolved against the playlist URL first.
        self.assertIn(
            "https%3A%2F%2Fstream.kingbokep.video%2Fjudul%2Fsegment_0.ts", out
        )
        # Tags are preserved untouched.
        self.assertIn("#EXT-X-TARGETDURATION:10", out)
        self.assertIn("#EXT-X-ENDLIST", out)

    def test_variant_playlist_is_rewritten(self):
        out = indo_play.rewrite_manifest(
            "drbokep18",
            "https://fragment.drstream.cc/abc/index.m3u8",
            MASTER,
        )
        self.assertIn("#EXT-X-STREAM-INF", out)
        self.assertIn("/api/adult/indo-site/stream?site=drbokep18&url=", out)
        self.assertIn("master_480p.m3u8", out)

    def test_uri_attributes_are_rewritten(self):
        manifest = (
            '#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="sub",'
            'URI="https://stream.kingbokep.video/judul/sub.m3u8"\n'
        )
        out = indo_play.rewrite_manifest(
            "kingbokep", "https://stream.kingbokep.video/judul/playlist.m3u8", manifest
        )
        self.assertIn("/api/adult/indo-site/stream?site=kingbokep&url=", out)

    def test_off_allowlist_uri_is_left_alone(self):
        out = indo_play.rewrite_manifest(
            "kingbokep",
            "https://stream.kingbokep.video/judul/playlist.m3u8",
            "https://evil.example.com/a.ts\n",
        )
        self.assertIn("https://evil.example.com/a.ts", out)



class StreamPathTests(unittest.TestCase):
    def test_proxy_path_is_exposed_on_each_stream_card(self):
        card = indo_media._stream_card(
            "kingbokep", "Judul", "https://stream.kingbokep.video/judul/a.m3u8"
        )
        self.assertEqual(
            card["proxy_url"],
            indo_media.stream_path("kingbokep", "https://stream.kingbokep.video/judul/a.m3u8"),
        )
        self.assertTrue(card["proxy_url"].startswith("/api/adult/indo-site/stream?site=kingbokep"))

    def test_foreign_media_has_no_proxy_path(self):
        self.assertEqual(
            indo_media.stream_path("kingbokep", "https://evil.example.com/a.m3u8"), ""
        )

    def test_private_and_plain_http_media_are_rejected(self):
        for url in (
            "http://stream.kingbokep.video/a.m3u8",
            "https://127.0.0.1/a.m3u8",
            "https://localhost/a.m3u8",
        ):
            with self.subTest(url=url):
                self.assertEqual(indo_media.stream_path("kingbokep", url), "")


class ProxyRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_route_exists_and_is_get_only(self):
        rules = [
            rule for rule in tbh.app.url_map.iter_rules()
            if rule.rule == "/api/adult/indo-site/stream"
        ]
        self.assertEqual(len(rules), 1)
        self.assertEqual(set(rules[0].methods) - {"HEAD", "OPTIONS"}, {"GET"})

    def test_url_outside_the_site_allowlist_is_forbidden(self):
        response = self.client.get(
            "/api/adult/indo-site/stream?site=kingbokep&url=https%3A%2F%2Fevil.example.com%2Fa.ts"
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.get_json()["ok"])

    def test_unknown_site_is_forbidden(self):
        response = self.client.get(
            "/api/adult/indo-site/stream?site=nosite&url=https%3A%2F%2Fstream.kingbokep.video%2Fa.ts"
        )
        self.assertEqual(response.status_code, 403)

    def test_manifest_is_served_as_hls_with_rewritten_segments(self):
        with patch.object(
            indo_play,
            "_fetch",
            return_value=_FakeResponse(200, "application/vnd.apple.mpegurl", MANIFEST.encode("utf-8")),
        ):
            response = self.client.get(
                "/api/adult/indo-site/stream?site=kingbokep&url="
                "https%3A%2F%2Fstream.kingbokep.video%2Fjudul%2Fplaylist.m3u8"
            )
        self.assertEqual(response.status_code, 200)
        self.assertIn("mpegurl", response.headers.get("Content-Type", ""))
        body = response.get_data(as_text=True)
        self.assertIn("/api/adult/indo-site/stream?site=kingbokep&url=", body)
        self.assertNotIn("\nsegment_0.ts\n", body)

    def test_progressive_media_forwards_range_headers(self):
        with patch.object(
            indo_play,
            "_fetch",
            return_value=_FakeResponse(
                206, "video/mp2t", b"abc", extra={"Content-Range": "bytes 0-2/100"}
            ),
        ):
            response = self.client.get(
                "/api/adult/indo-site/stream?site=kingbokep&url="
                "https%3A%2F%2Fstream.kingbokep.video%2Fjudul%2Fsegment_0.ts"
            )
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers.get("Content-Range"), "bytes 0-2/100")
        self.assertEqual(response.headers.get("Accept-Ranges"), "bytes")

    def test_ts_segment_with_generic_octet_stream_is_normalised(self):
        with patch.object(
            indo_play,
            "_fetch",
            return_value=_FakeResponse(206, "application/octet-stream", b"abc"),
        ):
            response = self.client.get(
                "/api/adult/indo-site/stream?site=sebokep&url="
                "https%3A%2F%2Ffragment-cdn02.drstream.cc%2Fuid%2Fmaster_001.ts"
            )
        self.assertEqual(response.status_code, 206)
        self.assertEqual(response.headers.get("Content-Type"), "video/mp2t")


class _FakeResponse:
    def __init__(self, status, content_type, body, extra=None):
        self.status_code = status
        self._body = body
        self.headers = {"Content-Type": content_type}
        if extra:
            self.headers.update(extra)
        self.closed = False

    def iter_content(self, chunk_size):
        yield self._body

    def close(self):
        self.closed = True


if __name__ == "__main__":
    unittest.main()
