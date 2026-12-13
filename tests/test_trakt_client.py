"""Offline tests for the Trakt PKCE client and routes.

No network is used: every HTTP call is replaced by a fake ``requests`` module.
"""

import json
import unittest
from unittest.mock import call, patch

import trakt_client as trakt


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload if payload is not None else []
        self.content = json.dumps(self._payload).encode("utf-8") if self._payload is not None else b""

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class FakeRequests:
    def __init__(self):
        self.get_calls = []
        self.post_calls = []
        self.get_responses = []
        self.post_responses = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.get_calls.append({"url": url, "params": params, "headers": headers})
        return self.get_responses.pop(0)

    def post(self, url, json=None, headers=None, timeout=None):
        self.post_calls.append({"url": url, "json": json, "headers": headers})
        return self.post_responses.pop(0)


class TraktPkceTests(unittest.TestCase):
    def test_verifier_and_challenge_follow_s256(self):
        verifier = trakt.generate_verifier()
        self.assertGreaterEqual(len(verifier), 43)
        self.assertLessEqual(len(verifier), 128)
        self.assertEqual(set(verifier) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"), True)
        challenge = trakt.challenge_for(verifier)
        self.assertNotIn("=", challenge)
        self.assertEqual(len(challenge), 43)
        # Deterministic for the same verifier.
        self.assertEqual(challenge, trakt.challenge_for(verifier))

    def test_authorize_url_contains_pkce_and_no_secret(self):
        url = trakt.build_authorize_url("cid", "http://127.0.0.1:5050/api/trakt/callback", "state1", "chal")
        self.assertTrue(url.startswith("https://auth.trakt.tv/oauth/authorize?"))
        self.assertIn("code_challenge=chal", url)
        self.assertIn("code_challenge_method=S256", url)
        self.assertIn("client_id=cid", url)
        self.assertNotIn("client_secret", url)


class TraktFeedTests(unittest.TestCase):
    MOVIE = {
        "title": "Dune",
        "year": 2021,
        "ids": {"trakt": 1, "slug": "dune", "imdb": "tt1160419", "tmdb": 438631},
        "rating": 8.0,
        "overview": "A noble family...",
        "genres": ["science-fiction"],
        "images": {"poster": [{"full": "https://walter.trakt.tv/p.jpg", "thumb": "https://walter.trakt.tv/t.jpg"}]},
    }

    def test_normalize_movie(self):
        row = trakt.normalize_media(self.MOVIE, "movie")
        self.assertEqual(row["title"], "Dune")
        self.assertEqual(row["year"], 2021)
        self.assertEqual(row["tmdb_id"], 438631)
        self.assertEqual(row["category"], "general_movie")
        self.assertEqual(row["poster_url"], "/api/discover/poster-proxy?url=https%3A%2F%2Fwalter.trakt.tv%2Fp.jpg")
        self.assertEqual(row["source"], "trakt")
        self.assertTrue(row["id"].startswith("trakt:movie:"))

    def test_normalize_show_and_missing_title(self):
        show = dict(self.MOVIE, title="Severance")
        row = trakt.normalize_media(show, "show")
        self.assertEqual(row["category"], "tv_show")
        self.assertEqual(row["media_type"], "tv")
        self.assertIsNone(trakt.normalize_media({"year": 2020}, "movie"))

    def test_poster_string_shape_from_real_api(self):
        """The live API returns images.poster as a plain URL string, not a list."""
        media = {
            "title": "Dune",
            "ids": {"trakt": 1},
            "images": {"poster": "https://walter.trakt.tv/images/movies/123/poster.jpg"},
        }
        row = trakt.normalize_media(media, "movie")
        self.assertEqual(
            row["poster_url"],
            "/api/discover/poster-proxy?url=https%3A%2F%2Fwalter.trakt.tv%2Fimages%2Fmovies%2F123%2Fposter.jpg",
        )

    def test_scheme_less_poster_is_absolutized_and_proxied(self):
        """Trakt documents that image paths omit the https:// prefix."""
        media = {
            "title": "Sicario",
            "ids": {"trakt": 5},
            "images": {"poster": ["walter-r2.trakt.tv/images/movies/1/poster.webp"]},
        }
        row = trakt.normalize_media(media, "movie")
        self.assertEqual(
            row["poster_url"],
            "/api/discover/poster-proxy?url=https%3A%2F%2Fwalter-r2.trakt.tv%2Fimages%2Fmovies%2F1%2Fposter.webp",
        )

    def test_protocol_relative_poster_is_absolutized(self):
        self.assertEqual(trakt._absolute_image_url("//walter.trakt.tv/a.jpg"), "https://walter.trakt.tv/a.jpg")

    def test_poster_absent_returns_empty(self):
        media = {"title": "X", "ids": {"trakt": 1}, "images": {}}
        self.assertEqual(trakt.normalize_media(media, "movie")["poster_url"], "")

    def test_poster_list_of_dicts_still_works(self):
        media = {
            "title": "Y", "ids": {"trakt": 2},
            "images": {"poster": [{"full": "https://full.jpg", "thumb": "https://thumb.jpg"}]},
        }
        self.assertEqual(
            trakt.normalize_media(media, "movie")["poster_url"],
            "/api/discover/poster-proxy?url=https%3A%2F%2Ffull.jpg",
        )

    def test_genres_string_coerced_to_list(self):
        media = {"title": "Z", "ids": {"trakt": 3}, "genres": "drama"}
        row = trakt.normalize_media(media, "movie")
        self.assertEqual(row["genres"], ["drama"])
        self.assertEqual(trakt.normalize_media({"title": "Q", "ids": {}}, "movie")["genres"], [])

    def test_runtime_coerced_to_int(self):
        media = {"title": "R", "ids": {"trakt": 4}, "runtime": "155"}
        self.assertEqual(trakt.normalize_media(media, "movie")["runtime"], 155)

    def test_unwrap_watchlist_entries(self):
        payload = [
            {"listed_at": "2026-01-01T00:00:00Z", "movie": self.MOVIE},
            {"movie": {"title": ""}},
        ]
        rows = trakt._unwrap_entries(payload, "movie")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["listed_at"], "2026-01-01T00:00:00Z")

    def test_dedupe_by_tmdb(self):
        one = trakt.normalize_media(self.MOVIE, "movie")
        two = trakt.normalize_media(dict(self.MOVIE, rating=9.0), "movie")
        rows = trakt._dedupe_sort([one, two])
        self.assertEqual(len(rows), 1)

    def test_fetch_liked_lists_shape(self):
        payload = [{
            "liked_at": "2026-01-01T00:00:00Z",
            "list": {
                "name": "Best Sci-Fi",
                "description": "d",
                "item_count": 12,
                "likes": 4,
                "user": {"username": "someone"},
                "ids": {"slug": "best-sci-fi", "trakt": 9},
            },
        }]
        with patch.object(trakt, "api_get", return_value=payload):
            rows = trakt.fetch_liked_lists()
        self.assertEqual(rows[0]["slug"], "best-sci-fi")
        self.assertEqual(rows[0]["user"], "someone")
        self.assertEqual(rows[0]["item_count"], 12)

    def test_search_media_normalizes_results(self):
        payload = [{"type": "movie", "movie": self.MOVIE}]
        with patch.object(trakt, "api_get", return_value=payload) as get:
            rows = trakt.search_media("dune", "movie", 10)
        get.assert_called_once_with(
            "/search/movie",
            {"query": "dune", "limit": 10, "extended": "full,images"},
        )
        self.assertEqual(rows[0]["title"], "Dune")
        self.assertEqual(rows[0]["source"], "trakt_search")

    def test_search_media_rejects_short_query(self):
        with self.assertRaises(trakt.TraktError):
            trakt.search_media("x")

    def test_sync_watched_library_posts_only_identified_tmdb_rows(self):
        local = [
            {"tmdb_id": 10, "media_type": "movie"},
            {"tmdb_id": 20, "media_type": "tv", "season_num": 1, "episode_num": 2},
            {"tmdb_id": 20, "media_type": "tv", "season_num": 1, "episode_num": 2},
            {"tmdb_id": None, "media_type": "movie"},
            {"tmdb_id": 30, "media_type": "tv", "season_num": 2},
        ]
        with patch.object(trakt.db, "query_media_items", return_value=local), \
             patch.object(trakt, "api_post", return_value={"added": 2, "existing": 0}) as post:
            result = trakt.sync_watched_library()
        self.assertEqual(result["submitted"], 2)
        self.assertEqual(result["skipped"], 2)
        self.assertEqual(result["skipped_no_id"], 1)
        self.assertEqual(result["skipped_no_episode"], 1)
        post.assert_called_once_with(
            "/sync/history",
            {
                "movies": [{"ids": {"tmdb": 10}}],
                "shows": [{
                    "ids": {"tmdb": 20},
                    "seasons": [{"number": 1, "episodes": [{"number": 2}]}],
                }],
            },
        )
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["existing"], 0)

    def test_sync_watched_library_totals_trakt_nested_counters(self):
        # Trakt answers with nested per-type counters, not plain integers.
        # `int(dict)` used to raise and turn every real sync into a 500.
        local = [{"tmdb_id": 10, "content_category": "general_movie"}]
        response = {
            "added": {"movies": 1, "episodes": 0},
            "existing": {"movies": 0, "episodes": 2},
            "not_found": {"movies": [], "shows": [{"ids": {"tmdb": 99}}]},
        }
        with patch.object(trakt.db, "query_media_items", return_value=local), \
             patch.object(trakt, "api_post", return_value=response):
            result = trakt.sync_watched_library()
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["existing"], 2)
        self.assertEqual(result["not_found"], 1)

    def test_sync_watched_library_classifies_rows_without_media_type(self):
        # `media_items` has no media_type column; type comes from
        # content_category/season numbers. Before the fallback every row was
        # pushed as a movie, so a series never reached Trakt as a show.
        local = [
            {"tmdb_id": 40, "content_category": "general_movie"},
            {"tmdb_id": 50, "content_category": "tv_show", "season_num": 1, "episode_num": 1},
            {"tmdb_id": 60, "content_category": "anime", "season_num": 0, "episode_num": 3},
        ]
        with patch.object(trakt.db, "query_media_items", return_value=local), \
             patch.object(trakt, "api_post", return_value={"added": 3, "existing": 0}) as post:
            result = trakt.sync_watched_library()
        self.assertEqual(result["movies"], 1)
        self.assertEqual(result["shows"], 2)
        payload = post.call_args.args[1]
        self.assertEqual(payload["movies"], [{"ids": {"tmdb": 40}}])
        self.assertEqual(
            sorted(show["ids"]["tmdb"] for show in payload["shows"]),
            [50, 60],
        )

    def test_pull_watched_library_matches_movies_and_exact_show_episodes(self):
        remote_movies = [{"movie": {"ids": {"tmdb": 10}}}]
        remote_shows = [{
            "show": {"ids": {"tmdb": 20}},
            "seasons": [{"number": 1, "episodes": [{"number": 2}]}],
        }]
        local = [
            {"id": 1, "tmdb_id": 10, "media_type": "movie", "is_watched": 0},
            {"id": 2, "tmdb_id": 20, "media_type": "tv", "season_num": 1, "episode_num": 2, "is_watched": 0},
            {"id": 3, "tmdb_id": 20, "media_type": "tv", "season_num": 1, "episode_num": 3, "is_watched": 0},
            {"id": 4, "tmdb_id": 20, "media_type": "tv", "season_num": 1, "episode_num": 2, "is_watched": 1},
        ]
        with patch.object(trakt, "api_get", side_effect=[remote_movies, remote_shows]), \
             patch.object(trakt.db, "query_media_items", return_value=local), \
             patch.object(trakt.db, "update_media_watched") as update:
            result = trakt.pull_watched_library()
        self.assertEqual(result["remote_movies"], 1)
        self.assertEqual(result["remote_episodes"], 1)
        self.assertEqual(result["matched"], 2)
        self.assertEqual(result["already_watched"], 1)
        self.assertEqual([call.args for call in update.call_args_list], [(1, 1), (2, 1)])

    def test_pull_watched_library_matches_rows_without_media_type(self):
        # Real Library rows have no media_type. Movies matched by TMDB id and
        # series by exact season/episode, derived from content_category.
        remote_movies = [{"movie": {"ids": {"tmdb": 10}}}]
        remote_shows = [{
            "show": {"ids": {"tmdb": 20}},
            "seasons": [{"number": 1, "episodes": [{"number": 2}]}],
        }]
        local = [
            {"id": 1, "tmdb_id": 10, "content_category": "general_movie", "is_watched": 0},
            {"id": 2, "tmdb_id": 20, "content_category": "tv_show", "season_num": 1, "episode_num": 2, "is_watched": 0},
            {"id": 3, "tmdb_id": 20, "content_category": "tv_show", "season_num": 1, "episode_num": 4, "is_watched": 0},
        ]
        with patch.object(trakt, "api_get", side_effect=[remote_movies, remote_shows]), \
             patch.object(trakt.db, "query_media_items", return_value=local), \
             patch.object(trakt.db, "update_media_watched") as update:
            result = trakt.pull_watched_library()
        self.assertEqual(result["matched"], 2)
        self.assertEqual([call.args for call in update.call_args_list], [(1, 1), (2, 1)])

    def test_sync_watched_two_way_combines_push_and_pull_counts(self):
        with patch.object(trakt, "sync_watched_library", return_value={"added": 2, "existing": 1}), \
             patch.object(trakt, "pull_watched_library", return_value={
                 "matched": 3, "already_watched": 4, "remote_movies": 5, "remote_episodes": 6,
             }):
            result = trakt.sync_watched_two_way()
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["pulled"], 3)
        self.assertEqual(result["remote_episodes"], 6)


class TraktTokenTests(unittest.TestCase):
    def _settings(self, **overrides):
        base = {
            trakt.SETTING_CLIENT_ID: "cid",
            trakt.SETTING_ACCESS_TOKEN: "",
            trakt.SETTING_REFRESH_TOKEN: "r1",
            trakt.SETTING_EXPIRES_AT: "0",
            trakt.SETTING_USERNAME: "",
            trakt.SETTING_REDIRECT_URI: "http://127.0.0.1:5050/api/trakt/callback",
        }
        base.update(overrides)
        return base

    def test_refresh_persists_rotated_tokens(self):
        fake = FakeRequests()
        fake.post_responses.append(FakeResponse(200, {"access_token": "a2", "refresh_token": "r2", "expires_in": 604800}))
        saved = {}
        with patch.object(trakt.requests, "post", side_effect=fake.post), \
             patch.object(trakt.db, "get_settings", return_value=self._settings()), \
             patch.object(trakt, "_save_tokens", side_effect=lambda p: saved.update(p)):
            token = trakt.refresh_access_token()
        self.assertEqual(token, "a2")
        self.assertEqual(saved["refresh_token"], "r2")
        self.assertEqual(saved["access_token"], "a2")
        self.assertNotIn("client_secret", fake.post_calls[0]["json"])

    def test_refresh_failure_clears_tokens(self):
        fake = FakeRequests()
        fake.post_responses.append(FakeResponse(400, {"error": "invalid_grant"}))
        with patch.object(trakt.requests, "post", side_effect=fake.post), \
             patch.object(trakt.db, "get_settings", return_value=self._settings()), \
             patch.object(trakt, "_clear_tokens") as cleared:
            with self.assertRaises(trakt.TraktError) as ctx:
                trakt.refresh_access_token()
        self.assertEqual(ctx.exception.status, 401)
        cleared.assert_called_once()

    def test_exchange_code_sends_verifier(self):
        fake = FakeRequests()
        fake.post_responses.append(FakeResponse(200, {"access_token": "a1", "refresh_token": "r1", "expires_in": 604800}))
        with patch.object(trakt.requests, "post", side_effect=fake.post), \
             patch.object(trakt.db, "get_settings", return_value=self._settings()), \
             patch.object(trakt, "_save_tokens"):
            trakt.exchange_code("code123", "verifier456", "http://127.0.0.1:5050/api/trakt/callback")
        body = fake.post_calls[0]["json"]
        self.assertEqual(body["grant_type"], "authorization_code")
        self.assertEqual(body["code_verifier"], "verifier456")
        self.assertNotIn("client_secret", body)


if __name__ == "__main__":
    unittest.main()
