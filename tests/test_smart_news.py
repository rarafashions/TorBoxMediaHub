"""Tests for dedicated Smart App database (smart_app.db) and /api/news endpoints."""

import os
import tempfile
import unittest
from unittest import mock

import app as flask_app
import database_manager as db
import smart_news_db as smart_db
import smart_news_service as smart_svc


class TestSmartNewsApp(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self._orig_db_dir = db.DB_DIR
        self._orig_db_path = db.DB_PATH
        db.DB_DIR = os.path.join(self._tmpdir.name, "database")
        os.makedirs(db.DB_DIR, exist_ok=True)
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.init_db()
        smart_db.init_smart_db()
        self.client = flask_app.app.test_client()

    def tearDown(self):
        db.DB_DIR = self._orig_db_dir
        db.DB_PATH = self._orig_db_path
        self._tmpdir.cleanup()

    def test_smart_db_created_and_seeded_with_general_and_adult(self):
        self.assertTrue(os.path.isfile(smart_db.get_smart_db_path()))
        gen = smart_svc.get_news_payload("general")
        adult = smart_svc.get_news_payload("adult")
        self.assertGreaterEqual(len(gen["articles"]), 3)
        self.assertGreaterEqual(len(gen["picks"]), 5)
        self.assertGreaterEqual(len(gen["keywords"]), 5)
        self.assertGreaterEqual(len(gen["sources"]), 6)

        self.assertGreaterEqual(len(adult["articles"]), 3)
        self.assertGreaterEqual(len(adult["picks"]), 4)
        self.assertGreaterEqual(len(adult["keywords"]), 4)
        self.assertGreaterEqual(len(adult["sources"]), 5)

    def test_news_picks_mark_items_in_library(self):
        db.upsert_media_item(
            {
                "unique_key": "local:parasite.mkv",
                "source_type": "local",
                "file_name": "Parasite.2019.mkv",
                "title": "Parasite",
                "normalized_title": "Parasite",
                "content_category": "general_movie",
            }
        )
        gen = smart_svc.get_news_payload("general")
        parasite = next((p for p in gen["picks"] if p["title"] == "Parasite"), None)
        self.assertIsNotNone(parasite)
        self.assertTrue(parasite["in_library"])
        self.assertIsNotNone(parasite["media_id"])

    def test_news_routes_and_page_shells(self):
        for route in ("/news", "/news/general", "/news/adult"):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200)

        api_gen = self.client.get("/api/news/feed?category=general&type=awards")
        self.assertEqual(api_gen.status_code, 200)
        data = api_gen.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["category"], "general")
        self.assertTrue(all(a["article_type"] == "awards" for a in data["articles"]))

        with mock.patch("metadata_engine.HTTP_SESSION.get") as m_get:
            m_get.return_value = mock.MagicMock(status_code=200)
            m_get.return_value.json.return_value = {"results": []}
            ref = self.client.post("/api/news/refresh", json={"category": "general"})
            self.assertEqual(ref.status_code, 200)
            self.assertTrue(ref.get_json()["ok"])


if __name__ == "__main__":
    unittest.main()
