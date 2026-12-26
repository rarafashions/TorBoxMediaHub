import os
import tempfile
import unittest
from unittest.mock import patch

import artists_service as artists_svc
import database_manager as db


class ArtistsServiceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmp.name, "test_artists.db")
        db.init_db()
        artists_svc.ensure_artists_schema()

    def tearDown(self):
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    def test_separates_general_and_adult_artists_from_library(self):
        with db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO media_items (unique_key, source_type, title, file_name, content_category, is_adult, year, director, cast_json, actresses_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
                """,
                ("u1", "local", "Dune: Part Two", "Dune.mkv", "general_movie", 0, 2024, "Denis Villeneuve", '["Timothee Chalamet"]', '["Florence Pugh"]',),
            )
            conn.execute(
                """
                INSERT INTO media_items (unique_key, source_type, title, file_name, content_category, is_adult, year, director, cast_json, actresses_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')
                """,
                ("u2", "local", "SNOS-535 Sample", "SNOS-535.mp4", "jav", 1, 2026, "", "[]", '["Kawakitasaika"]'),
            )
            conn.commit()

        res = artists_svc.sync_artists_from_library()
        self.assertTrue(res["ok"])
        self.assertEqual(res["general_artists"], 3)  # Timothee Chalamet + Florence Pugh + Denis Villeneuve
        self.assertEqual(res["adult_artists"], 1)    # Kawakitasaika

        gen = artists_svc.list_artists(category="general")
        adu = artists_svc.list_artists(category="adult")
        self.assertEqual({a["name"] for a in gen["artists"]}, {"Timothee Chalamet", "Florence Pugh", "Denis Villeneuve"})
        self.assertEqual({a["name"] for a in adu["artists"]}, {"Kawakitasaika"})
        self.assertEqual(adu["artists"][0]["sub_type"], "jav")

    def test_parses_javword_actors_and_detail_works(self):
        list_html = """
        <html><body>
          <a href="/en/a/1044864">
            <img src="https://img.javword.com/actors/1044864.webp" />
            Kawakitasaika 河北彩花 H Cup 149 cm 39 works
          </a>
          <a href="/en/actors?gender=female&page=2">Next</a>
        </body></html>
        """
        detail_html = """
        <html><body>
          <h1>Kawakitasaika</h1>
          <a href="/en/v/SNOS-535">SUB MAG ★ 5.0 SNOS-535 Beautiful, Long-Legged</a>
        </body></html>
        """

        class FakeResp:
            def __init__(self, text):
                self.status_code = 200
                self.text = text

        with patch.object(artists_svc.requests, "get", side_effect=[FakeResp(list_html), FakeResp(detail_html)]):
            scrape_res = artists_svc.scrape_javword_actors(start_page=1, max_pages=1)
            self.assertTrue(scrape_res["ok"])
            self.assertEqual(scrape_res["actors_upserted"], 1)
            self.assertTrue(scrape_res["has_more"])
            self.assertEqual(scrape_res["next_page"], 2)

            listed = artists_svc.list_artists(category="adult", q="Kawakitasaika")
            aid = listed["artists"][0]["id"]
            detail = artists_svc.get_artist_detail(aid)
            self.assertTrue(detail["ok"])
            self.assertEqual(len(detail["works"]), 1)
            self.assertEqual(detail["works"][0]["release_code"], "SNOS-535")
            self.assertEqual(detail["works"][0]["has_sub"], 1)
            self.assertEqual(detail["works"][0]["rating"], 5.0)
