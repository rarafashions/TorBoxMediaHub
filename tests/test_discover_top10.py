"""Tests for the TMDb Top 10 home rails (GUI v6 home page)."""

import unittest
from unittest.mock import patch

import app as tbh
import metadata_engine as meta
import routes_discovery


TMDB_KEY = "a" * 32


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


def _rows(mtype, count=20):
    rows = []
    for index in range(count):
        rows.append({
            "id": (2000 if mtype == "movie" else 3000) + index,
            "title": f"Movie {index + 1}" if mtype == "movie" else None,
            "name": f"Show {index + 1}" if mtype == "tv" else None,
            "release_date": "2026-01-01" if mtype == "movie" else None,
            "first_air_date": "2026-01-01" if mtype == "tv" else None,
            "poster_path": f"/poster-{index}.jpg",
            "overview": "Sinopsis singkat.",
            "vote_average": 7.5,
            "vote_count": 100,
            "popularity": 1000 - index,
        })
    return rows


def _fake_get(url, params=None, timeout=None):
    if "api.themoviedb.org/3/discover/" not in url:
        raise AssertionError(f"unexpected URL: {url}")
    mtype = "tv" if url.endswith("/tv") else "movie"
    return FakeResponse(200, {"results": _rows(mtype)})


class Top10RouteTests(unittest.TestCase):
    def setUp(self):
        cache = patch.dict(routes_discovery._TOP10_CACHE, {}, clear=True)
        cache.start()
        self.addCleanup(cache.stop)

    def test_missing_tmdb_key_is_explained(self):
        client = tbh.app.test_client()
        with patch.object(routes_discovery.db, "get_settings", return_value={}):
            response = client.get("/api/discover/top10")
        body = response.get_json()
        self.assertEqual(response.status_code, 400)
        self.assertFalse(body["ok"])
        self.assertIn("is not configured", body["error"])

    def test_invalid_region_is_rejected(self):
        client = tbh.app.test_client()
        response = client.get("/api/discover/top10?region=usa")
        self.assertEqual(response.status_code, 400)
        self.assertIn("two-letter", response.get_json()["error"])

    def test_four_sections_are_built_and_cached(self):
        client = tbh.app.test_client()
        with patch.object(routes_discovery.db, "get_settings", return_value={"tmdb_api_key": TMDB_KEY}), \
                patch.object(meta.HTTP_SESSION, "get", side_effect=_fake_get) as http_get:
            first = client.get("/api/discover/top10?region=US")
            second = client.get("/api/discover/top10?region=US")

        body = first.get_json()
        self.assertEqual(first.status_code, 200)
        self.assertTrue(body["ok"])
        self.assertEqual(body["region"], "US")
        self.assertFalse(body["cached"])
        sections = {section["key"]: section for section in body["sections"]}
        self.assertEqual(
            list(sections),
            ["general_movies", "tv_shows", "netflix", "prime_video"],
        )
        self.assertEqual(len(sections["general_movies"]["items"]), 10)
        self.assertEqual(len(sections["tv_shows"]["items"]), 10)
        self.assertEqual(len(sections["netflix"]["items"]), 10)
        self.assertEqual(len(sections["prime_video"]["items"]), 10)
        self.assertEqual(sections["netflix"]["provider"]["name"], "Netflix")
        self.assertEqual(sections["prime_video"]["provider"]["name"], "Prime Video")
        self.assertEqual(sections["general_movies"]["items"][0]["category"], "general_movie")
        self.assertEqual(sections["tv_shows"]["items"][0]["category"], "tv_show")

        for key in ("netflix", "prime_video"):
            types = [item["media_type"] for item in sections[key]["items"]]
            self.assertEqual(types.count("movie"), 5, key)
            self.assertEqual(types.count("tv"), 5, key)

        # Six discover requests on the cold call: movie + TV per general rail
        # and two per provider rail. The second call comes from cache.
        self.assertEqual(http_get.call_count, 6)
        self.assertTrue(second.get_json()["cached"])
        self.assertEqual(http_get.call_count, 6)

    def test_rejected_tmdb_key_is_not_cached(self):
        client = tbh.app.test_client()
        with patch.object(routes_discovery.db, "get_settings", return_value={"tmdb_api_key": TMDB_KEY}), \
                patch.object(meta.HTTP_SESSION, "get", return_value=FakeResponse(401, {})):
            response = client.get("/api/discover/top10")
        body = response.get_json()
        self.assertEqual(response.status_code, 502)
        self.assertFalse(body["ok"])
        self.assertIn("401", body["error"])
        self.assertEqual(routes_discovery._TOP10_CACHE, {})

    def test_partial_failure_keeps_healthy_rails_and_skips_cache(self):
        client = tbh.app.test_client()

        def flaky_get(url, params=None, timeout=None):
            if url.endswith("/tv"):
                return FakeResponse(500, {})
            return FakeResponse(200, {"results": _rows("movie")})

        with patch.object(routes_discovery.db, "get_settings", return_value={"tmdb_api_key": TMDB_KEY}), \
                patch.object(meta.HTTP_SESSION, "get", side_effect=flaky_get):
            response = client.get("/api/discover/top10")

        body = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(body["ok"])
        sections = {section["key"]: section for section in body["sections"]}
        self.assertEqual(len(sections["general_movies"]["items"]), 10)
        self.assertEqual(sections["tv_shows"]["items"], [])
        self.assertEqual(len(sections["netflix"]["items"]), 5)
        self.assertTrue(body["errors"])
        self.assertEqual(routes_discovery._TOP10_CACHE, {})


if __name__ == "__main__":
    unittest.main()