"""Input validation and link sanitisation for the News API."""

import os
import tempfile
import unittest
from unittest.mock import patch

import app as app_module
import database_manager as db
import routes_news
import smart_news_db as smart_db
import smart_news_service
from task_test_helpers import wait_task_result


class NewsInputValidationTests(unittest.TestCase):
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

    def test_for_you_limit_is_validated_and_clamped(self):
        resp = self.client.get("/api/news/agent/for-you?category=general&limit=abc")
        self.assertEqual(resp.status_code, 400)

        with patch("news_ai_agent.get_personalized_picks", return_value={"ok": True, "picks": []}) as picks:
            resp = self.client.get("/api/news/agent/for-you?category=general&limit=999")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(picks.call_args.kwargs["limit"], 50)
            self.assertEqual(picks.call_args.args[0], "general")

            resp = self.client.get("/api/news/agent/for-you?category=bogus&limit=-3")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(picks.call_args.kwargs["limit"], 1)
            self.assertEqual(picks.call_args.args[0], "general")

    def test_signal_event_type_uses_allowlist(self):
        resp = self.client.post(
            "/api/news/agent/signal",
            json={"category": "general", "event_type": "evil_event", "target_key": "x"},
        )
        self.assertEqual(resp.status_code, 400)

        with patch("taste_profile_service.record_event") as record:
            resp = self.client.post(
                "/api/news/agent/signal",
                json={"category": "general", "event_type": "send_to_finder", "target_key": "Dune"},
            )
        self.assertEqual(resp.status_code, 200)
        record.assert_called_once()

    def test_pick_feedback_validates_and_replaces_category_scoped_choice(self):
        missing_title = self.client.post("/api/news/agent/feedback", json={"feedback": "like"})
        self.assertEqual(missing_title.status_code, 400)
        bad_feedback = self.client.post(
            "/api/news/agent/feedback", json={"title": "Fixture", "feedback": "boost"}
        )
        self.assertEqual(bad_feedback.status_code, 400)
        bad_year = self.client.post(
            "/api/news/agent/feedback", json={"title": "Fixture", "year": True, "feedback": "like"}
        )
        self.assertEqual(bad_year.status_code, 400)

        for feedback in ("like", "dislike", "clear"):
            response = self.client.post(
                "/api/news/agent/feedback",
                json={"category": "adult", "title": "Fixture", "year": 2024,
                      "genres": ["Drama", "DRAMA", "x" * 90], "feedback": feedback},
            )
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.get_json()["feedback"], None if feedback == "clear" else feedback)

    def test_approved_plan_is_filtered_to_known_bounded_fields(self):
        raw_plan = {
            "content_hint": "jav",
            "person_name": "Actor",
            "search_query": "query",
            "agent_note": "note",
            "target_sources": ["https://evil.example", "imdb_curated", "rotten_tomatoes", "taste_io"],
            "year_min": 1700,
            "year_max": 2024,
            "recommended_titles": [
                {"title": f"Title {i}", "year": 2020, "media_type": "movie", "reason": "r", "extra": "x"}
                for i in range(220)
            ] + [{"title": "", "year": 2020}],
            "adult_search_queries": ["cheating wife"] * 25,
            "unknown_field": "should be dropped",
        }
        with patch("news_ai_agent.ask_news_agent", return_value={"ok": True, "picks": []}) as ask:
            resp = self.client.post(
                "/api/news/agent/ask",
                json={"category": "general", "prompt": "x" * 3000, "approved_plan": raw_plan},
            )
            self.assertEqual(resp.status_code, 200)
            wait_task_result(self.client, resp)
        passed_prompt = ask.call_args.args[1]
        self.assertEqual(len(passed_prompt), 2000)
        plan = ask.call_args.kwargs["approved_plan"]
        self.assertEqual(plan["target_sources"], ["imdb_curated", "rotten_tomatoes"])
        self.assertNotIn("year_min", plan)
        self.assertEqual(plan["year_max"], 2024)
        self.assertEqual(len(plan["recommended_titles"]), 200)
        self.assertNotIn("extra", plan["recommended_titles"][0])
        self.assertEqual(len(plan["adult_search_queries"]), 20)
        self.assertNotIn("unknown_field", plan)

    def test_empty_or_malformed_approved_plan_is_rejected(self):
        resp = self.client.post(
            "/api/news/agent/ask",
            json={"category": "general", "prompt": "x", "approved_plan": {}},
        )
        self.assertEqual(resp.status_code, 400)
        with patch("news_ai_agent.ask_news_agent", return_value={"ok": True, "picks": []}) as ask:
            resp = self.client.post(
                "/api/news/agent/ask",
                json={"category": "general", "prompt": "x", "approved_plan": "not-an-object"},
            )
            self.assertEqual(resp.status_code, 200)
            result = wait_task_result(self.client, resp)
        self.assertTrue(result["ok"])
        self.assertIsNone(ask.call_args.kwargs["approved_plan"])

    def test_chat_prompt_and_messages_are_bounded(self):
        messages = [{"role": "user", "content": "m" * 3000} for _ in range(30)]
        with patch("news_ai_agent.chat_narrow_down", return_value={"ok": True}) as chat:
            resp = self.client.post(
                "/api/news/agent/chat",
                json={"category": "adult", "prompt": "p" * 3000, "messages": messages},
            )
            self.assertEqual(resp.status_code, 200)
            wait_task_result(self.client, resp)
        self.assertEqual(len(chat.call_args.args[1]), 2000)
        passed_messages = chat.call_args.kwargs["messages"]
        self.assertEqual(len(passed_messages), 20)
        self.assertTrue(all(len(m["content"]) == 2000 for m in passed_messages))

    def test_source_url_helper_allows_only_plain_http_links(self):
        self.assertEqual(
            smart_news_service._safe_source_url("https://www.example.test/a?b=1"),
            "https://www.example.test/a?b=1",
        )
        for value in (
            "",
            "javascript:alert(1)",
            "data:text/html,hi",
            "file:///etc/passwd",
            "https://user:pass@example.test/",
            "https://example.test/\n",
        ):
            with self.subTest(value=value):
                self.assertEqual(smart_news_service._safe_source_url(value), "")


if __name__ == "__main__":
    unittest.main()
