import json
import subprocess
import unittest
from unittest.mock import patch

import builtin_inspection as inspection


class BuiltinInspectionTests(unittest.TestCase):
    @patch("builtin_inspection.platform_support.resolve_executable", return_value="ffprobe")
    @patch("builtin_inspection.subprocess.run")
    def test_inventories_all_embedded_tracks_and_artwork(self, run, _executable):
        run.return_value.returncode = 0
        run.return_value.stdout = json.dumps({
            "format": {"duration": "60", "tags": {"title": "Sample"}},
            "streams": [
                {"index": 1, "codec_type": "subtitle", "tags": {"language": "eng"}},
                {"index": 2, "codec_type": "subtitle", "tags": {"language": "fra"}},
                {"index": 3, "codec_type": "subtitle", "tags": {"language": "eng"}, "disposition": {"forced": 1}},
                {"index": 4, "codec_type": "attachment", "tags": {"filename": "cover.png"}},
            ],
        })
        result = inspection.inspect_target("fixture")
        self.assertEqual(run.call_args.kwargs["encoding"], "utf-8")
        self.assertEqual(run.call_args.kwargs["errors"], "replace")
        self.assertEqual(result["metadata"]["title"], "Sample")
        self.assertEqual([t["stream_index"] for t in result["subtitles"]], [1, 2, 3])
        self.assertEqual(result["artwork"][0]["stream_index"], 4)
        self.assertEqual(len(inspection.compatible_tracks(result)), 2)

    @patch("builtin_inspection.platform_support.resolve_executable", return_value="ffprobe")
    @patch("builtin_inspection.subprocess.run", side_effect=subprocess.TimeoutExpired("ffprobe", 20))
    def test_timeout_is_not_reported_as_empty_success(self, _run, _executable):
        self.assertEqual(inspection.inspect_target("fixture")["status"], "failed")

    @patch("builtin_inspection.time.sleep")
    @patch("builtin_inspection.inspect_target")
    @patch("subtitle_engine._get_torbox_temp_stream_url", side_effect=["first", "fresh"])
    def test_cloud_retry_uses_fresh_link_after_probe_failure(self, url, probe, _sleep):
        probe.side_effect = [{"status": "failed"}, {"status": "complete"}]
        result, target = inspection.inspect_cloud({}, "key")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(target, "fresh")
        self.assertEqual(url.call_count, 2)

    @patch("builtin_inspection.inspect_target")
    @patch("subtitle_engine._get_torbox_temp_stream_url", return_value="https://example.test/video")
    def test_timed_out_cloud_probe_can_recover_via_bounded_relay(self, _url, probe):
        from contextlib import contextmanager
        @contextmanager
        def relay(_target):
            yield "http://127.0.0.1:1234/capability"
        probe.side_effect = [{"status": "failed", "reason": "Media probe timed out"},
                             {"status": "complete"}]
        with patch("builtin_cover_proxy.cover_range_proxy", relay):
            result, target = inspection.inspect_cloud({}, "key", timeout=1)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(target, "https://example.test/video")
        self.assertEqual(probe.call_count, 2)

    @patch("builtin_inspection.time.sleep")
    @patch("builtin_inspection._fetch_torbox_file_once", side_effect=[None, b"details"])
    def test_cloud_nfo_retry_uses_new_fetch(self, fetch, _sleep):
        self.assertEqual(inspection.fetch_torbox_file({}, "1", "key"), b"details")
        self.assertEqual(fetch.call_count, 2)

    @patch("builtin_inspection.platform_support.resolve_executable", return_value="ffprobe")
    @patch("builtin_inspection.subprocess.run")
    def test_probe_error_does_not_expose_signed_url(self, run, _executable):
        run.return_value.returncode = 1
        run.return_value.stderr = "HTTP error 403 https://example.test/file?token=secret"
        result = inspection.inspect_target("fixture")
        self.assertEqual(result["reason"], "Cloud stream access was denied or expired")
        self.assertNotIn("secret", str(result))

    @patch("builtin_inspection.time.sleep")
    @patch("builtin_inspection.inspect_target")
    @patch("subtitle_engine._get_torbox_temp_stream_url", side_effect=["a", "b", "c"])
    def test_cloud_rate_limit_has_bounded_backoff(self, _url, probe, sleep):
        probe.side_effect = [
            {"status": "failed", "reason": "Cloud service rate limit reached"},
            {"status": "failed", "reason": "Cloud service rate limit reached"},
            {"status": "complete"},
        ]
        result, _ = inspection.inspect_cloud({}, "key")
        self.assertEqual(result["status"], "complete")
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [5, 10])

    def test_nfo_parser_rejects_entities_and_oversized_files(self):
        self.assertEqual(inspection.parse_nfo_bytes(b"<movie><title>Example</title></movie>")["metadata"]["title"], "Example")
        self.assertEqual(inspection.parse_nfo_bytes(b"Plain text details")["metadata"]["notes"], "Plain text details")
        self.assertEqual(inspection.parse_nfo_bytes(b"<broken")["status"], "failed")
        self.assertEqual(inspection.parse_nfo_bytes(b"<!DOCTYPE movie><movie/>")["status"], "failed")
        self.assertEqual(inspection.parse_nfo_bytes("<!DOCTYPE movie><movie/>".encode("utf-16"))["status"], "failed")
        self.assertEqual(inspection.parse_nfo_bytes(b"x" * (1024 * 1024 + 1))["status"], "too_large")

    @patch("subtitle_engine._get_torbox_temp_stream_url", return_value="http://127.0.0.1/private")
    @patch("dns_pin.fetch_response")
    def test_torbox_file_rejects_private_network(self, fetch, _url):
        self.assertIsNone(inspection.fetch_torbox_file({"source_type": "cloud"}, "3", "fixture"))
        fetch.assert_not_called()

    def test_rejects_invalid_embedded_stream_index(self):
        with patch("builtin_inspection.platform_support.resolve_executable", return_value="ffmpeg"):
            with patch("builtin_inspection.subprocess.run") as run:
                self.assertIsNone(inspection.convert_supplied_subtitle(
                    {"source_type": "local", "file_path": "fixture"},
                    {"source": "embedded", "stream_index": -1},
                ))
                run.assert_not_called()

    def test_sidecars_match_stem_without_guessing_other_videos(self):
        files = [{"name": "movie.en.srt"}, {"name": "movie.fr.ass"},
                 {"name": "other.en.srt"}, {"name": "poster.jpg"}]
        result = inspection.supplied_files("movie.mkv", files)
        self.assertEqual(len(result["subtitles"]), 2)
        self.assertEqual(len(result["artwork"]), 1)


if __name__ == "__main__":
    unittest.main()
