"""Tests for Roxxy UX persistence, player guards, and download cancellation."""
import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import roxxy_download_engine as rde
import routes_system


class PlayerEndpointTests(unittest.TestCase):
    def setUp(self):
        routes_system._HLS_PROBE_CACHE.clear()
        self.client = app_module.app.test_client()

    def _play(self, payload):
        return self.client.post("/api/roxxy/player/play", json=payload)

    def test_private_and_non_http_player_urls_are_rejected(self):
        for url in (
            "file:///C:/movie.mp4",
            "http://127.0.0.1/movie.mp4",
            "http://localhost/movie.mp4",
            "http://192.168.1.20/movie.mp4",
            "http://[::1]/movie.mp4",
            "https://user:pass@example.com/movie.mp4",
        ):
            with self.subTest(url=url):
                response = self._play({"mode": "web", "url": url})
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.get_json()["ok"])

    def test_web_mode_returns_validated_subtitle_proxy(self):
        response = self._play({
            "mode": "web",
            "url": "https://93.184.216.34/video.mp4",
            "title": "Test",
            "subtitles": [
                {"lang": "en", "url": "https://93.184.216.34/a.srt"},
                {"lang": "en", "url": "http://127.0.0.1/private.srt"},
                {"lang": "id", "url": "https://93.184.216.34/b.srt"},
                {"lang": "fr", "url": "https://93.184.216.34/c.srt"},
            ],
        })
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["mode"], "web")
        self.assertEqual([t["language"] for t in body["subtitles"]], ["en", "id"])
        self.assertTrue(body["subtitles"][0]["src"].startswith("/api/roxxy/player/subtitle?url="))
        self.assertNotIn("127.0.0.1", str(body))

    def test_web_mode_reports_hls_manifest(self):
        response = self._play({
            "mode": "web",
            "url": "https://93.184.216.34/master.m3u8?token=abc",
            "title": "HLS test",
        })
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["is_hls"])
        self.assertFalse(body["hls_unknown"])

    def test_web_mode_probes_extensionless_hls_manifest(self):
        class FakeResponse:
            status_code = 200
            headers = {"Content-Type": "application/vnd.apple.mpegurl; charset=utf-8"}

            def close(self):
                pass

        with patch.object(routes_system.requests, "head", return_value=FakeResponse()) as head:
            response = self._play({
                "mode": "web",
                "url": "https://93.184.216.34/play/signed-segment",
                "title": "Probe HLS",
            })
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["is_hls"])
        self.assertFalse(body["hls_unknown"])
        head.assert_called_once()

    def test_web_mode_probes_extensionless_progressive_mp4(self):
        class FakeResponse:
            status_code = 200
            headers = {"Content-Type": "video/mp4"}

            def close(self):
                pass

        with patch.object(routes_system.requests, "head", return_value=FakeResponse()):
            response = self._play({
                "mode": "web",
                "url": "https://93.184.216.34/play/direct-video",
                "title": "Probe MP4",
            })
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertFalse(body["is_hls"])
        self.assertFalse(body["hls_unknown"])

    def test_web_mode_reports_inconclusive_probe_as_unknown(self):
        with patch.object(
            routes_system.requests, "head",
            side_effect=routes_system.requests.RequestException("gagal"),
        ):
            response = self._play({
                "mode": "web",
                "url": "https://93.184.216.34/play/unknown",
                "title": "Probe unknown",
            })
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertFalse(body["is_hls"])
        self.assertTrue(body["hls_unknown"])

    def test_web_mode_reports_mp4_without_hls_flag(self):
        response = self._play({
            "mode": "web",
            "url": "https://93.184.216.34/video.mp4",
            "title": "MP4 test",
        })
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertFalse(body["is_hls"])
        self.assertFalse(body["hls_unknown"])

    def test_missing_native_player_is_reported(self):
        with patch.object(
            routes_system, "resolve_player_binary",
            return_value=("vlc", "VLC", None, ""),
        ):
            response = self._play({"mode": "vlc", "url": "https://93.184.216.34/video.mp4"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("tidak ditemukan", response.get_json()["error"])

    def test_native_player_launches_with_cached_subtitle(self):
        # The subtitle planner only accepts existing files, so use a real one.
        handle = tempfile.NamedTemporaryFile(delete=False, suffix=".srt")
        handle.write(b"1\n00:00:00,000 --> 00:00:01,000\nHalo\n")
        handle.close()
        self.addCleanup(lambda: os.path.exists(handle.name) and os.remove(handle.name))
        cached = [{
            "language": "en",
            "subtitle_path": handle.name,
            "subtitle_lang": "en",
            "verified": True,
            "is_embedded": False,
        }]
        with patch.object(
            routes_system, "resolve_player_binary",
            return_value=("vlc", "VLC", "C:/VLC/vlc.exe", ""),
        ), patch.object(routes_system, "_download_player_subtitles", return_value=cached), \
                patch.object(routes_system, "launch_player_process") as launch:
            response = self._play({
                "mode": "vlc",
                "url": "https://93.184.216.34/video.mp4",
                "title": "Movie",
                "subtitles": [{"lang": "en", "url": "https://93.184.216.34/a.srt"}],
            })
        self.assertEqual(response.status_code, 200)
        command = launch.call_args.args[0]
        self.assertEqual(command[0], "C:/VLC/vlc.exe")
        self.assertIn(f"--sub-file={handle.name}", command)
        self.assertEqual(command[-1], "https://93.184.216.34/video.mp4")

    def test_subtitle_proxy_rejects_private_host(self):
        response = self.client.get("/api/roxxy/player/subtitle?url=http://127.0.0.1/a.srt")
        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.get_json()["ok"])

    def test_player_allowlist_limits_stream_hosts(self):
        with patch.object(routes_system, "_PLAYER_HOST_ALLOWLIST", ("93.184.216.34",)):
            allowed = self._play({"mode": "web", "url": "https://93.184.216.34/video.mp4"})
            blocked = self._play({"mode": "web", "url": "https://1.1.1.1/video.mp4"})
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(blocked.status_code, 400)
        self.assertIn("allowlist", blocked.get_json()["error"])


class DownloadUrlGuardTests(unittest.TestCase):
    def test_download_url_guard_rejects_unsafe_destinations(self):
        for url in (
            "file:///C:/movie.mp4",
            "http://127.0.0.1/movie.mp4",
            "http://localhost/movie.mp4",
            "http://10.0.0.5/movie.mp4",
            "https://user:pass@example.com/movie.mp4",
        ):
            with self.subTest(url=url):
                with self.assertRaises(ValueError):
                    rde._validate_http_url(url)

    def test_download_url_guard_allows_public_http(self):
        self.assertEqual(
            rde._validate_http_url("https://93.184.216.34/video.mp4"),
            "https://93.184.216.34/video.mp4",
        )

    def test_download_allowlist_limits_hosts(self):
        with patch.object(rde, "_ROXXY_HOST_ALLOWLIST", ("cdn.example.com",)):
            with self.assertRaises(ValueError):
                rde._validate_http_url("https://other.example.org/video.mp4")
            self.assertEqual(
                rde._validate_http_url("https://cdn.example.com/video.mp4"),
                "https://cdn.example.com/video.mp4",
            )


class CancelEndpointTests(unittest.TestCase):
    def setUp(self):
        self.client = app_module.app.test_client()
        with rde._lock:
            rde._jobs.clear()
        self.job_id = "cancelme"
        self.job = {
            "id": self.job_id,
            "status": "downloading",
            "engine": "aria2c",
            "filename": "Movie.mp4",
            "output_dir": "C:/downloads",
            "url": "https://93.184.216.34/movie.mp4",
            "pid": 4321,
            "attempts": 0,
            "created_at": "2026-01-01T00:00:00",
            "progress": 12.5,
        }
        with rde._lock:
            rde._jobs[self.job_id] = dict(self.job)

    def tearDown(self):
        with rde._lock:
            rde._jobs.clear()

    def test_cancel_active_job_stops_process_and_hides_private_fields(self):
        with patch.object(rde, "_terminate_process") as terminate:
            response = self.client.post(f"/api/roxxy/local/cancel/{self.job_id}")
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["job"]["status"], "cancelled")
        self.assertNotIn("url", body["job"])
        self.assertNotIn("pid", body["job"])
        self.assertNotIn("output_dir", body["job"])
        self.assertNotIn("cancel_requested", body["job"])
        terminate.assert_called_once_with(4321)
        with rde._lock:
            self.assertTrue(rde._jobs[self.job_id]["cancel_requested"])

    def test_cancel_finished_job_is_rejected(self):
        with rde._lock:
            rde._jobs[self.job_id]["status"] = "completed"
        response = self.client.post(f"/api/roxxy/local/cancel/{self.job_id}")
        self.assertEqual(response.status_code, 400)

    def test_cancel_unknown_job_returns_404(self):
        response = self.client.post("/api/roxxy/local/cancel/missing")
        self.assertEqual(response.status_code, 404)

    def test_cancelled_jobs_are_pruned_as_finished_history(self):
        with rde._lock:
            rde._jobs[self.job_id]["status"] = "cancelled"
            removed = rde._prune_job_history_locked(keep=0)
        self.assertEqual(removed, 1)
        self.assertNotIn(self.job_id, rde._jobs)

    def test_queued_job_short_circuits_without_spawning_engine(self):
        with rde._lock:
            rde._jobs[self.job_id].update(status="queued", cancel_requested=True)
        with patch.object(rde.shutil, "which") as which:
            rde._run_job(self.job_id, "aria2c", "https://93.184.216.34/movie.mp4",
                         "C:/downloads", "Movie.mp4")
        which.assert_not_called()
        with rde._lock:
            self.assertEqual(rde._jobs[self.job_id]["status"], "cancelled")


class RoxxyViewContractTests(unittest.TestCase):
    """The native v6 Roxxy view (inline in ``gui-v6.js``) owns persistence,
    keyboard navigation, modal focus traps, the web player, and download
    cancellation. The retired standalone template (``templates/roxxy.html``)
    and its compatibility module (``roxxy-entry.js``) were removed in
    Fase 9 Slice F."""

    def setUp(self):
        root = os.path.dirname(os.path.dirname(__file__))
        with open(os.path.join(root, "static", "ui", "gui-v6.js"), "r", encoding="utf-8") as handle:
            self.controller = handle.read()
        with open(os.path.join(root, "static", "ui", "views", "downloads-entry.js"), "r", encoding="utf-8") as handle:
            self.downloads = handle.read()

    def test_view_persists_filters_sort_and_source(self):
        for marker in (
            "ROXXY_UI_STATE_KEY",
            "persistRoxxyUiState",
            "ROXXY_SORT_OPTIONS",
            "r.sort",
            "r.source",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.controller)

    def test_view_has_keyboard_navigation_and_focus_trap(self):
        for marker in (
            "roxxyGridKeydown",
            "ArrowRight",
            "ArrowDown",
            "Home",
            "End",
            "openModal(",
            "focusable()",
            "Escape",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.controller)

    def test_view_wires_player_and_cancel_endpoints(self):
        for marker in (
            "/api/roxxy/player/play",
            "result.subtitles",
            "track.src",
            "subtitleSelect",
            "playbackKind(",
            "hlsScriptPromise",
            "/static/ui/vendor/hls.min.js",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.controller)
        # Download cancellation lives in the shared downloads view, which is
        # the single owner of the local-queue lifecycle endpoints.
        self.assertIn("/api/roxxy/local/cancel/", self.downloads)


if __name__ == "__main__":
    unittest.main()