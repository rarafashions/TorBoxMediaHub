import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import database_manager as db
import news_ai_agent as agent
import smart_news_db as smart_db
from task_test_helpers import wait_task_result


class NewsAiAgentTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_dir = db.DB_DIR
        self._old_db_path = db.DB_PATH
        db.DB_DIR = self._tmp.name
        db.DB_PATH = os.path.join(self._tmp.name, "media.db")
        db.init_db()
        smart_db.init_smart_db()
        self.client = app_module.app.test_client()

    def tearDown(self):
        db.DB_DIR = self._old_db_dir
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    def test_agent_ask_and_for_you_routes(self):
        with patch("smart_news_service._tmdb_discover_for_topic", return_value=[]), \
             patch(
                 "news_scraper_engine.scrape_source_live",
                 return_value={
                     "ok": True,
                     "status": "ok",
                     "tier": "tier1_http",
                     "items": [{"title": "Dark City", "year": 1998, "poster_url": "", "score_label": "IMDb"}],
                     "note": "Scraped 1 item",
                 },
             ):
            resp = self.client.post(
                "/api/news/agent/ask",
                json={"category": "general", "prompt": "mind-bending sci-fi 1990s on imdb", "use_playwright": True},
            )
            self.assertEqual(resp.status_code, 200)
            data = wait_task_result(self.client, resp)
            self.assertTrue(data["ok"])
            self.assertEqual(data["provider"], "local_heuristic")
            titles = [p["title"] for p in data["picks"]]
            self.assertIn("Dark City", titles)

            fy = self.client.get("/api/news/agent/for-you?category=general")
            self.assertEqual(fy.status_code, 200)
            fy_data = fy.get_json()
            self.assertTrue(fy_data["ok"])
            self.assertIn("scraper_capabilities", fy_data)

    def test_llm_recommended_titles_and_person_credits_enriched(self):
        with patch.object(db, "get_settings", return_value={"tmdb_api_key": "fake-tmdb"}), \
             patch.object(
                 agent,
                 "_llm_plan",
                 return_value={
                     "provider": "gemini",
                     "model": "gemini-3.5-flash-lite",
                     "fallback": False,
                     "llm_error": "",
                     "plan": {
                         "recommended_titles": [
                             {"title": "Children of Men", "year": 2006, "media_type": "movie", "reason": "Post-apocalyptic drama"}
                         ],
                         "person_name": "Agnez Mo",
                         "search_query": "Agnez Mo",
                         "target_sources": [],
                         "agent_note": "Curated via Gemini + TMDB.",
                     },
                 },
             ), \
             patch(
                 "smart_news_service.tmdb_lookup_title",
                 return_value={
                     "title": "Children of Men",
                     "year": 2006,
                     "poster_url": "https://image.tmdb.org/t/p/w342/com.jpg",
                     "score_label": "TMDB 7.6",
                     "media_type": "movie",
                 },
             ), \
             patch(
                 "smart_news_service.tmdb_search_person_credits",
                 return_value=[
                     {
                         "title": "Pernikahan Dini",
                         "year": 2001,
                         "poster_url": "https://image.tmdb.org/t/p/w342/pd.jpg",
                         "score_label": "TMDB 8.0",
                         "media_type": "tv",
                         "source_name": "TMDB · Agnez Mo",
                     }
                 ],
             ), \
             patch("smart_news_service._tmdb_discover_for_topic", return_value=[]):
            res = agent.ask_news_agent("general", "post apocalyptic or Agnez Mo")
            titles = [p["title"] for p in res["picks"]]
            self.assertIn("Children of Men", titles)
            self.assertIn("Pernikahan Dini", titles)
            self.assertEqual(res["scrape_notes"], [])

    def test_adult_agent_rejects_unverified_llm_titles_and_uses_tpdb_jav(self):
        with patch.object(
            agent,
            "_llm_plan",
            return_value={
                "provider": "gemini",
                "model": "gemini-3.5-flash-lite",
                "fallback": False,
                "llm_error": "",
                "plan": {
                    "content_hint": "jav",
                    "adult_search_queries": ["Magic Mirror"],
                    "recommended_titles": [
                        {"title": "Street Scouting Survival", "year": 2022, "reason": "Made up concept"},
                    ],
                    "search_query": "JAV reality show",
                    "target_sources": [],
                    "agent_note": "Searching JAV reality releases.",
                },
            },
        ), patch("adult_catalog.configured", return_value=True), \
             patch(
                 "adult_catalog.search",
                 return_value={
                     "items": [
                         {
                             "id": "tpdb-1",
                             "code_id": "SDMM-123",
                             "title": "Magic Mirror Reality Special",
                             "year": 2024,
                             "site": "SOD",
                             "poster_url": "https://img.example.com/sdmm123.jpg",
                         }
                     ]
                 },
             ), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}):
            res = agent.ask_news_agent("adult", "temukan judul JAV dengan tema reality show")
            titles = [p["title"] for p in res["picks"]]
            self.assertNotIn("Street Scouting Survival", titles)
            self.assertIn("SDMM-123 Magic Mirror Reality Special", titles)

    def test_chat_narrow_down_and_approved_plan_execution(self):
        chat_resp = self.client.post(
            "/api/news/agent/chat",
            json={"category": "adult", "prompt": "temukan judul JAV dengan tema jebakan suami istri"},
        )
        self.assertEqual(chat_resp.status_code, 200)
        chat_data = wait_task_result(self.client, chat_resp)
        self.assertTrue(chat_data["ok"])
        self.assertTrue(chat_data["ready_to_execute"])
        plan = chat_data["proposed_plan"]
        self.assertIn("cheating wife", plan.get("adult_search_queries") or [])

        with patch("adult_catalog.configured", return_value=True), \
             patch(
                 "adult_catalog.search",
                 return_value={
                     "items": [
                         {
                             "id": "tpdb-2",
                             "code_id": "JUL-555",
                             "title": "Cheating Wife Blackmail Trap",
                             "year": 2024,
                             "site": "Madonna",
                             "poster_url": "https://img.example.com/jul555.jpg",
                         }
                     ]
                 },
             ), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}):
            ask_resp = self.client.post(
                "/api/news/agent/ask",
                json={"category": "adult", "prompt": "temukan judul JAV dengan tema jebakan suami istri", "approved_plan": plan},
            )
            self.assertEqual(ask_resp.status_code, 200)
            ask_data = wait_task_result(self.client, ask_resp)
            titles = [p["title"] for p in ask_data["picks"]]
            self.assertIn("JUL-555 Cheating Wife Blackmail Trap", titles)

    def test_topic_watches_and_availability_precheck(self):
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO media_items (unique_key, file_name, title, has_subtitle, created_at, updated_at) "
                "VALUES ('lib1', 'Dune.mkv', 'Dune', 1, datetime('now'), datetime('now'))"
            )
            conn.commit()

        follow = self.client.post(
            "/api/news/agent/watches",
            json={
                "category": "general",
                "label": "Post-apocalyptic drama",
                "prompt": "post apocalyptic drama",
                "seen_titles": ["Dune"],
            },
        )
        self.assertEqual(follow.status_code, 200)
        watch = follow.get_json()["watch"]

        listed = self.client.get("/api/news/agent/watches?category=general").get_json()
        self.assertEqual(len(listed["watches"]), 1)

        with patch("smart_news_service.explore_topic", return_value={"picks": [{"title": "Dune"}, {"title": "The Road"}] }), \
             patch("smart_news_service._tmdb_discover_for_topic", return_value=[]):
            chk_resp = self.client.post("/api/news/agent/watches/check", json={"category": "general"})
            chk = wait_task_result(self.client, chk_resp)
            self.assertEqual(chk["total_new"], 1)
            self.assertEqual(chk["watches"][0]["new_titles"][0]["title"], "The Road")

            stale_resp = self.client.post("/api/news/agent/watches/check", json={"category": "general", "only_stale": True})
            stale_chk = wait_task_result(self.client, stale_resp)
            self.assertEqual(stale_chk["checked"], 0)

        acked = self.client.post(f"/api/news/agent/watches/{watch['watch_key']}/ack").get_json()
        self.assertTrue(acked["acked"])
        listed_after_ack = self.client.get("/api/news/agent/watches?category=general").get_json()
        self.assertEqual(listed_after_ack["watches"][0]["new_count"], 0)
        self.assertEqual(listed_after_ack["watches"][0]["new_titles"], [])

        avail = self.client.post(
            "/api/news/agent/availability",
            json={"category": "general", "titles": ["Dune", "The Road"]},
        ).get_json()
        self.assertEqual(avail["status_by_title"]["dune"]["ready_label"], "In Library + Sub")
        self.assertEqual(avail["status_by_title"]["the road"]["ready_label"], "Search Needed")

        deleted = self.client.delete(f"/api/news/agent/watches/{watch['watch_key']}").get_json()
        self.assertTrue(deleted["deleted"])


if __name__ == "__main__":
    unittest.main()
