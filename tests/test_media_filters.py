"""Server-side Your Videos filters (``/api/media``).

These tests pin the filter contract the ``Your Videos`` view relies on:
search across cast/director/genre, year/rating/duration bounds, genre OR/AND,
metadata completeness, watch progress, deterministic sorting, validation on
invalid values, and the lightweight facet counts used by the sidebar.
"""

import os
import tempfile
import unittest

import database_manager as db


class MediaFilterFixtureMixin:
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
        self._seed()

    def tearDown(self):
        (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR) = self._old
        self.temp_dir.cleanup()

    def _seed(self):
        rows = [
            # title, category, source, year, rating, runtime, director,
            # genres_json, actresses_json, plot, poster_path, has_metadata,
            # watched, watch_pos, watch_dur, created_at
            ("Alpha", "general_movie", "cloud", 2020, 8.0, 120, "Nolan",
             '["Action", "Thriller"]', '["Actor A"]', "Plot A", "/tmp/a.jpg", 1, 0, 0, 0,
             "2026-01-01"),
            ("Beta", "general_movie", "local", 2010, 6.0, 45, "Director B",
             '["Drama"]', '["Actor B"]', "Plot B", "", 1, 1, 0, 0, "2026-01-02"),
            ("Gamma", "indo_movie", "cloud", 1995, 7.0, 90, "Director C",
             '["Action", "Drama"]', '["Actor C"]', "Plot C", "/tmp/c.jpg", 0, 0, 0, 0,
             "2026-01-03"),
            ("Delta", "tv_show", "local", 2024, 0, 30, "",
             "[]", "[]", "", "", 0, 0, 300, 1200, "2026-01-04"),
            ("Epsilon", "anime", "cloud", 2020, 9.0, 150, "Nolan",
             '["Action"]', '["Actor A", "Actor E"]', "Plot E", "/tmp/e.jpg", 1, 0, 0, 0,
             "2026-01-05"),
        ]
        with db.get_connection() as conn:
            conn.executemany(
                """
                INSERT INTO media_items
                    (unique_key, file_name, title, content_category, source_type, year, rating,
                     runtime, director, genres_json, actresses_json, plot, local_poster_path,
                     has_metadata, is_watched, watch_position_sec, watch_duration_sec,
                     created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (f"test:{row[0]}", f"{row[0]}.mkv") + row + (row[15],)
                    for row in rows
                ],
            )

    def _titles(self, **kwargs):
        kwargs.setdefault("playlist_scope", "all")
        return [item["title"] for item in db.query_media_items(**kwargs)]

    def _count(self, **kwargs):
        kwargs.setdefault("playlist_scope", "all")
        return db.count_media_items(**kwargs)


class MediaFilterQueryTests(MediaFilterFixtureMixin, unittest.TestCase):
    def test_search_covers_director_cast_and_genre(self):
        self.assertEqual(self._titles(search="Nolan", sort_by="title_asc"), ["Alpha", "Epsilon"])
        self.assertEqual(self._titles(search="Actor E"), ["Epsilon"])
        self.assertEqual(self._titles(search="Thriller"), ["Alpha"])

    def test_year_and_rating_bounds(self):
        self.assertEqual(self._titles(year_from=2020, sort_by="title_asc"), ["Alpha", "Delta", "Epsilon"])
        self.assertEqual(self._titles(year_to=1999), ["Gamma"])
        self.assertEqual(self._titles(rating_min=7, sort_by="title_asc"), ["Alpha", "Epsilon", "Gamma"])
        self.assertEqual(self._count(year_from=2020), 3)
        self.assertEqual(self._count(rating_min=7), 3)

    def test_genre_or_and_modes(self):
        self.assertEqual(self._titles(genre="Action,Drama", genre_mode="or", sort_by="title_asc"),
                         ["Alpha", "Beta", "Epsilon", "Gamma"])
        self.assertEqual(self._titles(genre="Action,Drama", genre_mode="and"), ["Gamma"])
        # Legacy single-term callers keep the substring behaviour.
        self.assertEqual(self._titles(genre="Action", sort_by="title_asc"),
                         ["Alpha", "Epsilon", "Gamma"])

    def test_duration_bounds_are_minutes(self):
        self.assertEqual(self._titles(duration_min=60, sort_by="title_asc"), ["Alpha", "Epsilon", "Gamma"])
        self.assertEqual(self._titles(duration_max=45, sort_by="title_asc"), ["Beta", "Delta"])

    def test_director_and_cast_filters(self):
        self.assertEqual(self._titles(director="Nolan", sort_by="title_asc"), ["Alpha", "Epsilon"])
        self.assertEqual(self._titles(cast="Actor B"), ["Beta"])

    def test_metadata_completeness_and_poster(self):
        complete = self._titles(metadata="complete", sort_by="title_asc")
        self.assertEqual(complete, ["Alpha", "Epsilon"])
        incomplete = self._titles(metadata="incomplete", sort_by="title_asc")
        self.assertEqual(incomplete, ["Beta", "Delta", "Gamma"])
        self.assertEqual(self._titles(metadata="poster", sort_by="title_asc"),
                         ["Alpha", "Epsilon", "Gamma"])
        self.assertEqual(self._titles(metadata="no_poster", sort_by="title_asc"),
                         ["Beta", "Delta"])

    def test_watch_status_in_progress(self):
        self.assertEqual(self._titles(watched_status="watched"), ["Beta"])
        self.assertEqual(self._titles(watched_status="in_progress"), ["Delta"])

    def test_category_indo_groups_indo_movie(self):
        self.assertEqual(self._titles(category="indo"), ["Gamma"])
        self.assertEqual(self._titles(category="general_movie", sort_by="title_asc"),
                         ["Alpha", "Beta"])

    def test_sorts_are_deterministic(self):
        # metadata_desc: completeness tie-break then rating DESC -> Epsilon (9.0).
        self.assertEqual(self._titles(sort_by="metadata_desc")[:2], ["Epsilon", "Alpha"])
        self.assertEqual(self._titles(sort_by="runtime_asc")[0], "Delta")
        self.assertEqual(self._titles(sort_by="runtime_desc")[0], "Epsilon")
        self.assertEqual(self._titles(sort_by="title_desc")[0], "Gamma")
        self.assertEqual(self._titles(sort_by="year_asc")[0], "Gamma")
        self.assertEqual(self._titles(sort_by="rating_desc")[0], "Epsilon")
        self.assertEqual(self._titles(sort_by="rating_asc")[0], "Delta")

    def test_count_matches_query_for_every_filter(self):
        filters = dict(search="Nolan", year_from=2000, rating_min=5, genre="Action",
                       genre_mode="or", duration_min=30, metadata="complete")
        self.assertEqual(
            self._count(**filters), len(self._titles(**filters))
        )


class MediaFilterRouteTests(MediaFilterFixtureMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        import app

        self.client = app.app.test_client()

    def test_facets_group_categories(self):
        body = self.client.get("/api/media/facets").get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["total"], 5)
        self.assertEqual(body["categories"]["general_movie"], 2)
        self.assertEqual(body["categories"]["indo_movie"], 1)

    def test_invalid_params_return_400(self):
        for query in (
            "?sort_by=bogus",
            "?metadata=bogus",
            "?genre_mode=xor",
            "?year_from=abc",
            "?rating_min=abc",
            "?duration_min=abc",
        ):
            with self.subTest(query=query):
                response = self.client.get("/api/media" + query)
                self.assertEqual(response.status_code, 400)
                self.assertIn("error", response.get_json())

    def test_route_returns_filtered_items_and_total(self):
        body = self.client.get("/api/media?playlist_scope=all&metadata=complete").get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["total"], 2)
        self.assertEqual({item["title"] for item in body["items"]}, {"Alpha", "Epsilon"})

    def test_compact_payload_drops_heavy_fields(self):
        body = self.client.get("/api/media?playlist_scope=all&compact=1").get_json()
        self.assertTrue(body["items"])
        for item in body["items"]:
            self.assertNotIn("plot", item)
            self.assertNotIn("actresses", item)

    def test_full_payload_keeps_rich_fields(self):
        body = self.client.get("/api/media?playlist_scope=all").get_json()
        alpha = next(item for item in body["items"] if item["title"] == "Alpha")
        self.assertEqual(alpha["plot"], "Plot A")
        self.assertEqual(alpha["actresses"], ["Actor A"])


if __name__ == "__main__":
    unittest.main()
