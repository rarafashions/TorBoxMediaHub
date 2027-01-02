"""Tests for dedicated Smart App database (smart_app.db) and /api/news endpoints."""

import os
import tempfile
import unittest
from unittest import mock

import app as flask_app
import database_manager as db
import smart_news_db as smart_db
import smart_news_service as smart_svc
from task_test_helpers import wait_task_result


class TestNewsArticleBodyCompleteness(unittest.TestCase):
    def test_tmhs_featured_pick_block_cannot_push_short_rss_body_over_full_floor(self):
        body = f"{'a' * 190}\n\n{'b' * 190}\n\nFeatured in this guide: {'pick · ' * 24}"
        chars, paragraphs = smart_svc._news_article_body_completeness(body)

        self.assertLess(chars, 400)
        self.assertEqual(paragraphs, 2)
        self.assertEqual(smart_svc._classify_news_article_content("rss_avn_1", body)["content_status"], "short_update")

    def test_genuine_two_paragraph_full_article_remains_full_with_pick_block(self):
        body = f"{'a' * 205}\n\n{'b' * 205}\n\nFeatured in this guide: {'pick · ' * 24}"

        self.assertEqual(smart_svc._news_article_body_completeness(body), (411, 2))
        self.assertEqual(smart_svc._classify_news_article_content("rss_avn_2", body)["content_status"], "full_article")

    def test_marker_absent_and_short_paragraphs_keep_existing_thresholds(self):
        full_body = f"{'a' * 200}\n\n{'b' * 200}"
        one_paragraph = "a" * 500
        short_body = f"{'a' * 150}\n\n{'b' * 150}"

        self.assertEqual(smart_svc._news_article_body_completeness(full_body), (401, 2))
        self.assertEqual(smart_svc._classify_news_article_content("rss_rt_1", full_body)["content_status"], "full_article")
        self.assertEqual(smart_svc._news_article_body_completeness(one_paragraph), (500, 1))
        self.assertEqual(smart_svc._classify_news_article_content("rss_rt_2", one_paragraph)["content_status"], "short_update")
        self.assertEqual(smart_svc._classify_news_article_content("editorial_guide", short_body)["content_status"], "curated_guide")

    def test_all_featured_pick_blocks_are_excluded_but_not_removed_from_body(self):
        body = f"{'a' * 200}\n\nFeatured in this guide: first pick\n\n{'b' * 200}\n\nFeatured in this guide: second pick"

        self.assertEqual(smart_svc._news_article_body_completeness(body), (401, 2))
        self.assertIn("Featured in this guide: first pick", body)
        self.assertIn("Featured in this guide: second pick", body)


class TestSmartNewsApp(unittest.TestCase):
    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        scraper = mock.patch("news_scraper_engine.scrape_source_live", return_value={"ok": False, "status": "offline", "items": []})
        scraper.start()
        self.addCleanup(scraper.stop)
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

    def test_rss_article_identity_uses_publisher_guid_and_keeps_same_title_stories_separate(self):
        first_key = smart_svc._rss_article_key(
            "adult", "", "publisher-item-001", "Industry update", "2026-12-31", "https://feeds.example.test/news.xml", "example_news"
        )
        same_story_key = smart_svc._rss_article_key(
            "adult", "", "publisher-item-001", "Updated headline", "2027-01-01", "https://feeds.example.test/news.xml", "example_news"
        )
        other_story_key = smart_svc._rss_article_key(
            "adult", "", "publisher-item-002", "Industry update", "2026-12-31", "https://feeds.example.test/news.xml", "example_news"
        )
        same_guid_other_feed_key = smart_svc._rss_article_key(
            "adult", "", "publisher-item-001", "Industry update", "2026-12-31", "https://feeds.example.test/news.xml", "other_news"
        )

        self.assertEqual(first_key, same_story_key)
        self.assertNotEqual(first_key, other_story_key)
        self.assertNotEqual(first_key, same_guid_other_feed_key)

        fallback_first = smart_svc._rss_article_key(
            "adult", "", "", "Industry update", "2026-12-31", "https://feeds.example.test/news.xml", "example_news"
        )
        fallback_different_day = smart_svc._rss_article_key(
            "adult", "", "", "Industry update", "2027-01-01", "https://feeds.example.test/news.xml", "example_news"
        )
        fallback_different_publisher = smart_svc._rss_article_key(
            "adult", "", "", "Industry update", "2026-12-31", "https://feeds.example.test/news.xml", "other_news"
        )
        self.assertNotEqual(fallback_first, fallback_different_day)
        self.assertNotEqual(fallback_first, fallback_different_publisher)

    def test_canonical_article_url_collapses_tracking_and_www_aliases(self):
        first = smart_svc._canonical_article_url(
            "https://www.example.test/story/?utm_source=feed&fbclid=tracking&edition=weekly#comments"
        )
        second = smart_svc._canonical_article_url("http://example.test/story?edition=weekly")

        self.assertEqual(first, second)

    def test_atom_entry_prefers_alternate_link_and_reads_opaque_id(self):
        entry = smart_svc.ET.fromstring(
            "<entry xmlns='http://www.w3.org/2005/Atom'>"
            "<link rel='self' href='https://feed.example.test/items/1'/>"
            "<link rel='alternate' href='https://publisher.example.test/story/1?utm_source=feed'/>"
            "<id>tag:publisher.example.test,2026:story-1</id>"
            "</entry>"
        )

        self.assertEqual(
            smart_svc._rss_entry_link_and_guid(entry),
            ("https://publisher.example.test/story/1?utm_source=feed", "tag:publisher.example.test,2026:story-1"),
        )

    def test_rss_refresh_keeps_distinct_same_title_guids_and_is_idempotent(self):
        rss_xml = (
            "<rss version='2.0'><channel>"
            "<item><title>Industry Update</title><guid>story-001</guid>"
            "<description>First separately published report.</description>"
            "<pubDate>Wed, 31 Dec 2026 10:00:00 GMT</pubDate></item>"
            "<item><title>Industry Update</title><guid>story-002</guid>"
            "<description>Second report with a different publisher identifier.</description>"
            "<pubDate>Wed, 31 Dec 2026 11:00:00 GMT</pubDate></item>"
            "</channel></rss>"
        )
        rss_response = mock.MagicMock(status_code=200, text=rss_xml)
        with mock.patch("metadata_engine.HTTP_SESSION.get", return_value=rss_response):
            with smart_db.get_connection() as conn:
                first_result = {}
                first_count = smart_svc._fetch_rss_articles(
                    "https://feeds.example.test/news.xml",
                    category="adult",
                    article_type="hot_news",
                    source_name="Example Publisher",
                    badge_label="Live Example",
                    source_key="example_news",
                    conn=conn,
                    result_out=first_result,
                )
                conn.commit()

                second_result = {}
                second_count = smart_svc._fetch_rss_articles(
                    "https://feeds.example.test/news.xml",
                    category="adult",
                    article_type="hot_news",
                    source_name="Example Publisher",
                    badge_label="Live Example",
                    source_key="example_news",
                    conn=conn,
                    result_out=second_result,
                )
                conn.commit()
                rows = conn.execute(
                    "SELECT article_key FROM smart_news_articles "
                    "WHERE category = 'adult' AND source_name = 'Example Publisher'"
                ).fetchall()

        self.assertEqual(first_count, 2)
        self.assertEqual(first_result["items_upserted"], 2)
        self.assertEqual(second_count, 0)
        self.assertEqual(second_result["status"], "no_new_items")
        self.assertEqual(len(rows), 2)
        self.assertEqual(len({row["article_key"] for row in rows}), 2)

    def test_rss_refresh_reuses_legacy_key_for_canonical_url_alias(self):
        legacy_key = "rss_adult_title_legacy_story"
        smart_db.upsert_article(
            {
                "article_key": legacy_key,
                "category": "adult",
                "article_type": "hot_news",
                "title": "Legacy Story",
                "summary": "Previously stored source text.",
                "source_name": "Example Publisher",
                "source_url": "https://www.example.test/story/?utm_source=old",
            }
        )
        rss_xml = (
            "<rss version='2.0'><channel><item>"
            "<title>Legacy Story</title>"
            "<link>http://example.test/story/?fbclid=new-tracking</link>"
            "<guid>legacy-story-001</guid>"
            "<description>Updated source text for this existing story.</description>"
            "</item></channel></rss>"
        )
        rss_response = mock.MagicMock(status_code=200, text=rss_xml)
        with mock.patch("metadata_engine.HTTP_SESSION.get", return_value=rss_response):
            with smart_db.get_connection() as conn:
                smart_svc._fetch_rss_articles(
                    "https://feeds.example.test/news.xml",
                    category="adult",
                    article_type="hot_news",
                    source_name="Example Publisher",
                    badge_label="Live Example",
                    source_key="example_news",
                    conn=conn,
                )
                conn.commit()
                rows = conn.execute(
                    "SELECT article_key FROM smart_news_articles "
                    "WHERE category = 'adult' AND source_name = 'Example Publisher'"
                ).fetchall()

        self.assertEqual([row["article_key"] for row in rows], [legacy_key])

    def test_smart_db_created_and_seeded_with_general_and_adult(self):
        self.assertTrue(os.path.isfile(smart_db.get_smart_db_path()))
        with mock.patch("metadata_engine.HTTP_SESSION.get", side_effect=OSError("offline")):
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
        with mock.patch("metadata_engine.HTTP_SESSION.get", side_effect=OSError("offline")):
            gen = smart_svc.get_news_payload("general")
        parasite = next((p for p in gen["picks"] if p["title"] == "Parasite"), None)
        self.assertIsNotNone(parasite)
        self.assertTrue(parasite["in_library"])
        self.assertIsNotNone(parasite["media_id"])

    def test_news_payload_labels_rss_short_when_tmhs_pick_block_is_the_only_length_overage(self):
        body = f"{'a' * 190}\n\n{'b' * 190}\n\nFeatured in this guide: {'pick · ' * 24}"
        article = {
            "id": 99, "article_key": "rss_avn_fixture", "category": "adult",
            "title": "Fixture AVN item", "source_name": "AVN News",
            "source_url": "https://avn.example.test/item", "published_at": "2027-01-01",
            "body_text": body, "summary": "Fixture summary", "cover_url": "",
        }
        with mock.patch.object(smart_svc, "ensure_seeded"), mock.patch.object(
            smart_db, "get_news_feed", return_value={"articles": [article], "picks": []}
        ):
            payload = smart_svc.get_news_payload("adult")

        self.assertEqual(payload["articles"][0]["content_status"], "short_update")
        self.assertEqual(payload["articles"][0]["content_label"], "Short feed update")
        self.assertIn("Featured in this guide:", payload["articles"][0]["body_text"])

    def test_news_routes_and_page_shells(self):
        for route in ("/news", "/news/general", "/news/adult"):
            resp = self.client.get(route)
            self.assertEqual(resp.status_code, 200)

        rss_xml = (
            "<?xml version='1.0' encoding='UTF-8'?>"
            "<rss version='2.0'><channel><title>RT</title>"
            "<item><title>Live Critics Pick 2026</title>"
            "<link>https://editorial.rottentomatoes.com/article/live</link>"
            "<description>&lt;p&gt;Fresh editorial roundup.&lt;/p&gt;</description>"
            "</item></channel></rss>"
        )
        rss_resp = mock.MagicMock(status_code=200, text=rss_xml)
        with mock.patch("metadata_engine.HTTP_SESSION.get", return_value=rss_resp):
            ref = self.client.post("/api/news/refresh", json={"category": "general"})
            self.assertEqual(ref.status_code, 200)
            self.assertTrue(ref.get_json()["ok"])
            ref_result = wait_task_result(self.client, ref)
            self.assertGreaterEqual(ref_result["articles_upserted"], 1)

        exp = self.client.post(
            "/api/news/explore",
            json={"category": "general", "query": "sci-fi mystery", "label": "Mind-bending sci-fi", "keyword_key": "kw_gen_mind_bending"},
        )
        self.assertEqual(exp.status_code, 200)
        exp_data = exp.get_json()
        self.assertTrue(exp_data["ok"])
        exp_result = wait_task_result(self.client, exp)
        self.assertGreaterEqual(len(exp_result["picks"]), 1)

        api_gen = self.client.get("/api/news/feed?category=general&type=awards")
        self.assertEqual(api_gen.status_code, 200)
        data = api_gen.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["category"], "general")
        self.assertTrue(all(a["article_type"] == "awards" for a in data["articles"]))

    def test_brief_points_are_article_specific_and_not_generic_fallback(self):
        with mock.patch("metadata_engine.HTTP_SESSION.get", side_effect=OSError("offline")):
            gen = smart_svc.get_news_payload("general")
            adult = smart_svc.get_news_payload("adult")

        gen_by_key = {a["article_key"]: a for a in gen["articles"]}
        adult_by_key = {a["article_key"]: a for a in adult["articles"]}

        self.assertNotEqual(
            gen_by_key["gen_digital_4k_drops"]["brief_points"],
            gen_by_key["gen_popular_30_rt"]["brief_points"],
        )
        self.assertNotEqual(
            gen_by_key["gen_boutique_4k_vault"]["brief_points"],
            gen_by_key["gen_popular_30_rt"]["brief_points"],
        )
        self.assertNotEqual(
            adult_by_key["adult_fanza_jav_charts"]["brief_points"],
            adult_by_key["adult_avn_awards_spotlight"]["brief_points"],
        )
        self.assertNotEqual(
            adult_by_key["adult_hk_erotic_cinema_archive"]["brief_points"],
            adult_by_key["adult_avn_awards_spotlight"]["brief_points"],
        )

        # Verify gen_digital_4k_drops has linked picks in the feed.
        drops_id = gen_by_key["gen_digital_4k_drops"]["id"]
        linked_titles = {p["title"] for p in gen["picks"] if p.get("article_id") == drops_id}
        self.assertIn("Conclave", linked_titles)

        # Dynamic RSS article gets source-specific brief points instead of fallback.
        smart_db.upsert_article(
            {
                "article_key": "rss_general_custom_story",
                "category": "general",
                "article_type": "hot_news",
                "title": "Custom Indie Spotlight",
                "subtitle": "Live from IndieWire",
                "summary": "Festival breakout coverage from IndieWire.",
                "source_name": "IndieWire",
                "tags": ["indie", "festival"],
            }
        )
        with mock.patch("metadata_engine.HTTP_SESSION.get", side_effect=OSError("offline")):
            gen2 = smart_svc.get_news_payload("general")
        custom = next(a for a in gen2["articles"] if a["article_key"] == "rss_general_custom_story")
        self.assertIn("IndieWire", custom["brief_points"][0]["heading"])
        self.assertNotEqual(custom["brief_points"], gen_by_key["gen_popular_30_rt"]["brief_points"])

    def test_news_feed_deduplicates_duplicate_titles(self):
        smart_svc.ensure_seeded()
        smart_db.upsert_pick(
            {
                "pick_key": "topic_dup_interstellar_1",
                "category": "general",
                "title": "Interstellar",
                "year": 2014,
                "score_label": "8.4 TMDB",
                "source_name": "TMDB",
                "rank_order": 50,
            }
        )
        smart_db.upsert_pick(
            {
                "pick_key": "curated_dup_interstellar_2",
                "category": "general",
                "title": "interstellar",
                "year": 2014,
                "score_label": "Rank #3",
                "source_name": "Curated",
                "rank_order": 51,
            }
        )
        smart_db.upsert_article(
            {
                "article_key": "rss_general_dup_title",
                "category": "general",
                "article_type": "hot_news",
                "title": "Weekly 4K Digital, PVOD & Dolby Vision Drops",
                "summary": "Duplicate title test",
                "source_name": "Test",
            }
        )
        with mock.patch("metadata_engine.HTTP_SESSION.get", side_effect=OSError("offline")):
            gen = smart_svc.get_news_payload("general")
        interstellar_count = sum(1 for p in gen["picks"] if p["title"].strip().lower() == "interstellar")
        self.assertEqual(interstellar_count, 1)
        drops_count = sum(
            1 for a in gen["articles"] if a["title"].strip().lower() == "weekly 4k digital, pvod & dolby vision drops"
        )
        self.assertEqual(drops_count, 1)

    def test_article_content_scraper_enriches_shallow_rss_and_extracts_cover(self):
        import news_scraper_engine as scraper_eng

        article_html = (
            "<html><head>"
            "<meta property='og:image' content='https://cdn.example.com/shows-cover.jpg'/>"
            "<meta property='og:description' content='Severance and The White Lotus lead streaming charts this week.'/>"
            "</head><body><article>"
            "<p>Cookies and privacy policy notice that should be ignored by the scraper.</p>"
            "<p>Severance Season 2 and The White Lotus Season 3 dominate streaming viewership across major platforms this week.</p>"
            "<p>Critics also highlight Adolescence and Daredevil: Born Again as top breakout performers.</p>"
            "<h2>1. Severance</h2><h2>2. The White Lotus</h2>"
            "</article></body></html>"
        )
        extracted = scraper_eng.extract_article_content_from_html(
            article_html,
            source_url="https://editorial.rottentomatoes.com/article/25-popular-tv",
            source_name="Rotten Tomatoes",
        )
        self.assertTrue(extracted["ok"])
        self.assertEqual(extracted["cover_url"], "https://cdn.example.com/shows-cover.jpg")
        self.assertEqual(len(extracted["paragraphs"]), 2)
        self.assertIn("1. Severance", extracted["list_items"])
        self.assertIn("Featured in this guide:", extracted["body_text"])

        rss_xml = (
            "<?xml version='1.0' encoding='UTF-8'?>"
            "<rss version='2.0'><channel><title>RT</title>"
            "<item><title>25 Most Popular TV Shows Right Now</title>"
            "<link>https://editorial.rottentomatoes.com/article/25-popular-tv</link>"
            "<description>See who tops the list this week!</description>"
            "</item></channel></rss>"
        )
        rss_resp = mock.MagicMock(status_code=200, text=rss_xml)
        with mock.patch("metadata_engine.HTTP_SESSION.get", return_value=rss_resp), \
             mock.patch("news_scraper_engine.scrape_article_content", return_value=extracted):
            with smart_db.get_connection() as conn:
                count = smart_svc._fetch_rss_articles(
                    "https://editorial.rottentomatoes.com/feed/",
                    category="general",
                    article_type="hot_news",
                    source_name="Rotten Tomatoes",
                    badge_label="Live Editorial",
                    limit=4,
                    conn=conn,
                )
                conn.commit()
        self.assertEqual(count, 1)
        with mock.patch("metadata_engine.HTTP_SESSION.get", side_effect=OSError("offline")):
            gen = smart_svc.get_news_payload("general")
        art = next(a for a in gen["articles"] if a["title"] == "25 Most Popular TV Shows Right Now")
        self.assertEqual(art["cover_url"], "https://cdn.example.com/shows-cover.jpg")
        self.assertIn("Severance", art["summary"])
        self.assertTrue(any("Severance" in pt["text"] for pt in art["brief_points"]))


if __name__ == "__main__":
    unittest.main()
