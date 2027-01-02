"""Phase 3 remediation: News async tasks, pruning, LIKE escaping, seed upgrades."""

import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta
from unittest.mock import MagicMock, patch

import app as app_module
import database_manager as db
import news_ai_agent as agent
import news_scheduler
import smart_news_db as smart_db
import smart_news_service as news_svc
import taste_profile_service as taste_svc
import taste_stopwords
from task_state import BackgroundTaskManager, CANCELLABLE_TASK_TYPES, TaskCancelled
from task_test_helpers import wait_task_result


class Phase3NewsBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        scraper = patch("news_scraper_engine.scrape_source_live", return_value={"ok": False, "status": "offline", "items": []})
        scraper.start()
        self.addCleanup(scraper.stop)
        self._old_db_dir = db.DB_DIR
        self._old_db_path = db.DB_PATH
        db.DB_DIR = os.path.join(self._tmp.name, "database")
        os.makedirs(db.DB_DIR, exist_ok=True)
        db.DB_PATH = os.path.join(db.DB_DIR, "media.db")
        db.init_db()
        smart_db.init_smart_db()
        self.client = app_module.app.test_client()

    def tearDown(self):
        db.DB_DIR = self._old_db_dir
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()


class NewsFeedReadOnlyTests(Phase3NewsBase):
    def test_feed_get_never_refreshes_and_reports_needs_refresh(self):
        with patch.object(news_svc, "refresh_news_feed", side_effect=AssertionError("GET must stay read-only")), \
             patch("metadata_engine.HTTP_SESSION.get", side_effect=AssertionError("GET must not touch network")):
            started = time.perf_counter()
            resp = self.client.get("/api/news/feed?category=general")
            elapsed_ms = (time.perf_counter() - started) * 1000
        self.assertEqual(resp.status_code, 200)
        data = resp.get_json()
        self.assertTrue(data["ok"])
        self.assertTrue(data["needs_refresh"])
        self.assertLess(elapsed_ms, 2000)

        smart_db.record_sync_run("general", "completed", note="fresh")
        with patch.object(news_svc, "refresh_news_feed", side_effect=AssertionError("GET must stay read-only")):
            resp = self.client.get("/api/news/feed?category=general")
        data = resp.get_json()
        self.assertFalse(data["needs_refresh"])
        self.assertIsNotNone(data["last_sync"])

    def test_needs_refresh_after_stale_or_failed_sync(self):
        now = datetime.now()
        old = {"status": "completed", "finished_at": (now - timedelta(hours=7)).isoformat(timespec="seconds")}
        fresh = {"status": "completed", "finished_at": (now - timedelta(hours=1)).isoformat(timespec="seconds")}
        failed = {"status": "failed", "finished_at": now.isoformat(timespec="seconds")}
        self.assertTrue(news_svc.news_needs_refresh(None))
        self.assertTrue(news_svc.news_needs_refresh(old, now=now))
        self.assertFalse(news_svc.news_needs_refresh(fresh, now=now))
        self.assertTrue(news_svc.news_needs_refresh(failed, now=now))


class NewsRefreshTaskTests(Phase3NewsBase):
    def test_concurrent_refresh_dedupes_with_409(self):
        gate = threading.Event()
        entered = threading.Event()

        def slow_refresh(category="all"):
            entered.set()
            gate.wait(5)
            return {"ok": True, "articles_upserted": 0, "picks_upserted": 0, "note": "done"}

        with patch.object(news_svc, "refresh_news_feed", side_effect=slow_refresh):
            first = self.client.post("/api/news/refresh", json={"category": "general"})
            self.assertEqual(first.status_code, 200)
            self.assertTrue(entered.wait(3), "refresh worker did not start")
            second = self.client.post("/api/news/refresh", json={"category": "general"})
            self.assertEqual(second.status_code, 409)
            body = second.get_json()
            self.assertFalse(body["ok"])
            self.assertEqual(body["active_task"]["task_type"], "news_refresh")
            gate.set()
            result = wait_task_result(self.client, first)
        self.assertTrue(result["ok"])
        self.assertEqual(result["note"], "done")

    def test_successful_manual_refresh_records_daily_category_coverage(self):
        with patch.object(news_svc, "refresh_news_feed", return_value={
            "ok": True, "status": "completed", "articles_upserted": 0, "picks_upserted": 0, "note": "done",
        }), patch.object(news_scheduler, "news_scheduler_enabled", return_value=True):
            response = self.client.post("/api/news/refresh", json={"category": "general"})
            result = wait_task_result(self.client, response)
            state = news_scheduler.daily_refresh_status()
        self.assertTrue(result["ok"])
        self.assertEqual(state["completed_categories"], ["general"])
        self.assertEqual(state["categories_due"], ["adult"])

    def test_auto_refresh_route_claims_one_all_category_task(self):
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True), \
             patch.object(news_scheduler, "_start_refresh_task", return_value="daily-task") as start, \
             patch.object(news_scheduler.TASK_MGR, "status", return_value={
                 "task_id": "daily-task", "task_type": "news_refresh", "running": True,
             }):
            first = self.client.post("/api/news/refresh", json={
                "category": "general", "automatic": True,
            })
            second = self.client.post("/api/news/refresh", json={
                "category": "adult", "automatic": True,
            })
            state = news_scheduler.daily_refresh_status()
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.get_json()["task"]["task_id"], "daily-task")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.get_json()["task"]["result"]["status"], "not_due")
        self.assertTrue(state["automatic_attempted"])
        self.assertFalse(state["due"])
        start.assert_called_once_with("all", trigger="automatic")

    def test_cancel_mid_refresh_stops_before_next_source(self):
        mgr = BackgroundTaskManager()
        state = {"cancelled": False}

        def fake_local_sync(category, conn):
            if not state["cancelled"]:
                state["cancelled"] = True
                task = mgr.active_tasks()[0]
                mgr.request_cancel(task["task_id"])
            return 0

        mgr.start("news_refresh", "Refresh")
        with patch.object(news_svc, "TASK_MGR", mgr), \
             patch.object(news_svc, "_sync_local_discovery_picks", side_effect=fake_local_sync), \
             patch.object(news_svc, "_fetch_rss_articles", side_effect=AssertionError("should stop before RSS")), \
             patch.object(news_svc, "ensure_seeded", return_value=None):
            with self.assertRaises(TaskCancelled):
                news_svc.refresh_news_feed("general")
        mgr.finish("cancelled")

    def test_daily_refresh_starts_once_and_survives_same_day_repeat(self):
        now = datetime(2027, 1, 2, 9, 30)
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True), \
             patch.object(news_scheduler, "_start_refresh_task", return_value="task-1") as start:
            first = news_scheduler.maybe_start_daily_refresh(now)
            second = news_scheduler.maybe_start_daily_refresh(now)
            state = news_scheduler.daily_refresh_status(now)
        self.assertTrue(first["started"])
        self.assertEqual(first["categories"], ["general", "adult"])
        self.assertFalse(second["started"])
        self.assertTrue(state["automatic_attempted"])
        self.assertFalse(state["due"])
        start.assert_called_once_with("all", trigger="automatic")

    def test_manual_refresh_satisfies_only_completed_category_for_today(self):
        now = datetime(2027, 1, 2, 10, 0)
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True), \
             patch.object(news_scheduler, "_start_refresh_task", return_value="task-adult") as start:
            news_scheduler.record_manual_refresh_result(
                "general", {"ok": True, "status": "completed"}, now
            )
            state = news_scheduler.daily_refresh_status(now)
            result = news_scheduler.maybe_start_daily_refresh(now)
        self.assertEqual(state["categories_due"], ["adult"])
        self.assertTrue(result["started"])
        self.assertEqual(result["categories"], ["adult"])
        start.assert_called_once_with("adult", trigger="automatic")

    def test_manual_all_refresh_satisfies_daily_need(self):
        now = datetime(2027, 1, 2, 10, 0)
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True), \
             patch.object(news_scheduler, "_start_refresh_task") as start:
            news_scheduler.record_manual_refresh_result(
                "all", {"ok": True, "status": "completed"}, now
            )
            state = news_scheduler.daily_refresh_status(now)
            result = news_scheduler.maybe_start_daily_refresh(now)
        self.assertFalse(state["due"])
        self.assertEqual(state["status"], "satisfied_by_manual")
        self.assertFalse(result["started"])
        start.assert_not_called()

    def test_cancelled_auto_attempt_is_recorded_and_not_retried_today(self):
        now = datetime(2027, 1, 2, 10, 0)
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True):
            news_scheduler._record_refresh_result(
                "all", {"ok": False, "status": "cancelled"}, "automatic", now
            )
            state = news_scheduler.daily_refresh_status(now)
        self.assertEqual(state["status"], "cancelled")
        self.assertFalse(state["due"])

    def test_failed_automatic_attempt_does_not_loop_until_next_local_day(self):
        today = datetime(2027, 1, 2, 10, 0)
        tomorrow = datetime(2027, 1, 3, 8, 0)
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True), \
             patch.object(news_scheduler, "_start_refresh_task", return_value="task-1") as start:
            news_scheduler.maybe_start_daily_refresh(today)
            news_scheduler._record_refresh_result(
                "all", {"ok": False, "status": "failed"}, "automatic", today
            )
            state_today = news_scheduler.daily_refresh_status(today)
            state_tomorrow = news_scheduler.daily_refresh_status(tomorrow)
            next_day = news_scheduler.maybe_start_daily_refresh(tomorrow)
        self.assertEqual(state_today["status"], "failed")
        self.assertFalse(state_today["due"])
        self.assertTrue(state_tomorrow["due"])
        self.assertTrue(next_day["started"])
        self.assertEqual(next_day["categories"], ["general", "adult"])
        self.assertEqual(start.call_count, 2)

    def test_daily_refresh_defers_when_a_manual_refresh_is_active(self):
        now = datetime(2027, 1, 2, 10, 0)
        conflict = {"task_id": "manual-1", "task_type": "news_refresh"}
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True), \
             patch.object(news_scheduler.TASK_MGR, "active_conflict", return_value=conflict), \
             patch.object(news_scheduler, "_start_refresh_task") as start:
            result = news_scheduler.maybe_start_daily_refresh(now)
            state = news_scheduler.daily_refresh_status(now)
        self.assertTrue(result["conflict"])
        self.assertFalse(state["automatic_attempted"])
        self.assertTrue(state["due"])
        start.assert_not_called()

    def test_daily_refresh_date_rollover_allows_one_new_attempt(self):
        today = datetime(2027, 1, 2, 23, 59)
        tomorrow = datetime(2027, 1, 3, 0, 1)
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True), \
             patch.object(news_scheduler, "_start_refresh_task", return_value="task-1") as start:
            news_scheduler.maybe_start_daily_refresh(today)
            before_rollover = news_scheduler.daily_refresh_status(today)
            after_rollover = news_scheduler.daily_refresh_status(tomorrow)
            next_day = news_scheduler.maybe_start_daily_refresh(tomorrow)
        self.assertFalse(before_rollover["due"])
        self.assertTrue(after_rollover["due"])
        self.assertTrue(next_day["started"])
        self.assertEqual(start.call_count, 2)

    def test_refresh_running_across_midnight_satisfies_new_day_without_duplicate(self):
        today = datetime(2027, 1, 2, 23, 59)
        tomorrow = datetime(2027, 1, 3, 0, 1)
        active = {"task_id": "task-1", "task_type": "news_refresh"}
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True), \
             patch.object(news_scheduler, "_start_refresh_task", return_value="task-1") as start:
            first = news_scheduler.maybe_start_daily_refresh(today)
            with patch.object(news_scheduler.TASK_MGR, "active_conflict", return_value=active):
                rollover_check = news_scheduler.maybe_start_daily_refresh(tomorrow)
            self.assertTrue(first["started"])
            self.assertTrue(rollover_check["conflict"])
            self.assertTrue(news_scheduler.daily_refresh_status(tomorrow)["due"])
            news_scheduler._record_refresh_result(
                "all", {"ok": True, "status": "completed"}, "automatic", tomorrow
            )
            finished_state = news_scheduler.daily_refresh_status(tomorrow)
            next_check = news_scheduler.maybe_start_daily_refresh(tomorrow)
        self.assertTrue(finished_state["automatic_attempted"])
        self.assertEqual(finished_state["completed_categories"], ["general", "adult"])
        self.assertFalse(next_check["started"])
        start.assert_called_once_with("all", trigger="automatic")

    def test_startup_scheduler_checks_once_without_periodic_interval(self):
        with patch.object(news_scheduler, "news_scheduler_enabled", return_value=True), \
             patch.object(news_scheduler, "maybe_start_daily_refresh", return_value={"started": False}) as check:
            self.assertTrue(news_scheduler.start_news_scheduler(interval_seconds=1))
        check.assert_called_once_with()

    def test_scheduler_env_flag_disables_daemon(self):
        with patch.dict(os.environ, {"TBH_NEWS_SCHEDULER": "0"}):
            self.assertFalse(news_scheduler.news_scheduler_enabled())


class WatchCheckTests(Phase3NewsBase):
    def _make_watch(self, label, prompt, category="general"):
        return agent.follow_topic(category, label, prompt)

    def test_ask_agent_can_skip_prompt_event(self):
        with patch.object(agent.taste_svc, "record_event") as record, \
             patch.object(agent, "_llm_plan", return_value={
                 "provider": "local_heuristic", "model": "", "fallback": True, "llm_error": "",
                 "plan": {"search_query": "q", "recommended_titles": [], "target_sources": []},
             }), \
             patch.object(agent.news_svc, "explore_topic", return_value={"picks": []}), \
             patch.object(agent.news_svc, "tmdb_lookup_title", return_value=None), \
             patch.object(agent.news_svc, "tmdb_search_person_credits", return_value=[]), \
             patch.object(agent.news_svc, "_attach_library_matches", side_effect=lambda picks: picks):
            agent.ask_news_agent("general", "quiet prompt", record_prompt_event=False)
        record.assert_not_called()

    def test_watch_check_limit_and_no_ai_prompt_events(self):
        for idx in range(3):
            self._make_watch(f"Topic {idx}", f"topic prompt {idx}")
        calls = []

        def fake_ask(category, prompt, **kwargs):
            calls.append((category, prompt, kwargs))
            return {"ok": True, "picks": [{"title": f"New {len(calls)}"}]}

        with patch.object(db, "get_settings", return_value={"news_watch_check_limit": "2"}), \
             patch.object(agent, "ask_news_agent", side_effect=fake_ask):
            result = agent.check_followed_topics("general")
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["checked"], 2)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(call[2]["record_prompt_event"] is False for call in calls))
        self.assertTrue(all(call[2]["use_playwright"] is False for call in calls))
        events = smart_db.list_behavior_events("general")
        self.assertFalse(any(e.get("event_type") == "ai_prompt" for e in events))

    def test_one_failing_watch_does_not_stop_others(self):
        self._make_watch("Broken", "broken prompt")
        self._make_watch("Working", "working prompt")
        results = iter([RuntimeError("scrape offline"), {"ok": True, "picks": [{"title": "Found"}]}])

        def fake_ask(*args, **kwargs):
            value = next(results)
            if isinstance(value, Exception):
                raise value
            return value

        with patch.object(agent, "ask_news_agent", side_effect=fake_ask):
            out = agent.check_followed_topics("general")
        self.assertEqual(out["checked"], 1)
        self.assertEqual(out["failed"], 1)
        self.assertEqual(len(out["errors"]), 1)
        self.assertEqual(len(out["watches"]), 1)
        self.assertEqual(out["total_new"], 1)
        self.assertEqual(out["outcome"], "partial")

    def test_stale_filter_precedes_limit_and_reports_deferred_watches(self):
        watches = [{"watch_key": "fresh", "category": "general", "label": "Fresh", "prompt": "fresh", "seen_titles": [], "last_checked_at": datetime.now().isoformat()},
                   *[{"watch_key": f"stale-{i}", "category": "general", "label": f"Stale {i}", "prompt": f"stale {i}", "seen_titles": [], "last_checked_at": ""} for i in range(3)]]
        with patch.object(smart_db, "list_topic_watches", return_value=watches), \
             patch.object(agent, "ask_news_agent", return_value={"ok": True, "picks": []}) as ask, \
             patch.object(smart_db, "upsert_topic_watch", side_effect=lambda key, cat, label, prompt, **kwargs: {"watch_key": key}):
            result = agent.check_followed_topics("general", limit=2, only_stale=True)
        self.assertEqual(ask.call_count, 2)
        self.assertEqual(result["checked"], 2)
        self.assertEqual(result["eligible_total"], 3)
        self.assertEqual(result["deferred"], 1)
        self.assertEqual(result["outcome"], "partial")

    def test_no_eligible_watch_is_not_reported_as_success(self):
        self._make_watch("Fresh", "fresh prompt")
        with patch.object(agent, "ask_news_agent") as ask:
            result = agent.check_followed_topics("general", only_stale=True)
        ask.assert_not_called()
        self.assertEqual(result["outcome"], "not_checked")
        self.assertEqual(result["checked"], 0)

    def test_deferred_watches_are_selected_on_subsequent_manual_check(self):
        for idx in range(3):
            self._make_watch(f"Topic {idx}", f"prompt {idx}")
        calls = []
        def fake_ask(category, prompt, **kwargs):
            calls.append(prompt)
            return {"ok": True, "picks": []}
        with patch.object(agent, "ask_news_agent", side_effect=fake_ask):
            first = agent.check_followed_topics("general", limit=2, force=True)
            second = agent.check_followed_topics("general", limit=2, force=True)
        self.assertEqual(first["deferred"], 1)
        self.assertEqual(second["deferred"], 1)
        self.assertEqual(len(set(calls)), 3)

    def test_failed_result_is_not_counted_as_success_and_keeps_existing_watch(self):
        self._make_watch("Unavailable", "unavailable prompt")
        with patch.object(agent, "ask_news_agent", return_value={"ok": False, "error": "private details"}):
            result = agent.check_followed_topics("general")
        self.assertEqual(result["outcome"], "failed")
        self.assertEqual(result["checked"], 0)
        self.assertEqual(result["failed"], 1)
        self.assertNotIn("private details", str(result))

    def test_partial_provider_result_keeps_previous_alert_and_new_picks(self):
        watch = self._make_watch("Partial", "partial prompt")
        watch = watch["watch"]
        smart_db.upsert_topic_watch(watch["watch_key"], "general", "Partial", "partial prompt", seen_titles=["previous"], new_count=1, new_titles=[{"title": "Previous"}])
        with patch.object(agent, "ask_news_agent", return_value={"ok": True, "picks": [{"title": "Found"}], "scrape_notes": ["Fixture provider: unavailable"]}):
            result = agent.check_followed_topics("general")
        self.assertEqual(result["outcome"], "partial")
        self.assertEqual(result["partial"], 1)
        self.assertEqual(result["total_new"], 1)
        saved = smart_db.list_topic_watches("general")[0]
        self.assertEqual([row["title"] for row in saved["new_titles"]], ["Previous", "Found"])
        self.assertEqual(saved["new_count"], 2)

    def test_complete_check_keeps_alerts_until_marked_seen(self):
        watch = self._make_watch("Kept", "kept prompt")["watch"]
        smart_db.upsert_topic_watch(watch["watch_key"], "general", "Kept", "kept prompt", seen_titles=["previous"], new_count=1, new_titles=[{"title": "Previous"}])
        with patch.object(agent, "ask_news_agent", return_value={"ok": True, "picks": [{"title": "Previous"}]}):
            result = agent.check_followed_topics("general")
        self.assertEqual(result["outcome"], "completed")
        self.assertEqual(result["total_new"], 0)
        saved = smart_db.list_topic_watches("general")[0]
        self.assertEqual(saved["new_count"], 1)
        self.assertEqual(saved["new_titles"][0]["title"], "Previous")
        smart_db.ack_topic_watch(watch["watch_key"])
        self.assertEqual(smart_db.list_topic_watches("general")[0]["new_count"], 0)

    def test_rate_limited_status_marks_source_incomplete(self):
        self._make_watch("Limited", "limited prompt")
        with patch.object(agent, "ask_news_agent", return_value={"ok": True, "picks": [], "scrape_notes": ["Fixture: rate_limited"]}):
            result = agent.check_followed_topics("general")
        self.assertEqual(result["outcome"], "partial")
        self.assertEqual(result["partial_watches"][0]["label"], "Limited")

    def test_http_failure_notice_marks_source_incomplete(self):
        self._make_watch("Offline", "offline prompt")
        with patch.object(agent, "ask_news_agent", return_value={"ok": True, "picks": [], "scrape_notes": ["Fixture: HTTP 503."]}):
            result = agent.check_followed_topics("general")
        self.assertEqual(result["outcome"], "partial")

    def test_cancel_stops_before_next_watch(self):
        self._make_watch("One", "one prompt")
        self._make_watch("Two", "two prompt")
        mgr = BackgroundTaskManager()
        mgr.start("news_agent_watch_check", "Check")
        calls = []

        def fake_ask(category, prompt, **kwargs):
            calls.append(prompt)
            task = mgr.active_tasks()[0]
            mgr.request_cancel(task["task_id"])
            return {"ok": True, "picks": []}

        with patch.object(agent, "TASK_MGR", mgr), \
             patch.object(agent, "ask_news_agent", side_effect=fake_ask):
            with self.assertRaises(TaskCancelled):
                agent.check_followed_topics("general")
        self.assertEqual(len(calls), 1)
        mgr.finish("cancelled")

    def test_watch_check_route_runs_as_task(self):
        self._make_watch("Route watch", "route prompt")
        with patch.object(agent, "ask_news_agent", return_value={"ok": True, "picks": [{"title": "R"}]}):
            resp = self.client.post("/api/news/agent/watches/check", json={"category": "general"})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.get_json()["task"]["task_type"], "news_agent_watch_check")
            result = wait_task_result(self.client, resp)
        self.assertEqual(result["total_new"], 1)


class PruneAndEscapeTests(Phase3NewsBase):
    def test_like_wildcards_are_escaped(self):
        news_svc.ensure_seeded()
        feed = smart_db.get_news_feed("general", query="%")
        self.assertEqual(feed["articles"], [])
        self.assertEqual(feed["picks"], [])
        feed = smart_db.get_news_feed("general", query="_")
        self.assertEqual(feed["articles"], [])
        self.assertEqual(feed["picks"], [])
        feed = smart_db.get_news_feed("general", query="Dune")
        self.assertTrue(any(p["title"] == "Dune: Part Two" for p in feed["picks"]))

    def test_explore_topic_query_escapes_literal_wildcards(self):
        news_svc.ensure_seeded()
        smart_db.upsert_pick({
            "pick_key": "custom_percent", "category": "general", "title": "100% Real",
            "keywords": ["misc"], "genres": [], "source_name": "Test",
        })
        result = news_svc.explore_topic("general", "100%", label="Wildcard")
        titles = [p["title"] for p in result["picks"]]
        self.assertIn("100% Real", titles)
        self.assertNotIn("Dune: Part Two", titles)

    def test_prune_removes_stale_rows_and_keeps_fresh(self):
        news_svc.ensure_seeded()
        old = "2000-01-01T00:00:00"
        recent = datetime.now().isoformat(timespec="seconds")
        with smart_db.get_connection() as conn:
            conn.execute(
                "INSERT INTO user_behavior_events (category, event_type, target_key, label, metadata_json, weight, created_at) "
                "VALUES ('general', 'ai_prompt', 'old', 'old', '{}', 1.0, ?), ('general', 'ai_prompt', 'new', 'new', '{}', 1.0, ?)",
                (old, recent),
            )
            conn.execute(
                "INSERT INTO smart_scrape_cache (cache_key, category, source_name, payload_json, scraper_tier, status, expires_at, updated_at) "
                "VALUES ('old', 'general', 's', '{}', 'tier1', 'ok', ?, ?), ('new', 'general', 's2', '{}', 'tier1', 'ok', '2999-01-01T00:00:00', ?)",
                (old, old, recent),
            )
            for idx in range(55):
                conn.execute(
                    "INSERT INTO smart_sync_runs (category, status, sources_checked, articles_upserted, picks_upserted, note, started_at, finished_at) "
                    "VALUES ('general', 'completed', 1, 0, 0, ?, ?, ?)",
                    (f"run {idx}", recent, recent),
                )
            conn.execute(
                "INSERT INTO smart_curated_picks (pick_key, category, title, updated_at) VALUES ('topic_old', 'general', 'Old', ?), ('topic_new', 'general', 'New', ?)",
                (old, recent),
            )
            conn.commit()
        counts = smart_db.prune_smart_data(retention_days=180, keep_sync_runs=50, keep_topic_picks_days=14)
        self.assertEqual(counts["behavior_events"], 1)
        self.assertEqual(counts["scrape_cache"], 1)
        self.assertEqual(counts["topic_picks"], 1)
        self.assertEqual(counts["sync_runs"], 5)  # 55 inserted, newest 50 kept
        with smart_db.get_connection() as conn:
            events = [dict(r) for r in conn.execute("SELECT target_key FROM user_behavior_events").fetchall()]
            self.assertEqual(events, [{"target_key": "new"}])
            keys = [r["pick_key"] for r in conn.execute("SELECT pick_key FROM smart_curated_picks WHERE pick_key LIKE 'topic%'").fetchall()]
            self.assertEqual(keys, ["topic_new"])
            remaining_runs = conn.execute("SELECT COUNT(*) FROM smart_sync_runs").fetchone()[0]
            self.assertEqual(remaining_runs, 50)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM smart_curated_picks WHERE pick_key = 'gen_dune_part_two'").fetchone()[0],
                1,
            )

    def test_migrations_and_indexes_are_idempotent(self):
        smart_db.init_smart_db()
        smart_db.init_smart_db()
        with smart_db.get_connection() as conn:
            versions = [r[0] for r in conn.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall()]
            self.assertEqual(versions, [1, 2, 3, 4, 5, 6])
            indexes = {r["name"] for r in conn.execute("PRAGMA index_list('smart_curated_picks')").fetchall()}
            self.assertIn("idx_smart_picks_cat_updated", indexes)
            indexes = {r["name"] for r in conn.execute("PRAGMA index_list('smart_scrape_cache')").fetchall()}
            self.assertIn("idx_smart_scrape_cache_expires", indexes)
            indexes = {r["name"] for r in conn.execute("PRAGMA index_list('smart_sync_runs')").fetchall()}
            self.assertIn("idx_smart_sync_runs_cat_finished", indexes)
            indexes = {r["name"] for r in conn.execute("PRAGMA index_list('download_sources')").fetchall()}
            self.assertIn("idx_download_sources_cat_observed", indexes)
            self.assertIn("idx_download_sources_identity", indexes)
            indexes = {r["name"] for r in conn.execute("PRAGMA index_list('download_source_links')").fetchall()}
            self.assertIn("idx_download_source_links_lookup", indexes)
            self.assertGreaterEqual(int(conn.execute("PRAGMA user_version").fetchone()[0]), 6)


class SeedAndCleanupTests(Phase3NewsBase):
    def test_versioned_seed_file_upgrades_without_touching_user_data(self):
        seed = news_svc.load_seed_data()
        self.assertGreaterEqual(seed["seed_version"], 2)
        smart_db.init_smart_db()
        with smart_db.get_connection() as conn:
            smart_db.upsert_article({
                "article_key": "gen_popular_30_rt",
                "category": "general",
                "article_type": "hot_news",
                "title": "Stale Title",
                "summary": "old",
                "body_text": "old",
                "source_name": "Old",
                "source_url": "",
                "badge_label": "Old",
                "published_at": "2020-01-01",
                "featured": 1,
                "tags": [],
            }, conn=conn)
            smart_db._meta_set(conn, "seed_version", "1")
            conn.commit()
        smart_db.record_behavior_event("general", "ai_prompt", "mine", label="mine")
        news_svc.ensure_seeded()
        with smart_db.get_connection() as conn:
            row = conn.execute(
                "SELECT title FROM smart_news_articles WHERE article_key = 'gen_popular_30_rt'"
            ).fetchone()
        self.assertNotEqual(row["title"], "Stale Title")
        self.assertEqual(smart_db.get_meta("seed_version"), str(seed["seed_version"]))
        events = smart_db.list_behavior_events("general")
        self.assertTrue(any(e["target_key"] == "mine" for e in events))

    def test_tmdb_trending_cleanup_drops_picks_missing_from_latest_fetch(self):
        news_svc.ensure_seeded()
        smart_db.upsert_pick({"pick_key": "tmdb_trend_999", "category": "general", "title": "Stale Trend"})
        smart_db.upsert_pick({"pick_key": "tmdb_trend_1", "category": "general", "title": "Kept Trend"})
        smart_db.upsert_pick({"pick_key": "tmdb_trend_2", "category": "general", "title": "Fresh Trend"})
        self.assertEqual(smart_db.delete_trending_picks_except(["tmdb_trend_1", "tmdb_trend_2"]), 1)
        with smart_db.get_connection() as conn:
            keys = {r["pick_key"] for r in conn.execute(
                "SELECT pick_key FROM smart_curated_picks WHERE pick_key LIKE 'tmdb\\_trend\\_%' ESCAPE '\\'"
            ).fetchall()}
        self.assertIn("tmdb_trend_1", keys)
        self.assertIn("tmdb_trend_2", keys)
        self.assertNotIn("tmdb_trend_999", keys)

    def test_stopwords_module_is_plaintext_frozenset(self):
        self.assertIsInstance(taste_stopwords.ID_STOPWORDS, frozenset)
        self.assertIn("yang", taste_stopwords.ID_STOPWORDS)
        self.assertIn("temukan", taste_stopwords.ID_STOPWORDS)
        self.assertIn("yang", taste_svc._STOPWORDS)
        import inspect

        source = inspect.getsource(taste_svc)
        self.assertNotIn("_ID_STOPWORDS_B64", source)
        self.assertNotIn("base64", source)

    def test_chat_task_is_cancellable_after_llm_call(self):
        self.assertIn("news_agent_chat", CANCELLABLE_TASK_TYPES)
        mgr = BackgroundTaskManager()
        mgr.start("news_agent_chat", "Chat")

        def fake_generate(*args, **kwargs):
            task = mgr.active_tasks()[0]
            mgr.request_cancel(task["task_id"])
            return {
                "data": {"assistant_reply": "ok", "proposed_plan": {"search_query": "dune"}},
                "provider": "local_heuristic",
                "fallback": True,
            }

        with patch.object(agent, "TASK_MGR", mgr), \
             patch.object(agent.llm_client, "generate_json", side_effect=fake_generate):
            with self.assertRaises(TaskCancelled):
                agent.chat_narrow_down("general", "dune")
        mgr.finish("cancelled")

    def test_agent_route_returns_task_and_result(self):
        with patch.object(agent, "ask_news_agent", return_value={"ok": True, "picks": []}) as ask:
            resp = self.client.post("/api/news/agent/ask", json={"category": "general", "prompt": "dune"})
            self.assertEqual(resp.status_code, 200)
            body = resp.get_json()
            self.assertTrue(body["ok"])
            self.assertEqual(body["task"]["task_type"], "news_agent_ask")
            result = wait_task_result(self.client, resp)
        self.assertTrue(result["ok"])
        ask.assert_called_once()


if __name__ == "__main__":
    unittest.main()
