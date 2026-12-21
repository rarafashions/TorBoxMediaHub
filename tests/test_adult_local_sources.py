"""Offline tests for the catalog local-source (yt-dlp/aria2c) resolver."""

import subprocess
import unittest
from unittest.mock import patch

import adult_catalog
import adult_local_sources
import adult_registry
import app as tbh
import routes_adult

RELEASE_ID = "2846feb8-f7da-4312-a3a7-a32d32d3b865"


def _release(**overrides):
    item = {
        "id": RELEASE_ID,
        "title": "Aerolineas Tittyfuck",
        "site": "Brazzers",
        "network": "Aylo",
        "date": "2026-01-02",
        "external_id": "3854481",
        "poster_url": "https://cdn.theporndb.net/poster.jpg",
        "url": "https://www.brazzers.com/video/3854481/aerolineas-tittyfuck",
        "trailer": (
            "https://prog-public-ht.project1content.com/bb1/646/fb5/f26/4d9/"
            "6b7/986/d2c/5b8/496/b0/mediabook/mediabook_720p.mp4"
        ),
        "metadata_endpoint": "scenes",
    }
    item.update(overrides)
    return item


def _jav_release(**overrides):
    item = _release(
        title="SIVR-544: A Very Long Japanese Release Title",
        site="S1",
        external_id="sivr-544",
        url="https://r18.dev/videos/vod/movies/detail/-/id=sivr544",
        trailer="",
        metadata_endpoint="jav",
    )
    item.update(overrides)
    return item


def _info(*formats):
    return {"ok": True, "code": "", "info": {"formats": list(formats)}}


class UrlGuardTests(unittest.TestCase):
    def test_media_urls_are_https_and_public(self):
        self.assertEqual(
            adult_local_sources._safe_media_url("http://cdn.example.com/a.mp4"),
            "https://cdn.example.com/a.mp4",
        )
        self.assertEqual(
            adult_local_sources._safe_media_url("//cdn.example.com/a.mp4"),
            "https://cdn.example.com/a.mp4",
        )
        for value in (
            "ftp://cdn.example.com/a.mp4",
            "https://user:pass@cdn.example.com/a.mp4",
            "https://127.0.0.1/a.mp4",
            "https://localhost/a.mp4",
            "https://cdn.example.com:8443/a.mp4",
        ):
            with self.subTest(value=value):
                self.assertEqual(adult_local_sources._safe_media_url(value), "")

    def test_page_host_must_belong_to_the_registry(self):
        self.assertEqual(
            adult_local_sources._site_for_url(_release()["url"])["id"], "brazzers"
        )
        self.assertIsNone(
            adult_local_sources._site_for_url("https://r18.dev/videos/vod/a")
        )
        self.assertIsNone(
            adult_local_sources._site_for_url("https://evil.example/brazzers.com")
        )


class TrailerTests(unittest.TestCase):
    def test_trailer_becomes_an_aria2_stream(self):
        stream = adult_local_sources.trailer_stream(_release(), "Brazzers")
        self.assertIsNotNone(stream)
        self.assertEqual(stream["source"], "trailer")
        self.assertEqual(stream["source_label"], "Official trailer")
        self.assertEqual(stream["quality"], "720p")
        self.assertEqual(stream["route_hint"], "aria2_candidate")
        self.assertIn("Brazzers", stream["name"])
        self.assertTrue(stream["url"].startswith("https://"))

    def test_sample_url_is_labelled_as_a_sample(self):
        stream = adult_local_sources.trailer_stream(
            _release(trailer="https://cdn.example.com/sample/1080p.mp4")
        )
        self.assertEqual(stream["source_label"], "Official sample")
        self.assertEqual(stream["quality"], "1080p")

    def test_missing_or_private_trailer_is_ignored(self):
        for value in ("", None, "https://127.0.0.1/trailer.mp4"):
            with self.subTest(value=value):
                self.assertIsNone(
                    adult_local_sources.trailer_stream(_release(trailer=value))
                )


class AdapterTests(unittest.TestCase):
    def setUp(self):
        adult_local_sources.reset_state_for_tests()

    def _run(self, site_id, html, *, verified=True):
        site = adult_registry.get_site(site_id)
        release = _release(site=site["label"])
        with patch.object(
            adult_local_sources,
            "_adapter_fetch",
            return_value={"ok": True, "html": html},
        ), patch.object(
            adult_local_sources, "_verify_media_url", return_value=verified
        ):
            return adult_local_sources._adapter_probe(
                release, site, release["url"]
            )

    def test_brazzers_first_mediabook_is_a_sample(self):
        html = (
            '<div data-mediabook-src="https://prog-public-ht.project1content.com/'
            '49c/2ed/mediabook/mediabook_320p.mp4"></div>'
            '<div data-mediabook-src="https://prog-public-ht.project1content.com/'
            'related/mediabook_320p.mp4"></div>'
        )
        result = self._run("brazzers", html)

        self.assertTrue(result["ok"])
        self.assertEqual(result["code"], "")
        self.assertEqual(len(result["streams"]), 1)
        stream = result["streams"][0]
        self.assertEqual(stream["source"], "adapter")
        self.assertEqual(stream["content_kind"], "sample")
        self.assertFalse(stream["is_full"])
        self.assertEqual(stream["quality"], "320p")
        self.assertIn("49c/2ed", stream["url"])
        self.assertNotIn("related", stream["url"])

    def test_brazzers_unverified_preview_is_dropped(self):
        html = (
            '<div data-mediabook-src="https://prog-public-ht.project1content.com/'
            'a/mediabook_320p.mp4"></div>'
        )
        result = self._run("brazzers", html, verified=False)

        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "preview_unavailable")
        self.assertEqual(result["streams"], [])

    def test_caribbeancom_escaped_sample_url_is_decoded(self):
        html = (
            'var Movie = {"sample_flash_url":'
            '"https:\\/\\/smovie.caribbeancom.com\\/sample\\/movies\\/120326-001'
            '\\/480p.mp4","movie_id":"120326-001"};'
        )
        result = self._run("caribbeancom", html)

        self.assertTrue(result["ok"])
        stream = result["streams"][0]
        self.assertEqual(
            stream["url"],
            "https://smovie.caribbeancom.com/sample/movies/120326-001/480p.mp4",
        )
        self.assertEqual(stream["source"], "adapter")
        self.assertEqual(stream["content_kind"], "sample")
        self.assertFalse(stream["is_full"])

    def test_age_gate_and_consent_wall_are_reported_not_bypassed(self):
        cases = {
            "1pondo": (
                "<title>年齢チェック | 一本道</title>",
                "age_gate",
                "age confirmation",
            ),
            "kink": (
                "<title>Kink - Privacy Policy Acceptance</title>",
                "consent_wall",
                "privacy/cookie",
            ),
        }
        for site_id, (html, code, message) in cases.items():
            with self.subTest(site=site_id):
                result = self._run(site_id, html)
                self.assertFalse(result["ok"])
                self.assertEqual(result["code"], code)
                self.assertIn(message, result["message"])
                self.assertEqual(result["streams"], [])

    def test_missing_page_title_is_reported(self):
        result = self._run("brazzers", "<title>Page Not Found | Brazzers</title>")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "page_missing")

    def test_1pondo_javascript_shell_is_reported(self):
        result = self._run(
            "1pondo", "<title>一本道</title><div id=app></div>"
        )
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "js_required")
        self.assertIn("JavaScript", result["message"])

    def test_sources_for_uses_adapter_when_ytdlp_fails(self):
        stream = adult_local_sources._stream(
            "Brazzers",
            "Aerolineas Tittyfuck",
            "https://prog-public-ht.project1content.com/a/mediabook_320p.mp4",
            "320p",
            "MP4",
            "Preview halaman",
            source="adapter",
            content_kind="sample",
        )
        adapter = {"ok": True, "code": "", "streams": [stream], "message": ""}
        with patch.object(
            adult_local_sources, "_resolve_ytdlp", return_value="yt-dlp"
        ), patch.object(
            adult_local_sources,
            "_probe_page",
            return_value={"ok": False, "code": "unsupported"},
        ), patch.object(
            adult_local_sources, "_adapter_probe", return_value=adapter
        ) as probe_adapter:
            payload = adult_local_sources.sources_for(
                _release(duration_sec=3600), probe_page=True
            )

        probe_adapter.assert_called_once()
        adapter_rows = [
            row for row in payload["streams"] if row["source"] == "adapter"
        ]
        self.assertEqual(len(adapter_rows), 1)
        self.assertEqual(payload["sample_count"], 1)
        self.assertFalse(payload["verified_full"])
        self.assertEqual(payload["probe"]["adapter"]["streams"], 1)
        self.assertIn(
            "page_sample_only", [row["code"] for row in payload["warnings"]]
        )


class SourceTests(unittest.TestCase):
    def setUp(self):
        adult_local_sources.reset_state_for_tests()

    def test_base_request_returns_trailer_and_page_capability(self):
        with patch.object(adult_local_sources, "_resolve_ytdlp", return_value=""), patch.object(
            adult_local_sources, "_probe_page"
        ) as probe:
            payload = adult_local_sources.sources_for(_release())

        self.assertTrue(payload["ok"])
        self.assertTrue(payload["page_allowed"])
        self.assertEqual(payload["capability"], "trailer+page")
        self.assertEqual(len(payload["streams"]), 1)
        self.assertEqual(payload["probe"]["requested"], False)
        self.assertFalse(payload["cache_state"]["hit"])
        probe.assert_not_called()

    def test_page_probe_filters_audio_private_and_duplicate_urls(self):
        formats = [
            {
                "url": "http://cdn.brazzers.com/720.mp4",
                "ext": "mp4",
                "height": 720,
                "vcodec": "h264",
                "filesize": 100,
            },
            {
                "url": "https://cdn.brazzers.com/1080.m3u8",
                "ext": "mp4",
                "protocol": "m3u8_native",
                "height": 1080,
                "vcodec": "h264",
                "filesize": 500,
            },
            {
                "url": "https://cdn.brazzers.com/audio.m4a",
                "ext": "m4a",
                "vcodec": "none",
            },
            {
                "url": "https://127.0.0.1/private.mp4",
                "ext": "mp4",
                "height": 2160,
                "vcodec": "h264",
            },
            {
                "url": "https://cdn.brazzers.com/720.mp4",
                "ext": "mp4",
                "height": 720,
                "vcodec": "h264",
            },
            {
                "url": "https://en.caribbeancom.com/eng/moviepages/1/Movie.sample_flash_url",
                "ext": "mp4",
                "vcodec": "h264",
            },
        ]
        with patch.object(
            adult_local_sources, "_resolve_ytdlp", return_value="C:/tools/yt-dlp.exe"
        ), patch.object(
            adult_local_sources, "_probe_page", return_value=_info(*formats)
        ) as probe, patch.object(
            adult_local_sources, "_verify_media_url", return_value=False
        ) as verify:
            payload = adult_local_sources.sources_for(
                _release(), probe_page=True
            )

        probe.assert_called_once_with(_release()["url"])
        verify.assert_called_once_with(
            "https://en.caribbeancom.com/eng/moviepages/1/Movie.sample_flash_url"
        )
        page_rows = [row for row in payload["streams"] if row["source"] == "page"]
        self.assertEqual(len(page_rows), 2)
        self.assertEqual(page_rows[0]["quality"], "1080p")
        self.assertEqual(page_rows[0]["route_hint"], "yt_dlp_candidate")
        self.assertEqual(page_rows[1]["quality"], "720p")
        self.assertTrue(page_rows[1]["url"].startswith("https://"))
        self.assertEqual(payload["probe"]["ok"], True)
        self.assertEqual(payload["cache_state"]["ttl"], adult_local_sources.CACHE_TTL_SECONDS)

    def test_probe_failure_keeps_trailer_and_uses_a_short_ttl(self):
        with patch.object(
            adult_local_sources, "_resolve_ytdlp", return_value="yt-dlp"
        ), patch.object(
            adult_local_sources,
            "_probe_page",
            return_value={"ok": False, "code": "login_required"},
        ), patch.object(
            adult_local_sources,
            "_adapter_probe",
            return_value={
                "ok": False,
                "code": "no_public_preview",
                "streams": [],
                "message": "",
            },
        ):
            payload = adult_local_sources.sources_for(
                _release(), probe_page=True
            )

        self.assertEqual(len(payload["streams"]), 1)
        self.assertEqual(payload["streams"][0]["source"], "trailer")
        messages = " ".join(row["message"] for row in payload["warnings"])
        self.assertIn("login", messages)
        self.assertEqual(
            payload["cache_state"]["ttl"],
            adult_local_sources.CACHE_TTL_ERROR_SECONDS,
        )

    def test_missing_ytdlp_is_a_warning_not_a_failure(self):
        with patch.object(
            adult_local_sources, "_resolve_ytdlp", return_value=""
        ), patch.object(
            adult_local_sources,
            "_adapter_probe",
            return_value={
                "ok": False,
                "code": "no_public_preview",
                "streams": [],
                "message": "",
            },
        ):
            payload = adult_local_sources.sources_for(
                _release(), probe_page=True
            )
        self.assertEqual(len(payload["streams"]), 1)
        self.assertIn(
            "ytdlp_missing", [row["code"] for row in payload["warnings"]]
        )

    def test_aggregator_page_is_not_probed(self):
        with patch.object(
            adult_local_sources, "_resolve_ytdlp", return_value="yt-dlp"
        ), patch.object(adult_local_sources, "_probe_page") as probe:
            payload = adult_local_sources.sources_for(
                _jav_release(), probe_page=True
            )
        probe.assert_not_called()
        self.assertFalse(payload["page_allowed"])
        self.assertEqual(payload["capability"], "metadata")
        self.assertIn(
            "page_not_registry", [row["code"] for row in payload["warnings"]]
        )
        self.assertIn(
            "sources_empty", [row["code"] for row in payload["warnings"]]
        )

    def test_cache_hit_force_and_expiry(self):
        clock = {"now": 1000.0}
        with patch.object(
            adult_local_sources, "_now", side_effect=lambda: clock["now"]
        ), patch.object(adult_local_sources, "_resolve_ytdlp", return_value=""):
            first = adult_local_sources.sources_for(_release())
            second = adult_local_sources.sources_for(_release())
            forced = adult_local_sources.sources_for(_release(), force=True)
            clock["now"] += adult_local_sources.CACHE_TTL_SECONDS + 1
            expired = adult_local_sources.sources_for(_release())

        self.assertFalse(first["cache_state"]["hit"])
        self.assertTrue(second["cache_state"]["hit"])
        self.assertFalse(forced["cache_state"]["hit"])
        self.assertFalse(expired["cache_state"]["hit"])

    def test_cache_is_bounded(self):
        for index in range(adult_local_sources.CACHE_MAX_ENTRIES + 5):
            adult_local_sources._cache_set(f"key-{index}", {"ok": True}, 600)
        self.assertLessEqual(
            adult_local_sources.cache_size(),
            adult_local_sources.CACHE_MAX_ENTRIES,
        )


class FullVideoClassificationTests(unittest.TestCase):
    def setUp(self):
        adult_local_sources.reset_state_for_tests()

    def test_duration_classification(self):
        classify = adult_local_sources._classify_duration
        self.assertEqual(classify(3600, 3600), "full")
        self.assertEqual(classify(2400, 3600), "full")
        self.assertEqual(classify(120, 3600), "sample")
        self.assertEqual(classify(0, 3600), "unknown")
        # A placeholder metadata duration (some Brazzers rows report ``1``) must
        # never turn any probe into a verified full video.
        self.assertEqual(classify(3600, 1), "unknown")

    def test_trailer_is_never_a_full_video(self):
        stream = adult_local_sources.trailer_stream(_release(), "Brazzers")
        self.assertFalse(stream["is_full"])
        self.assertEqual(stream["content_kind"], "trailer")
        self.assertEqual(stream["content_label"], "Official trailer/sample")

    def test_verified_full_probe_exposes_metadata_and_rank(self):
        release = _release(
            site="HEYZO",
            site_id=0,
            url="https://www.heyzo.com/moviepages/1234/index.html",
            trailer="",
            duration_sec=3600,
        )
        info = {
            "duration": 3600,
            "formats": [
                {
                    "url": "https://cdn.heyzo.com/1080.mp4",
                    "ext": "mp4",
                    "height": 1080,
                    "vcodec": "h264",
                    "filesize": 900,
                },
                {
                    "url": "https://cdn.heyzo.com/540.mp4",
                    "ext": "mp4",
                    "height": 540,
                    "vcodec": "h264",
                    "filesize": 400,
                },
            ],
        }
        with patch.object(
            adult_local_sources, "_resolve_ytdlp", return_value="yt-dlp"
        ), patch.object(
            adult_local_sources,
            "_probe_page",
            return_value={"ok": True, "code": "", "info": info},
        ):
            payload = adult_local_sources.sources_for(release, probe_page=True)

        self.assertTrue(payload["verified_full"])
        self.assertEqual(payload["full_count"], 2)
        self.assertEqual(payload["sample_count"], 0)
        self.assertTrue(payload["streams"][0]["is_full"])
        self.assertEqual(
            payload["recommended_order"][-1]["id"], "local_full"
        )
        self.assertTrue(payload["recommended_order"][-1]["available"])
        self.assertIn(
            "page_full_verified", [row["code"] for row in payload["warnings"]]
        )

    def test_sample_duration_is_not_recommended_as_full(self):
        release = _release(duration_sec=3600)
        info = {
            "duration": 90,
            "formats": [
                {
                    "url": "https://cdn.brazzers.com/trailer.mp4",
                    "ext": "mp4",
                    "height": 720,
                    "vcodec": "h264",
                }
            ],
        }
        with patch.object(
            adult_local_sources, "_resolve_ytdlp", return_value="yt-dlp"
        ), patch.object(
            adult_local_sources,
            "_probe_page",
            return_value={"ok": True, "code": "", "info": info},
        ):
            payload = adult_local_sources.sources_for(release, probe_page=True)

        page_rows = [row for row in payload["streams"] if row["source"] == "page"]
        self.assertTrue(page_rows)
        self.assertFalse(any(row["is_full"] for row in page_rows))
        self.assertEqual(page_rows[0]["content_kind"], "sample")
        self.assertEqual(payload["full_count"], 0)
        self.assertFalse(payload["verified_full"])
        self.assertIn(
            "page_sample_only", [row["code"] for row in payload["warnings"]]
        )
        # The trailer stream remains visible but can never be promoted.
        trailer_rows = [row for row in payload["streams"] if row["source"] == "trailer"]
        self.assertTrue(trailer_rows)
        self.assertFalse(any(row["is_full"] for row in trailer_rows))


class ProbeProcessTests(unittest.TestCase):
    def test_ytdlp_runs_without_config_cache_or_cookies(self):
        completed = subprocess.CompletedProcess(
            args=[], returncode=0, stdout='{"formats": [{"url": "https://cdn.example.com/a.mp4"}]}', stderr=""
        )
        with patch.object(
            adult_local_sources, "_resolve_ytdlp", return_value="yt-dlp"
        ), patch.object(
            adult_local_sources.subprocess, "run", return_value=completed
        ) as run:
            result = adult_local_sources._probe_page(
                "https://www.brazzers.com/video/1/x"
            )

        self.assertTrue(result["ok"])
        cmd = run.call_args.args[0]
        self.assertIn("--ignore-config", cmd)
        self.assertIn("--no-cache-dir", cmd)
        self.assertIn("--", cmd)
        self.assertFalse(any("cookie" in str(part).lower() for part in cmd))

    def test_probe_errors_are_reduced_to_a_safe_code(self):
        completed = subprocess.CompletedProcess(
            args=[], returncode=1, stdout="", stderr="HTTP Error 403 secret=token"
        )
        with patch.object(
            adult_local_sources, "_resolve_ytdlp", return_value="yt-dlp"
        ), patch.object(
            adult_local_sources.subprocess, "run", return_value=completed
        ):
            result = adult_local_sources._probe_page("https://example.com/x")
        self.assertEqual(result, {"ok": False, "code": "blocked"})
        self.assertNotIn("secret", str(result))


class CatalogTrailerTests(unittest.TestCase):
    def test_detail_normalization_keeps_the_trailer(self):
        row = {
            "id": RELEASE_ID,
            "title": "Aerolineas Tittyfuck",
            "date": "2026-01-02",
            "trailer": "https://cdn.example.com/trailer.mp4",
            "site": {"name": "Brazzers", "url": "https://brazzers.com"},
        }
        detail = adult_catalog._normalize(row, endpoint="scenes", detail=True)
        listed = adult_catalog._normalize(row, endpoint="scenes", detail=False)
        self.assertEqual(detail["trailer"], "https://cdn.example.com/trailer.mp4")
        self.assertNotIn("trailer", listed)


class SourcesRouteTests(unittest.TestCase):
    def setUp(self):
        routes_adult._reset_local_source_rate_limit()
        adult_local_sources.reset_state_for_tests()

    def test_successful_route_forwards_probe_and_force(self):
        client = tbh.app.test_client()
        payload = {"ok": True, "streams": [], "warnings": []}
        with patch(
            "routes_adult.adult_catalog.detail",
            return_value={"ok": True, "configured": True, "item": _release()},
        ), patch(
            "routes_adult.adult_local_sources.sources_for", return_value=payload
        ) as resolver:
            response = client.get(
                f"/api/adult/catalog/release/{RELEASE_ID}/sources?probe=1&force=1"
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), payload)
        self.assertTrue(resolver.call_args.kwargs["probe_page"])
        self.assertTrue(resolver.call_args.kwargs["force"])
        self.assertEqual(resolver.call_args.args[0]["id"], RELEASE_ID)

    def test_route_ignores_a_url_supplied_by_the_browser(self):
        client = tbh.app.test_client()
        with patch(
            "routes_adult.adult_catalog.detail",
            return_value={"ok": True, "configured": True, "item": _release()},
        ), patch(
            "routes_adult.adult_local_sources.sources_for", return_value={"ok": True}
        ) as resolver:
            client.get(
                f"/api/adult/catalog/release/{RELEASE_ID}/sources",
                query_string={"url": "https://evil.example/video"},
            )
        self.assertEqual(
            resolver.call_args.args[0]["url"], _release()["url"]
        )

    def test_route_reports_an_unconfigured_catalog(self):
        client = tbh.app.test_client()
        with patch(
            "routes_adult.adult_catalog.detail",
            return_value={
                "ok": True,
                "configured": False,
                "item": None,
                "message": "ThePornDB API key is not set.",
            },
        ), patch("routes_adult.adult_local_sources.sources_for") as resolver:
            response = client.get(
                f"/api/adult/catalog/release/{RELEASE_ID}/sources"
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.get_json()["configured"])
        resolver.assert_not_called()

    def test_route_returns_404_when_the_release_is_missing(self):
        client = tbh.app.test_client()
        with patch(
            "routes_adult.adult_catalog.detail",
            return_value={"ok": True, "configured": True, "item": None},
        ):
            response = client.get(
                f"/api/adult/catalog/release/{RELEASE_ID}/sources"
            )
        self.assertEqual(response.status_code, 404)

    def test_route_turns_source_errors_into_safe_http_errors(self):
        client = tbh.app.test_client()
        with patch(
            "routes_adult.adult_catalog.detail",
            return_value={"ok": True, "configured": True, "item": _release()},
        ), patch(
            "routes_adult.adult_local_sources.sources_for",
            side_effect=adult_local_sources.SourceError("Rilis tidak valid.", 400),
        ):
            response = client.get(
                f"/api/adult/catalog/release/{RELEASE_ID}/sources"
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("Rilis tidak valid", response.get_json()["error"])

    def test_route_rate_limits_repeated_probes(self):
        client = tbh.app.test_client()
        with patch.object(routes_adult, "LOCAL_SOURCE_RATE_LIMIT", 1), patch(
            "routes_adult.adult_catalog.detail",
            return_value={"ok": True, "configured": True, "item": _release()},
        ), patch(
            "routes_adult.adult_local_sources.sources_for",
            return_value={"ok": True},
        ):
            first = client.get(
                f"/api/adult/catalog/release/{RELEASE_ID}/sources?probe=1"
            )
            second = client.get(
                f"/api/adult/catalog/release/{RELEASE_ID}/sources?probe=1"
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertIn("Too many", second.get_json()["error"])

    def test_route_does_not_rate_limit_the_cheap_trailer_read(self):
        client = tbh.app.test_client()
        with patch.object(routes_adult, "LOCAL_SOURCE_RATE_LIMIT", 1), patch(
            "routes_adult.adult_catalog.detail",
            return_value={"ok": True, "configured": True, "item": _release()},
        ), patch(
            "routes_adult.adult_local_sources.sources_for",
            return_value={"ok": True},
        ):
            probed = client.get(
                f"/api/adult/catalog/release/{RELEASE_ID}/sources?probe=1"
            )
            base = client.get(
                f"/api/adult/catalog/release/{RELEASE_ID}/sources"
            )
        self.assertEqual(probed.status_code, 200)
        self.assertEqual(base.status_code, 200)


if __name__ == "__main__":
    unittest.main()