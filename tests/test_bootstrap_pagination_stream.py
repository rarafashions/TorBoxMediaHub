"""Bootstrap pagination and stable /stream redirect contracts."""

import unittest
from unittest.mock import patch
from urllib.parse import quote

import app as tbh
import playlist_service as ps
import routes_discovery
import routes_media


ITEM = {
    "id": 3,
    "title": "Contoh",
    "unique_key": "local:C:\\Media\\Contoh Film.mp4",
    "source_type": "local",
    "file_name": "Contoh Film.mp4",
}


class BootstrapPaginationTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def _get(self, query="", items=None, total=0, query_mock=None):
        items = items or []
        with patch.object(routes_discovery.db, "verify_subtitle_files"), \
                patch.object(routes_discovery.db, "query_media_items", side_effect=query_mock) as query_spy, \
                patch.object(routes_discovery.db, "count_media_items", return_value=total) as count, \
                patch.object(routes_discovery.db, "get_telemetry_stats", return_value={}), \
                patch.object(routes_discovery.db, "get_all_playlists", return_value=[]), \
                patch.object(routes_discovery.db, "get_media_tombstone_marks", return_value=[]), \
                patch.object(routes_discovery, "_attach_subtitle_track_summaries", create=True), \
                patch.object(routes_discovery.TASK_MGR, "status", return_value={}), \
                patch.object(routes_discovery, "_get_environment_info", return_value={}):
            body = self.client.get("/api/bootstrap" + query).get_json()
        return body, query_spy, count

    def test_limit_and_offset_page_the_catalog(self):
        rows = [dict(ITEM, id=i) for i in range(10, 15)]
        body, query, count = self._get(
            "?playlist_scope=all&limit=5&offset=10",
            query_mock=lambda **kwargs: rows,
            total=42,
        )
        self.assertEqual(query.call_args.kwargs["limit"], 5)
        self.assertEqual(query.call_args.kwargs["offset"], 10)
        count.assert_called_once()
        self.assertEqual(body["total"], 42)
        self.assertEqual(body["offset"], 10)
        self.assertEqual(body["has_more"], True)
        self.assertEqual(body["next_offset"], 15)
        self.assertEqual(len(body["items"]), 5)

    def test_tail_page_reports_no_more(self):
        rows = [dict(ITEM, id=i) for i in (40, 41)]
        body, _query, _count = self._get(
            "?playlist_scope=all&limit=5&offset=40",
            query_mock=lambda **kwargs: rows,
            total=42,
        )
        self.assertEqual(body["has_more"], False)
        self.assertIsNone(body["next_offset"])

    def test_unpaged_bootstrap_keeps_legacy_shape(self):
        rows = [dict(ITEM, id=1)]
        body, query, count = self._get("?playlist_scope=all", query_mock=lambda **kwargs: rows)
        self.assertIsNone(query.call_args.kwargs["limit"])
        self.assertEqual(query.call_args.kwargs["offset"], 0)
        count.assert_not_called()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["has_more"], False)

    def test_limit_is_clamped_to_500(self):
        _body, query, count = self._get(
            "?playlist_scope=all&limit=9999",
            query_mock=lambda **kwargs: [],
            total=0,
        )
        self.assertEqual(query.call_args.kwargs["limit"], 500)
        count.assert_called_once()


class StreamRedirectTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_local_media_redirects_to_range_stream(self):
        with patch.object(routes_media.db, "get_media_item", return_value=dict(ITEM)):
            res = self.client.get("/stream/id/3")
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["Location"].endswith("/api/media/3/stream"))

    def test_redirect_is_never_cached(self):
        with patch.object(routes_media.db, "get_media_item", return_value=dict(ITEM)):
            res = self.client.get("/stream/id/3")
        self.assertIn("no-store", res.headers.get("Cache-Control", ""))

    def test_id_route_unknown_media_is_404(self):
        with patch.object(routes_media.db, "get_media_item", return_value=None):
            res = self.client.get("/stream/id/999")
        self.assertEqual(res.status_code, 404)

    def test_legacy_key_route_still_resolves(self):
        with patch.object(routes_media.db, "get_media_item_by_unique_key", return_value=dict(ITEM)):
            res = self.client.get("/stream/" + quote(ITEM["unique_key"], safe=""))
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["Location"].endswith("/api/media/3/stream"))

    def test_non_http_target_is_rejected(self):
        # A poisoned/stale row must not turn /stream into an open redirect.
        item = dict(ITEM, source_type="cloud", unique_key="torbox:torrent:1:2",
                    torbox_item_id=1, torbox_file_id=2, stream_url="javascript:alert(1)")
        with patch.object(routes_media.db, "get_media_item", return_value=item), \
                patch.object(routes_media.db, "get_settings", return_value={"torbox_api_key": ""}):
            res = self.client.get("/stream/id/3")
        self.assertEqual(res.status_code, 502)

    def test_cloud_media_resolves_a_fresh_signed_url(self):
        item = dict(ITEM, source_type="cloud", unique_key="torbox:torrent:1:2",
                    torbox_kind="torrent", torbox_item_id=1, torbox_file_id=2,
                    stream_url="https://cdn.example/old")
        with patch.object(routes_media.db, "get_media_item_by_unique_key", return_value=item), \
                patch.object(routes_media.db, "get_settings", return_value={"torbox_api_key": "KEY"}), \
                patch.object(routes_media, "_request_torbox_stream_url", return_value="https://cdn.example/fresh") as resolver:
            res = self.client.get("/stream/torbox%3Atorrent%3A1%3A2")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.headers["Location"], "https://cdn.example/fresh")
        resolver.assert_called_once_with("KEY", "torrent", "1", "2")

    def test_cloud_media_falls_back_to_stored_url(self):
        item = dict(ITEM, source_type="cloud", unique_key="torbox:torrent:1:2",
                    torbox_kind="torrent", torbox_item_id=1, torbox_file_id=2,
                    stream_url="https://cdn.example/stored")
        with patch.object(routes_media.db, "get_media_item_by_unique_key", return_value=item), \
                patch.object(routes_media.db, "get_settings", return_value={"torbox_api_key": "KEY"}), \
                patch.object(routes_media, "_request_torbox_stream_url", return_value=None):
            res = self.client.get("/stream/torbox%3Atorrent%3A1%3A2")
        self.assertEqual(res.status_code, 302)
        self.assertEqual(res.headers["Location"], "https://cdn.example/stored")

    def test_unknown_key_is_404(self):
        with patch.object(routes_media.db, "get_media_item_by_unique_key", return_value=None):
            res = self.client.get("/stream/tidak-ada")
        self.assertEqual(res.status_code, 404)

    def test_cloud_without_any_url_is_502(self):
        item = dict(ITEM, source_type="cloud", unique_key="torbox:torrent:1:2",
                    torbox_kind="torrent", torbox_item_id=1, torbox_file_id=2,
                    stream_url="")
        with patch.object(routes_media.db, "get_media_item_by_unique_key", return_value=item), \
                patch.object(routes_media.db, "get_settings", return_value={"torbox_api_key": ""}):
            res = self.client.get("/stream/torbox%3Atorrent%3A1%3A2")
        self.assertEqual(res.status_code, 502)


class RemoteM3UTests(unittest.TestCase):
    def test_remote_playlist_uses_stable_redirect_urls(self):
        cloud = {
            "id": 8,
            "unique_key": "torbox:torrent:10:20",
            "source_type": "cloud",
            "torbox_item_id": 10,
            "torbox_file_id": 20,
            "file_name": "Cloud.mkv",
            "title": "Cloud",
        }
        with patch.object(ps.db, "get_settings", return_value={"torbox_api_key": "KEY"}), \
                patch.object(ps, "_request_torbox_stream_url", side_effect=AssertionError("must not resolve")):
            content, skipped = ps._generate_m3u_content(
                "Campur", [dict(ITEM), cloud], remote_base_url="http://192.168.1.8:8080/"
            )
        uris = [line for line in content.splitlines() if line and not line.startswith("#")]
        self.assertEqual(skipped, 0)
        self.assertEqual(len(uris), 2)
        # Opaque id form: no local file path or import key leaks into the M3U.
        self.assertEqual(uris[0], "http://192.168.1.8:8080/stream/id/3")
        self.assertEqual(uris[1], "http://192.168.1.8:8080/stream/id/8")
        self.assertNotIn("C:", uris[0])
        self.assertNotIn("local", uris[0])

    def test_remote_playlist_falls_back_to_key_without_id(self):
        item = dict(ITEM)
        item.pop("id")
        with patch.object(ps.db, "get_settings", return_value={"torbox_api_key": ""}):
            content, skipped = ps._generate_m3u_content(
                "TanpaId", [item], remote_base_url="http://192.168.1.8:8080"
            )
        uris = [line for line in content.splitlines() if line and not line.startswith("#")]
        self.assertEqual(skipped, 0)
        self.assertTrue(uris[0].startswith("http://192.168.1.8:8080/stream/"))

    def test_local_playlist_file_keeps_direct_paths(self):
        item = dict(ITEM, file_path="C:\\Media\\Contoh Film.mp4")
        with patch.object(ps.db, "get_settings", return_value={"torbox_api_key": ""}):
            content, skipped = ps._generate_m3u_content("Lokal", [item], remote_base_url=None)
        uris = [line for line in content.splitlines() if line and not line.startswith("#")]
        self.assertEqual(skipped, 0)
        self.assertEqual(uris, ["C:\\Media\\Contoh Film.mp4"])


class StreamMetricsTests(unittest.TestCase):
    """The metrics hook must never drain a streamed body to measure it."""

    def test_metrics_hook_reads_content_length_without_consuming_stream(self):
        # Flask runs ``after_request`` before the body is sent. Calling
        # ``calculate_content_length()`` there drains a generator response into
        # memory first, so a proxied video would only reach the client after the
        # whole upstream file had been buffered (measured: 1s TTFB -> 178ms).
        import time
        from flask import Response

        consumed = []

        def pump():
            for _ in range(5):
                consumed.append(1)
                time.sleep(0.01)
                yield b"z" * 1024

        with tbh.app.test_request_context("/api/adult/indo-site/stream"):
            response = Response(pump(), mimetype="video/mp4")
            # Reproduce exactly what the hook does.
            length = response.content_length
            self.assertIsNone(length)
            self.assertEqual(consumed, [], "reading the length must not consume the generator")
            self.assertTrue(response.is_streamed)
            # The old implementation drained the body; prove the generator is
            # still intact and only then measure it.
            body = b"".join(response.response)
            self.assertEqual(len(body), 5 * 1024)

    def test_api_metrics_never_use_calculate_content_length(self):
        import inspect

        source = inspect.getsource(tbh._api_response_metrics)
        # Ignore commentary: only real call sites matter.
        code_lines = [
            line for line in source.splitlines()
            if line.strip() and not line.strip().startswith("#")
        ]
        code = "\n".join(code_lines)
        self.assertIn("response.content_length", code)
        self.assertNotIn("calculate_content_length", code)


if __name__ == "__main__":
    unittest.main()