"""Tests for the pasted-link resolver used by the Smart Indo Finder."""

import unittest
from unittest.mock import patch

import app as app_module
import link_resolver


HOSTERS = ["Facebook", "Terabox", "Mediafire", "DailyMotion", "Pixeldrain", "GoFile"]


class FakeStreamResponse:
    def __init__(self, status_code=200, body=b"", headers=None, encoding="utf-8"):
        self.status_code = status_code
        self._body = body
        self.headers = headers or {"Content-Type": "text/html; charset=utf-8"}
        self.encoding = encoding
        self.url = ""

    def iter_content(self, chunk_size=65536):
        for index in range(0, len(self._body), chunk_size):
            yield self._body[index:index + chunk_size]

    def close(self):
        pass


class NormaliseUrlTests(unittest.TestCase):
    def test_accepts_public_https(self):
        self.assertEqual(
            link_resolver.normalise_url("https://www.facebook.com/watch/?v=1#top"),
            "https://www.facebook.com/watch/?v=1",
        )

    def test_inserts_scheme_for_bare_domain(self):
        self.assertEqual(
            link_resolver.normalise_url("terabox.com/s/abc"),
            "https://terabox.com/s/abc",
        )

    def test_rejects_private_and_local(self):
        for url in (
            "http://127.0.0.1/video",
            "http://localhost/video",
            "http://10.0.0.5/video",
            "https://rt-openclaw.roxxy-tech.com/hls/index.m3u8",
            "https://user:pass@example.com/video",
            "javascript:alert(1)",
            "ftp://example.com/video",
        ):
            with self.subTest(url=url):
                with self.assertRaises(link_resolver.LinkResolveError):
                    link_resolver.normalise_url(url)


class HosterMappingTests(unittest.TestCase):
    def test_known_hint_maps_to_hoster_label(self):
        verdict = link_resolver.hoster_for("www.facebook.com", HOSTERS)
        self.assertEqual(verdict["label"], "Facebook")
        self.assertTrue(verdict["supported"])

    def test_label_fallback_uses_registrable_name(self):
        verdict = link_resolver.hoster_for("www.mediafire.com", HOSTERS)
        self.assertEqual(verdict["label"], "Mediafire")
        self.assertTrue(verdict["supported"])

    def test_unknown_host_is_not_supported(self):
        verdict = link_resolver.hoster_for("unknown-host.example", HOSTERS)
        self.assertEqual(verdict["label"], "")
        self.assertFalse(verdict["supported"])

    def test_missing_hoster_list_keeps_label_without_claiming_support(self):
        verdict = link_resolver.hoster_for("www.terabox.com", [])
        self.assertEqual(verdict["label"], "Terabox")
        self.assertFalse(verdict["supported"])


class ResolveTests(unittest.TestCase):
    def setUp(self):
        link_resolver.reset_state_for_tests()

    def _html(self, title="Video Indo", image="https://cdn.example.com/p.jpg"):
        return (
            "<html><head>"
            f'<meta property="og:title" content="{title}">'
            f'<meta property="og:image" content="{image}">'
            '<meta property="og:description" content="Deskripsi halaman.">'
            '<meta property="og:video:duration" content="95">'
            "</head><body></body></html>"
        ).encode("utf-8")

    def test_reads_open_graph_metadata(self):
        fake = FakeStreamResponse(200, self._html())
        with patch.object(link_resolver.HTTP_SESSION, "get", return_value=fake) as mocked:
            payload = link_resolver.resolve("https://www.facebook.com/watch/?v=1", HOSTERS)

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["title"], "Video Indo")
        self.assertEqual(payload["poster"], "https://cdn.example.com/p.jpg")
        self.assertEqual(payload["duration_sec"], 95)
        self.assertEqual(payload["kind"], "page")
        self.assertTrue(payload["hoster"]["supported"])
        self.assertEqual(mocked.call_args.kwargs["allow_redirects"], False)

    def test_second_call_is_cached(self):
        fake = FakeStreamResponse(200, self._html())
        with patch.object(link_resolver.HTTP_SESSION, "get", return_value=fake) as mocked:
            link_resolver.resolve("https://dailymotion.com/video/x1", HOSTERS)
            cached = link_resolver.resolve("https://dailymotion.com/video/x1", HOSTERS)
        self.assertEqual(mocked.call_count, 1)
        self.assertTrue(cached["cached"])

    def test_redirect_to_other_host_recomputes_hoster(self):
        redirect = FakeStreamResponse(302, b"", headers={"Location": "https://www.mediafire.com/file/x"})
        page = FakeStreamResponse(200, self._html())
        with patch.object(link_resolver.HTTP_SESSION, "get", side_effect=[redirect, page]):
            payload = link_resolver.resolve("https://shorted.example/go", HOSTERS)
        self.assertEqual(payload["url"], "https://www.mediafire.com/file/x")
        self.assertEqual(payload["hoster"]["label"], "Mediafire")

    def test_redirect_to_private_host_is_rejected(self):
        redirect = FakeStreamResponse(302, b"", headers={"Location": "http://127.0.0.1/admin"})
        with patch.object(link_resolver.HTTP_SESSION, "get", return_value=redirect):
            with self.assertRaises(link_resolver.LinkResolveError):
                link_resolver.resolve("https://public.example/go", HOSTERS)

    def test_login_wall_is_reported_not_hidden(self):
        body = b"<html><body>Log in to continue</body></html>"
        fake = FakeStreamResponse(200, body)
        with patch.object(link_resolver.HTTP_SESSION, "get", return_value=fake):
            payload = link_resolver.resolve("https://www.facebook.com/watch/?v=2", HOSTERS)
        self.assertTrue(payload["login_wall"])
        self.assertIn("login", payload["note"].lower())

    def test_blocked_site_raises(self):
        fake = FakeStreamResponse(403, b"<html>blocked</html>")
        with patch.object(link_resolver.HTTP_SESSION, "get", return_value=fake):
            with self.assertRaises(link_resolver.LinkResolveError):
                link_resolver.resolve("https://www.facebook.com/watch/?v=3", HOSTERS)

    def test_direct_media_link_is_not_downloaded(self):
        with patch.object(link_resolver.HTTP_SESSION, "get") as mocked:
            payload = link_resolver.resolve("https://cdn.example.com/video/My_Clip.mp4", HOSTERS)
        mocked.assert_not_called()
        self.assertEqual(payload["kind"], "media")
        self.assertEqual(payload["title"], "My Clip")


class ToItemTests(unittest.TestCase):
    def test_item_shape_matches_finder_card(self):
        payload = {
            "url": "https://www.facebook.com/watch/?v=9",
            "host": "www.facebook.com",
            "title": "Judul",
            "poster": "https://cdn.example.com/p.jpg",
            "duration_sec": 30,
            "hoster": {"label": "Facebook", "supported": True},
            "kind": "page",
            "note": "catatan",
        }
        item = link_resolver.to_item(payload)
        self.assertEqual(item["provider"], "link")
        self.assertEqual(item["page_url"], payload["url"])
        self.assertEqual(item["site_label"], "Facebook")
        self.assertTrue(item["webdl_supported"])
        self.assertEqual(item["category"] if "category" in item else item["content"], "indo")


class LinkRouteTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        link_resolver.reset_state_for_tests()
        app_module.routes_adult._reset_manual_rate_limit()
        app_module._WEB_DL_HOSTERS_CACHE.update(
            {"names": list(HOSTERS), "fetched_at": 9_999_999_999.0, "error": ""}
        )
        app_module._WEB_DL_SUBMIT_TIMES.clear()
        app_module._WEB_DL_RECENT_LINKS.clear()

    def tearDown(self):
        app_module._WEB_DL_SUBMIT_TIMES.clear()
        app_module._WEB_DL_RECENT_LINKS.clear()
        app_module._WEB_DL_HOSTERS_CACHE.update({"names": [], "fetched_at": 0.0, "error": ""})

    def test_resolve_endpoint_returns_item(self):
        fake = FakeStreamResponse(200, b'<html><head><meta property="og:title" content="Halo"></head></html>')
        with patch.object(link_resolver.HTTP_SESSION, "get", return_value=fake):
            response = self.client.post(
                "/api/adult/link/resolve", json={"url": "https://www.facebook.com/watch/?v=4"}
            )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["item"]["title"], "Halo")
        self.assertEqual(body["item"]["provider"], "link")

    def test_resolve_endpoint_rejects_private_host(self):
        response = self.client.post(
            "/api/adult/link/resolve", json={"url": "http://169.254.169.254/latest/meta-data"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])

    def test_webdl_endpoint_rejects_unknown_hoster(self):
        fake_page = FakeStreamResponse(
            200, b'<html><head><meta property="og:title" content="Unknown Host"></head></html>'
        )
        with patch.object(link_resolver.HTTP_SESSION, "get", return_value=fake_page):
            response = self.client.post(
                "/api/adult/link/webdl", json={"url": "https://www.example.org/watch/1"}
            )
        self.assertEqual(response.status_code, 400)
        body = response.get_json()
        self.assertFalse(body["ok"])
        self.assertIn("not supported by TorBox WebDL", body["error"])

    def test_webdl_endpoint_submits_page_url(self):
        fake_page = FakeStreamResponse(
            200, b'<html><head><meta property="og:title" content="WebDL Item"></head></html>'
        )
        posted = {}

        class FakeResp:
            status_code = 200
            content = b'{"success": true, "data": {"webdownload_id": 5}, "detail": "queued"}'

            def json(self):
                return {"success": True, "data": {"webdownload_id": 5}, "detail": "queued"}

        def fake_post(url, headers=None, files=None, timeout=None):
            posted["files"] = files
            return FakeResp()

        with patch.object(link_resolver.HTTP_SESSION, "get", return_value=fake_page), patch.object(
            app_module.db, "get_settings", return_value={"torbox_api_key": "test-key"}
        ), patch.object(app_module.meta_eng.HTTP_SESSION, "post", side_effect=fake_post), patch.object(
            app_module.TORBOX_MONITOR, "track"
        ) as track:
            response = self.client.post(
                "/api/adult/link/webdl", json={"url": "https://www.facebook.com/watch/?v=5"}
            )

        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["page_url"], "https://www.facebook.com/watch/?v=5")
        self.assertTrue(track.called)
        submitted = dict(posted["files"])
        self.assertEqual(submitted["link"][1], "https://www.facebook.com/watch/?v=5")


if __name__ == "__main__":
    unittest.main()
