"""Smart News reference feed integration using an isolated database and mocks."""
import os
import tempfile
import unittest
from unittest import mock

import database_manager as db
import smart_news_db as smart_db
import smart_news_service as news
from task_state import TaskCancelled


class ReferenceScraperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_dir, self.old_path = db.DB_DIR, db.DB_PATH
        db.DB_DIR = os.path.join(self.tmp.name, "database")
        os.makedirs(db.DB_DIR)
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.init_db()
        smart_db.init_smart_db()

    def tearDown(self):
        db.DB_DIR, db.DB_PATH = self.old_dir, self.old_path
        self.tmp.cleanup()

    @staticmethod
    def scrape(url, *, source_name, category, **kwargs):
        if "metacritic" in url or "xbiz" in url:
            return {"ok": False, "status": "blocked", "items": []}
        if category == "general":
            return {"ok": True, "items": [
                {"title": "Fixture Mystery Film", "year": 2024,
                 "poster_url": "https://images.example.invalid/poster.jpg",
                 "source_url": "https://www.criterion.com/films/fixture"},
                {"title": "Navigation heading", "source_url": url},
            ]}
        return {"ok": True, "items": [
            {"title": "Fixture Adult Award", "year": 2024,
             "source_url": "https://avn.com/awards/fixture"},
        ]}

    def test_refresh_uses_reference_feeds_without_tmdb_and_preserves_old_rows(self):
        smart_db.upsert_pick({"pick_key": "tmdb_trend_old", "category": "general",
                              "title": "Old saved fixture", "source_name": "TMDB"})
        with mock.patch.object(news.scraper_eng, "scrape_source_live", side_effect=self.scrape) as scrape, \
             mock.patch.object(news, "_fetch_rss_articles", return_value=0), \
             mock.patch.object(news.scraper_eng, "scrape_article_content", return_value={"ok": False}), \
             mock.patch.object(news.meta_eng.HTTP_SESSION, "get", side_effect=AssertionError("unexpected TMDb HTTP")) as http:
            result = news.refresh_news_feed("all")
            news.refresh_news_feed("all")
        http.assert_not_called()
        self.assertTrue(result["ok"])
        self.assertIn("blocked", result["note"])
        self.assertEqual(scrape.call_count, 8)
        self.assertTrue(all(call.kwargs["use_playwright"] for call in scrape.call_args_list))
        with smart_db.get_connection() as conn:
            rows = conn.execute("SELECT title, category, source_name FROM smart_curated_picks WHERE title LIKE 'Fixture %' OR pick_key = 'tmdb_trend_old'").fetchall()
            run = conn.execute("SELECT sources_checked FROM smart_sync_runs WHERE category = 'all' ORDER BY id DESC LIMIT 1").fetchone()
        matches = [(r["title"], r["category"], r["source_name"]) for r in rows]
        self.assertEqual(sum(r[0] == "Fixture Mystery Film" for r in matches), 1)
        self.assertTrue(any(r[0] == "Fixture Adult Award" and r[1] == "adult" for r in matches))
        self.assertTrue(any(r[0] == "Old saved fixture" and r[2] == "TMDB" for r in matches))
        self.assertEqual(run["sources_checked"], 8)

    def test_topic_filters_by_query_and_reports_unavailable_sources(self):
        with mock.patch.object(news.scraper_eng, "scrape_source_live", side_effect=self.scrape), \
             mock.patch.object(news.meta_eng.HTTP_SESSION, "get", side_effect=AssertionError("unexpected TMDb HTTP")) as http:
            result = news.explore_topic("general", "Fixture Mystery", refresh=True)
        http.assert_not_called()
        self.assertTrue(any(p["title"] == "Fixture Mystery Film" for p in result["picks"]))
        self.assertFalse(any(p["title"] == "Navigation heading" for p in result["picks"]))
        self.assertTrue(any("blocked" in n for n in result["source_notices"]))

    def test_cancelled_scrape_stops_without_contacting_other_sources(self):
        with mock.patch.object(news.scraper_eng, "scrape_source_live", side_effect=TaskCancelled()) as scrape:
            with self.assertRaises(TaskCancelled):
                news._reference_scrape_picks("general")
        scrape.assert_called_once()

    def test_http_only_option_propagates_to_reference_sources(self):
        with mock.patch.object(news.scraper_eng, "scrape_source_live", side_effect=self.scrape) as scrape:
            news.explore_topic("general", "Fixture Mystery", refresh=True, use_playwright=False)
        self.assertEqual(scrape.call_count, 2)
        self.assertTrue(all(call.kwargs["use_playwright"] is False for call in scrape.call_args_list))

    def test_source_name_query_includes_titles_from_that_reference(self):
        with mock.patch.object(news.scraper_eng, "scrape_source_live", side_effect=self.scrape):
            result = news.explore_topic("general", "The Criterion Collection New Releases", refresh=True)
        self.assertTrue(any(p["title"] == "Fixture Mystery Film" for p in result["picks"]))


if __name__ == "__main__":
    unittest.main()
