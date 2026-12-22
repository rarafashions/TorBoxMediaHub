"""Read-only recommendation engine tests (Film Filters Fase 5).

The suite pins the local contract the Film Kurasi and Your Videos panels rely
on: deterministic similar movies, an unwatched next-to-watch queue, short score
explanations, an on-demand taste profile, route validation, and a hard guard
that no recommendation read crawls, enriches, or writes a row.
"""

import json
import os
import tempfile
import unittest
from unittest.mock import patch

import database_manager as db

import curated_films
import film_recommendations


CURATED_ROWS = [
    # film_key, sub, title, year, rating, genres, duration, director, cast,
    # overview, poster, rank
    ("g1", "general_top_500", "Dune", 2021, 8.0, '["Sci-Fi","Adventure"]', 9300,
     "Denis Villeneuve", '["Timothee Chalamet","Zendaya"]', "Dune overview.", "http://p/1.jpg", 1),
    ("g2", "general_top_500", "Arrival", 2016, 7.9, '["Sci-Fi","Drama"]', 6960,
     "Denis Villeneuve", '["Amy Adams","Jeremy Renner"]', "Arrival overview.", "http://p/2.jpg", 2),
    ("g3", "general_top_500", "Blade Runner 2049", 2017, 8.0, '["Sci-Fi","Drama"]', 9840,
     "Denis Villeneuve", '["Ryan Gosling","Harrison Ford"]', "Blade overview.", "http://p/3.jpg", 3),
    ("g4", "general_top_500", "Unrelated Comedy", 2005, 5.0, '["Comedy"]', 5400,
     "Other Director", '["Someone Else"]', "", "", 4),
    ("g5", "general_scifi", "Interstellar", 2014, 8.6, '["Sci-Fi","Drama"]', 10140,
     "Christopher Nolan", '["Matthew McConaughey"]', "Interstellar overview.", "http://p/5.jpg", 5),
    ("a1", "sexiest_porn_db", "Adult Sci-Fi", 2017, 8.0, '["Sci-Fi"]', 7200,
     "Denis Villeneuve", '["Adult Actor"]', "Adult overview.", "http://p/6.jpg", 6),
]


def _seed_curated():
    with db.get_connection() as conn:
        conn.execute("DELETE FROM curated_films")
        conn.execute("DELETE FROM curated_feed_state")
        for (
            key, sub, title, year, rating, genres, duration, director, cast,
            overview, poster, rank,
        ) in CURATED_ROWS:
            category = "english_adult" if sub.startswith("sexiest") else "general_movie"
            conn.execute(
                """INSERT INTO curated_films
                   (film_key, sub_category, source, source_url, title, year, rank, poster_url,
                    overview, director, cast_json, genres_json, rating, duration_sec, category,
                    created_at, updated_at)
                   VALUES (?, ?, 'letterboxd', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                           '2026-01-01T00:00:00', '2026-01-01T00:00:00')""",
                (key, sub, f"https://example.test/{key}", title, year, rank, poster,
                 overview, director, cast, genres, rating, duration, category),
            )
        conn.commit()


MEDIA_ROWS = [
    # unique_key, title, category, source, year, rating, runtime, director,
    # genres, cast, plot, watched, watch_pos, stream_url
    ("test:alpha", "Alpha", "general_movie", "cloud", 2020, 8.0, 120, "Nolan",
     '["Action","Thriller"]', '["Actor A"]', "Alpha plot.", 0, 0, "https://stream.test/alpha"),
    ("test:beta", "Beta", "general_movie", "cloud", 2019, 7.5, 118, "Nolan",
     '["Action","Thriller"]', '["Actor A"]', "Beta plot.", 0, 0, "https://stream.test/beta"),
    ("test:gamma", "Gamma", "general_movie", "cloud", 2020, 9.0, 100, "Other",
     '["Drama"]', '["Actor B"]', "Gamma plot.", 0, 0, "https://stream.test/gamma"),
    ("test:delta", "Delta", "tv_show", "cloud", 2020, 8.0, 45, "Nolan",
     '["Action","Thriller"]', '["Actor A"]', "Delta plot.", 0, 0, "https://stream.test/delta"),
    ("test:seen", "Seen", "general_movie", "cloud", 2018, 8.2, 100, "Nolan",
     '["Action","Drama"]', '["Actor B"]', "Seen plot.", 1, 0, "https://stream.test/seen"),
    ("test:dune", "Dune", "general_movie", "cloud", 2021, 8.0, 155, "Denis Villeneuve",
     '["Sci-Fi"]', '["Timothee Chalamet"]', "Dune library.", 1, 0, "https://stream.test/dune"),
    ("test:in-progress", "In Progress", "general_movie", "cloud", 2021, 8.4, 100, "Nolan",
     '["Drama"]', '["Actor B"]', "Progress plot.", 0, 300, "https://stream.test/progress"),
    ("test:no-source", "No Source", "general_movie", "local", 2021, 7.0, 100, "",
     '["Drama"]', '[]', "No source plot.", 0, 0, ""),
    ("test:failed", "Failed Play", "general_movie", "cloud", 2021, 7.0, 100, "",
     '["Drama"]', '[]', "Failed plot.", 0, 0, "https://stream.test/failed"),
    ("test:watched", "Watched Copy", "general_movie", "cloud", 2021, 9.0, 100, "",
     '["Drama"]', '[]', "Watched plot.", 1, 0, "https://stream.test/watched"),
    ("test:series-1", "Show S01E01", "tv_show", "cloud", 2022, 7.2, 45, "Show Runner",
     '["Drama"]', '[]', "Episode one.", 0, 0, "https://stream.test/e1"),
    ("test:series-2", "Show S01E02", "tv_show", "cloud", 2022, 7.3, 45, "Show Runner",
     '["Drama"]', '[]', "Episode two.", 0, 0, "https://stream.test/e2"),
    ("test:series-3", "Show S01E03", "tv_show", "cloud", 2022, 7.4, 45, "Show Runner",
     '["Drama"]', '[]', "Episode three.", 0, 0, "https://stream.test/e3"),
]


def _seed_media():
    with db.get_connection() as conn:
        conn.execute("DELETE FROM media_items")
        conn.execute("DELETE FROM media_process_events")
        for (
            key, title, category, source, year, rating, runtime, director,
            genres, cast, plot, watched, watch_pos, stream_url,
        ) in MEDIA_ROWS:
            cursor = conn.execute(
                """INSERT INTO media_items
                   (unique_key, file_name, title, content_category, source_type, year, rating,
                    runtime, director, genres_json, cast_json, plot, has_metadata, is_watched,
                    watch_position_sec, stream_url, series_title, season_num, episode_num,
                    created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?,
                           '2026-01-01T00:00:00', '2026-01-01T00:00:00')""",
                (
                    key, f"{title}.mkv", title, category, source, year, rating,
                    runtime, director, genres, cast, plot, watched, watch_pos, stream_url,
                    "Show" if title.startswith("Show ") else None,
                    1 if title.startswith("Show ") else None,
                    int(title.rsplit("E", 1)[-1]) if title.startswith("Show S01E") else None,
                ),
            )
            if title == "Failed Play":
                conn.execute(
                    """INSERT INTO media_process_events
                       (media_id, stage, status, message, created_at)
                       VALUES (?, 'playback', 'failed', 'Player failed.', '2026-01-02T00:00:00')""",
                    (cursor.lastrowid,),
                )
        conn.commit()


class RecommendationFixtureMixin:
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._old = (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR)
        for name, value in (
            ("DB_DIR", self.temp_dir.name),
            ("DB_PATH", os.path.join(self.temp_dir.name, "torbox_media_hub.db")),
            ("CACHE_DIR", os.path.join(self.temp_dir.name, "cache")),
            ("BACKUP_DIR", os.path.join(self.temp_dir.name, "backups")),
            ("PLAYLIST_DIR", os.path.join(self.temp_dir.name, "playlists")),
        ):
            setattr(db, name, value)
        db.init_db()
        _seed_curated()
        _seed_media()
        film_recommendations.invalidate()

    def tearDown(self):
        film_recommendations.invalidate()
        (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR) = self._old
        self.temp_dir.cleanup()


class SimilarityScoreTests(unittest.TestCase):
    def test_overlap_scores_and_explains_every_signal(self):
        seed = {
            "title": "Dune", "year": 2021, "rating": 8.0,
            "genres": ["Sci-Fi", "Adventure"], "genre": "",
            "director": "Denis Villeneuve",
            "cast": ["Timothee Chalamet", "Zendaya"], "actresses": [],
        }
        candidate = {
            "title": "Arrival", "year": 2016, "rating": 7.9,
            "genres": ["Sci-Fi", "Drama"], "director": "Denis Villeneuve",
            "cast": ["Amy Adams"], "actresses": [],
        }
        score, reasons = film_recommendations._similarity(seed, candidate)
        self.assertGreater(score, 0)
        self.assertLessEqual(score, 100)
        self.assertIn("Shared genre: Sci-Fi", reasons)
        self.assertIn("Same director: Denis Villeneuve", reasons)
        self.assertIn("Close release year: 2016", reasons)
        self.assertIn("Strong rating: 7.9", reasons)

    def test_shared_rating_alone_is_not_similarity(self):
        seed = {"title": "Dune", "year": 2021, "rating": 8.0, "genres": ["Sci-Fi"],
                "director": "Denis Villeneuve", "cast": ["A"]}
        candidate = {"title": "Comedy", "year": 2021, "rating": 8.0, "genres": ["Comedy"],
                     "director": "Other", "cast": ["B"]}
        self.assertEqual(film_recommendations._similarity(seed, candidate), (0, []))

    def test_row_cast_reads_tmdb_objects_and_plain_names_once(self):
        row = {
            "cast": [
                {"name": "Leighton Meester", "character": "Hannah"},
                {"name": "Jared Padalecki", "character": "Jack"},
            ],
            "actresses": ["Leighton Meester", "Andie MacDowell"],
        }
        self.assertEqual(
            film_recommendations._row_cast(row),
            ["Leighton Meester", "Jared Padalecki", "Andie MacDowell"],
        )

    def test_limit_parser_rejects_zero_and_garbage(self):
        self.assertEqual(film_recommendations.parse_limit(None), film_recommendations.LIMIT_DEFAULT)
        self.assertEqual(film_recommendations.parse_limit("7"), 7)
        for bad in ("0", "-2", "many", "999"):
            with self.subTest(value=bad):
                with self.assertRaises(ValueError):
                    film_recommendations.parse_limit(bad)


class CuratedRecommendationTests(RecommendationFixtureMixin, unittest.TestCase):
    def test_similar_is_weighted_overlap_and_stays_in_the_category(self):
        payload = film_recommendations.curated_similar("general_top_500", "g1", limit=10)
        titles = [item["title"] for item in payload["items"]]
        self.assertEqual(titles, ["Blade Runner 2049", "Arrival", "Interstellar"])
        self.assertNotIn("Adult Sci-Fi", titles)
        first = payload["items"][0]
        self.assertIn("Same director: Denis Villeneuve", first["reasons"])
        self.assertEqual(first["feed"], "general_top_500")
        self.assertEqual(first["media_type"], "movie")

    def test_similar_crosses_sibling_sub_categories_of_the_same_category(self):
        payload = film_recommendations.curated_similar("general_top_500", "g2", limit=10)
        self.assertIn("Interstellar", [item["title"] for item in payload["items"]])
        interstellar = next(item for item in payload["items"] if item["title"] == "Interstellar")
        self.assertEqual(interstellar["feed"], "general_scifi")

    def test_similar_is_deterministic_and_never_crawls(self):
        with patch.object(curated_films, "ensure_sub", side_effect=AssertionError("crawl")), \
                patch.object(curated_films, "_fetch", side_effect=AssertionError("fetch")):
            first = film_recommendations.curated_similar("general_top_500", "g1")
            second = film_recommendations.curated_similar("general_top_500", "g1")
        self.assertEqual(
            [item["id"] for item in first["items"]],
            [item["id"] for item in second["items"]],
        )
        self.assertEqual(
            [item["score"] for item in first["items"]],
            [item["score"] for item in second["items"]],
        )

    def test_unknown_film_is_a_404_without_building_the_feed(self):
        with patch.object(curated_films, "ensure_sub", side_effect=AssertionError("crawl")):
            with self.assertRaises(curated_films.CuratedFeedError) as caught:
                film_recommendations.curated_similar("general_top_500", "missing")
        self.assertEqual(caught.exception.status, 404)

    def test_next_to_watch_excludes_watched_titles_and_explains_the_queue(self):
        payload = film_recommendations.curated_next_to_watch("general_top_500", limit=10)
        titles = [item["title"] for item in payload["items"]]
        self.assertNotIn("Dune", titles)  # a Library row with this title is watched
        self.assertIn("Arrival", titles)
        reasons = [reason for item in payload["items"] for reason in item["reasons"]]
        self.assertTrue(any(reason.startswith("Genre you watch:") for reason in reasons))
        self.assertTrue(payload["taste"]["summary"].startswith("Taste profile from"))

    def test_taste_profile_counts_watched_and_high_rated_titles(self):
        profile = film_recommendations.taste_profile()
        self.assertEqual(profile["basis"]["watched"], 3)
        self.assertGreater(profile["basis"]["high_rated"], 0)
        self.assertEqual(
            profile["basis"]["titles"],
            profile["basis"]["watched"] + profile["basis"]["high_rated"],
        )
        self.assertIn("Drama", [entry["name"] for entry in profile["top_genres"]])
        self.assertTrue(
            profile["summary"].startswith(f"Taste profile from {profile['basis']['titles']} titles")
        )
        self.assertGreater(profile["avg_rating"], 0)
        self.assertEqual(
            [entry["label"] for entry in profile["rating_bands"][:4]],
            ["9+", "7-8.9", "5-6.9", "Under 5"],
        )
        self.assertEqual(
            sum(entry["count"] for entry in profile["rating_bands"]),
            profile["basis"]["titles"],
        )
        self.assertIn("typical_runtime_sec", profile)
        for group in ("top_genres", "top_directors", "top_cast", "favorite_categories"):
            self.assertLessEqual(len(profile[group]), 10)

    def test_empty_library_says_how_to_build_a_profile(self):
        with db.get_connection() as conn:
            conn.execute("DELETE FROM media_items")
            conn.commit()
        film_recommendations.invalidate()
        profile = film_recommendations.taste_profile()
        self.assertEqual(profile["basis"]["titles"], 0)
        self.assertEqual(
            profile["summary"],
            "Watch or rate a few titles to build a taste profile.",
        )


class MediaRecommendationTests(RecommendationFixtureMixin, unittest.TestCase):
    def _media_id(self, unique_key):
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT id FROM media_items WHERE unique_key = ?", (unique_key,)
            ).fetchone()
        return int(row[0])

    def test_similar_stays_in_the_category_and_explains_the_match(self):
        payload = film_recommendations.media_similar(self._media_id("test:alpha"), limit=10)
        titles = [item["title"] for item in payload["items"]]
        self.assertEqual(titles[0], "Beta")
        item = payload["items"][0]
        self.assertIn("Shared genre: Action and Thriller", item["reasons"])
        self.assertIn("Same director: Nolan", item["reasons"])
        self.assertIn("Shared cast: Actor A", item["reasons"])
        self.assertNotIn("Delta", titles)  # a TV row is not a movie match
        self.assertNotIn("Gamma", titles)  # shared rating alone is not a match
        self.assertNotIn("Alpha", titles)  # duplicate title excluded
        self.assertEqual(titles, ["Beta", "Seen", "In Progress"])

    def test_next_to_watch_excludes_watched_progress_failed_and_sourceless_rows(self):
        payload = film_recommendations.media_next_to_watch(limit=20)
        titles = [item["title"] for item in payload["items"]]
        for excluded in ("Watched Copy", "In Progress", "Failed Play", "No Source", "Seen"):
            with self.subTest(title=excluded):
                self.assertNotIn(excluded, titles)
        self.assertIn("Show S01E01", titles)
        self.assertLessEqual(sum(1 for title in titles if title.startswith("Show ")), 2)
        self.assertIn("Alpha", titles)

    def test_media_queue_has_a_readable_fallback_reason(self):
        payload = film_recommendations.media_next_to_watch(limit=20)
        for item in payload["items"]:
            with self.subTest(title=item["title"]):
                self.assertTrue(item["reasons"])
                self.assertGreaterEqual(item["score"], 0)
                self.assertLessEqual(item["score"], 100)

    def test_media_similar_is_read_only_and_deterministic(self):
        media_id = self._media_id("test:alpha")
        with db.get_connection() as conn:
            before = dict(conn.execute(
                "SELECT * FROM media_items WHERE id = ?", (media_id,)
            ).fetchone())
        first = film_recommendations.media_similar(media_id)
        second = film_recommendations.media_similar(media_id)
        with db.get_connection() as conn:
            after = dict(conn.execute(
                "SELECT * FROM media_items WHERE id = ?", (media_id,)
            ).fetchone())
        self.assertEqual(
            [item["id"] for item in first["items"]],
            [item["id"] for item in second["items"]],
        )
        self.assertEqual(before, after)

    def test_unknown_media_id_raises_lookup_error(self):
        with self.assertRaises(LookupError):
            film_recommendations.media_similar(999999)


class RecommendationCacheTests(RecommendationFixtureMixin, unittest.TestCase):
    def test_second_read_uses_the_short_cache_until_invalidation(self):
        with patch.object(
            db,
            "query_media_items_for_recommendations",
            wraps=db.query_media_items_for_recommendations,
        ) as query:
            film_recommendations.taste_profile()
            film_recommendations.taste_profile()
            self.assertEqual(query.call_count, 1)
            film_recommendations.invalidate()
            film_recommendations.taste_profile()
            self.assertEqual(query.call_count, 2)


class RecommendationRouteTests(RecommendationFixtureMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        from flask import Flask

        import routes_curated
        import routes_media

        app = Flask(__name__)
        app.register_blueprint(routes_curated.bp)
        app.register_blueprint(routes_media.bp)
        self.client = app.test_client()
        self.routes_curated = routes_curated

    def test_curated_similar_route_returns_scored_items(self):
        response = self.client.get(
            "/api/curated/feeds/general_top_500/g1/similar?limit=2"
        )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["items"]), 2)
        self.assertGreater(payload["items"][0]["score"], payload["items"][1]["score"])

    def test_curated_next_to_watch_route_returns_the_queue(self):
        response = self.client.get(
            "/api/curated/feeds/general_top_500/next-to-watch?limit=2"
        )
        payload = response.get_json()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(payload["items"]), 2)
        self.assertIn("taste", payload)

    def test_route_validates_limit_and_unknown_ids(self):
        for path in (
            "/api/curated/feeds/general_top_500/g1/similar?limit=0",
            "/api/curated/feeds/general_top_500/g1/similar?limit=abc",
            "/api/curated/feeds/general_top_500/next-to-watch?limit=999",
            "/api/media/1/similar?limit=-1",
            "/api/media/next-to-watch?limit=abc",
        ):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 400)
                self.assertFalse(response.get_json()["ok"])
                self.assertIn("limit", response.get_json()["error"])

        unknown_sub = self.client.get("/api/curated/feeds/not-a-feed/next-to-watch")
        self.assertEqual(unknown_sub.status_code, 404)
        unknown_film = self.client.get("/api/curated/feeds/general_top_500/missing/similar")
        self.assertEqual(unknown_film.status_code, 404)

    def test_media_routes_serve_similar_queue_and_taste_profile(self):
        similar = self.client.get("/api/media/1/similar").get_json()
        self.assertEqual(similar["items"][0]["title"], "Beta")
        queue = self.client.get("/api/media/next-to-watch?limit=3").get_json()
        self.assertEqual(len(queue["items"]), 3)
        profile = self.client.get("/api/recommendations/taste-profile").get_json()
        self.assertEqual(profile["profile"]["basis"]["watched"], 3)

    def test_unknown_media_route_is_a_404(self):
        response = self.client.get("/api/media/999999/similar")
        self.assertEqual(response.status_code, 404)
        self.assertFalse(response.get_json()["ok"])

    def test_watched_toggle_invalidates_the_cached_profile(self):
        film_recommendations.taste_profile()
        self.assertTrue(film_recommendations._CACHE)
        response = self.client.post("/api/media/2/watched", json={"is_watched": 1})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(film_recommendations._CACHE, {})

    def test_recommendation_reads_never_touch_the_catalog_writes(self):
        with patch.object(curated_films, "ensure_sub", side_effect=AssertionError("crawl")), \
                patch.object(db, "replace_curated_films", side_effect=AssertionError("write")), \
                patch.object(db, "upsert_media_item", side_effect=AssertionError("write")):
            for path in (
                "/api/curated/feeds/general_top_500/g1/similar",
                "/api/curated/feeds/general_top_500/next-to-watch",
                "/api/media/1/similar",
                "/api/media/next-to-watch",
                "/api/recommendations/taste-profile",
            ):
                with self.subTest(path=path):
                    self.assertEqual(self.client.get(path).status_code, 200)


if __name__ == "__main__":
    unittest.main()
