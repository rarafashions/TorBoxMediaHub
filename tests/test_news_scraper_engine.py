import os
import tempfile
import unittest
from unittest.mock import patch

import database_manager as db
import news_scraper_engine as scraper
import smart_news_db as smart_db


SAMPLE_HTML = """
<html>
<head>
<script type="application/ld+json">
{
  "@context": "https://schema.org",
  "@type": "ItemList",
  "itemListElement": [
    {"@type": "ListItem", "position": 1, "item": {"name": "Arrival (2016)", "url": "https://example.com/arrival", "image": "https://img.example.com/arrival.jpg", "aggregateRating": {"ratingValue": "7.9"}}},
    {"@type": "ListItem", "position": 2, "item": {"name": "Ex Machina (2014)", "url": "https://example.com/exmachina", "image": "https://img.example.com/ex.jpg", "aggregateRating": {"ratingValue": "7.7"}}}
  ]
}
</script>
</head>
<body>
  <h3>Blade Runner 2049 (2017)</h3>
</body>
</html>
"""


class NewsScraperEngineTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_dir = db.DB_DIR
        self._old_db_path = db.DB_PATH
        db.DB_DIR = self._tmp.name
        db.DB_PATH = os.path.join(self._tmp.name, "media.db")
        db.init_db()
        smart_db.init_smart_db()

    def tearDown(self):
        db.DB_DIR = self._old_db_dir
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    def test_extract_media_candidates_from_json_ld_and_headings(self):
        items = scraper.extract_media_candidates_from_html(
            SAMPLE_HTML,
            source_name="IMDb Lists",
            source_url="https://www.imdb.com/list/ls063596142/",
            category="general",
        )
        titles = [x["title"] for x in items]
        self.assertIn("Arrival", titles)
        self.assertIn("Ex Machina", titles)
        self.assertIn("Blade Runner 2049", titles)
        self.assertEqual(items[0]["year"], 2016)
        self.assertEqual(items[0]["poster_url"], "https://img.example.com/arrival.jpg")

    def test_blocked_html_returns_blocked_status_without_bypass(self):
        blocked = "<html><title>Attention Required! | Cloudflare</title><div>Verify you are human</div></html>"
        self.assertTrue(scraper._is_blocked_html(blocked))

    def test_scrape_source_live_uses_cache_on_second_call(self):
        fake_res = {"ok": True, "status": "ok", "tier": "tier1_http", "items": [{"title": "Dune", "year": 2021}], "note": "ok"}
        with patch.object(scraper, "scrape_http_url", return_value=fake_res) as mock_http:
            first = scraper.scrape_source_live(
                "https://example.com/list",
                source_name="TestList",
                category="general",
                use_playwright=False,
            )
            second = scraper.scrape_source_live(
                "https://example.com/list",
                source_name="TestList",
                category="general",
                use_playwright=False,
            )
        self.assertFalse(first["cached"])
        self.assertTrue(second["cached"])
        self.assertEqual(mock_http.call_count, 1)

    def test_playwright_empty_falls_back_to_http_but_blocked_does_not(self):
        http_result = {"ok": True, "status": "ok", "tier": "tier1_http", "items": [{"title": "Fixture"}]}
        with patch.object(scraper, "PLAYWRIGHT_AVAILABLE", True), \
             patch.object(scraper, "scrape_with_playwright", return_value={"ok": True, "status": "ok", "items": []}) as browser, \
             patch.object(scraper, "scrape_http_url", return_value=http_result) as http:
            result = scraper.scrape_source_live("https://example.com/list", source_name="Fixture", category="general", force=True)
        self.assertEqual(result["tier"], "tier1_http")
        browser.assert_called_once()
        http.assert_called_once()
        with patch.object(scraper, "PLAYWRIGHT_AVAILABLE", True), \
             patch.object(scraper, "scrape_with_playwright", return_value={"ok": False, "status": "blocked", "items": []}), \
             patch.object(scraper, "scrape_http_url") as http:
            result = scraper.scrape_source_live("https://example.com/list", source_name="Fixture", category="general", force=True)
        self.assertEqual(result["status"], "blocked")
        http.assert_not_called()
        with patch.object(scraper, "PLAYWRIGHT_AVAILABLE", True), \
             patch.object(scraper, "scrape_with_playwright", return_value={"ok": True, "status": "ok", "items": []}), \
             patch.object(scraper, "scrape_http_url", return_value={"ok": False, "status": "error", "items": []}):
            result = scraper.scrape_source_live("https://example.com/list", source_name="Fixture", category="general", force=True)
        self.assertEqual(result["status"], "error")


if __name__ == "__main__":
    unittest.main()
