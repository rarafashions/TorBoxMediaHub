import os
import json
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
        scraper = patch("news_scraper_engine.scrape_source_live", return_value={"ok": False, "status": "offline", "items": []})
        scraper.start()
        self.addCleanup(scraper.stop)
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

    def test_http_only_curator_propagates_scraper_mode_and_source_status(self):
        with patch("smart_news_service.explore_topic", return_value={"picks": [], "source_notices": ["Fixture feed: blocked"]}) as explore:
            result = agent.ask_news_agent("general", "world cinema gems", use_playwright=False)
        self.assertFalse(explore.call_args.kwargs["use_playwright"])
        self.assertIn("Fixture feed: blocked", result["scrape_notes"])

    def test_artist_lookup_failure_is_reported_without_breaking_search(self):
        with patch("artists_service.list_artists", side_effect=RuntimeError("private details")), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}):
            result = agent.ask_news_agent("general", "Fixture Artist", approved_plan={"person_name": "Fixture Artist", "search_query": "Fixture Artist", "target_sources": []}, use_playwright=False)
        self.assertTrue(result["ok"])
        self.assertIn("Artist catalog unavailable.", result["scrape_notes"])
        self.assertNotIn("private details", str(result["scrape_notes"]))

    def test_artist_lookup_cancellation_is_not_hidden(self):
        from task_state import TaskCancelled
        with patch("artists_service.list_artists", side_effect=TaskCancelled()), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             self.assertRaises(TaskCancelled):
            agent.ask_news_agent("general", "Fixture Artist", approved_plan={"person_name": "Fixture Artist", "search_query": "Fixture Artist", "target_sources": []}, use_playwright=False)

    def test_unverified_suggestion_does_not_gain_conflicting_year_or_cover(self):
        plan = {"search_query": "Fixture film", "target_sources": ["imdb_curated"],
                "recommended_titles": [{"title": "Fixture Film", "year": 2024}]}
        scraped = {"ok": True, "items": [{"title": "Fixture Film", "year": 2020,
                   "poster_url": "https://images.example.invalid/wrong-year.jpg",
                   "source_url": "https://www.imdb.com/title/tt0000001/"}]}
        with patch("news_scraper_engine.scrape_source_live", return_value=scraped), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch.object(agent, "_reference_title_match", return_value=None), \
             patch("smart_news_service.tmdb_lookup_title", side_effect=AssertionError("TMDb called")) as tmdb:
            result = agent.ask_news_agent("general", "Fixture film", approved_plan=plan)
        tmdb.assert_not_called()
        pick = next(p for p in result["picks"] if p["title"] == "Fixture Film")
        self.assertIsNone(pick["year"])
        self.assertFalse(pick.get("poster_url"))
        self.assertIn("unverified", pick["source_name"].lower())
        self.assertIn("unverified", pick["score_label"].lower())

    def test_adult_archive_and_untrusted_target_do_not_call_tmdb(self):
        plan = {"content_hint": "cinema_archive", "search_query": "fixture archive",
                "target_sources": ["rotten_tomatoes"],
                "recommended_titles": [{"title": "Fixture Archive", "year": 1995}]}
        with patch.object(db, "get_settings", return_value={"tmdb_api_key": "fixture"}), \
             patch.object(agent, "_reference_title_match", return_value=None), \
             patch("news_scraper_engine.scrape_source_live") as scrape, \
             patch("smart_news_service.tmdb_lookup_title", side_effect=AssertionError("TMDb called")) as tmdb:
            result = agent.ask_news_agent("adult", "fixture archive", approved_plan=plan)
        tmdb.assert_not_called()
        scrape.assert_not_called()
        pick = next(p for p in result["picks"] if p["title"] == "Fixture Archive")
        self.assertIn("unverified", pick["source_name"].lower())
        self.assertIsNone(pick["year"])

    def test_failed_scraper_cannot_verify_recommendation(self):
        plan = {"search_query": "fixture", "target_sources": ["imdb_curated"],
                "recommended_titles": [{"title": "Fixture Claim", "year": 2024}]}
        scraped = {"ok": False, "status": "blocked", "items": [{"title": "Fixture Claim", "year": 2024,
                   "source_url": "https://www.imdb.com/title/tt0000001/"}]}
        with patch("news_scraper_engine.scrape_source_live", return_value=scraped), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch.object(agent, "_reference_title_match", return_value=None):
            result = agent.ask_news_agent("general", "fixture", approved_plan=plan)
        pick = next(p for p in result["picks"] if p["title"] == "Fixture Claim")
        self.assertIn("unverified", pick["source_name"].lower())
        self.assertTrue(any("blocked" in n for n in result["scrape_notes"]))

    def test_unrelated_source_link_cannot_verify_or_supply_cover(self):
        plan = {"search_query": "fixture", "target_sources": ["imdb_curated"],
                "recommended_titles": [{"title": "Fixture Claim", "year": 2024}]}
        scraped = {"ok": True, "items": [{"title": "Fixture Claim", "year": 2024,
                   "poster_url": "https://images.example.invalid/cover.jpg",
                   "source_url": "https://unrelated.example.invalid/film"}]}
        with patch("news_scraper_engine.scrape_source_live", return_value=scraped), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch.object(agent, "_reference_title_match", return_value=None):
            result = agent.ask_news_agent("general", "fixture", approved_plan=plan)
        pick = next(p for p in result["picks"] if p["title"] == "Fixture Claim")
        self.assertIn("unverified", pick["source_name"].lower())
        self.assertFalse(pick.get("poster_url"))

    def test_exact_reference_match_checks_year_and_category(self):
        rows = [{"title": "Example Film", "search_query": "Example Film", "year": 2021,
                 "source_url": "https://example.invalid/film"}]
        with patch.object(agent.ref_cat, "curated_feed_picks", return_value=rows) as catalog:
            found = agent._reference_title_match("general", "example film", 2021)
            self.assertEqual(found["year"], 2021)
            self.assertIsNone(agent._reference_title_match("general", "example film", 2022))
        self.assertTrue(all(call.args[0] == "general" for call in catalog.call_args_list))

    def test_stale_tmdb_plan_note_is_replaced(self):
        plan = {"search_query": "fixture", "agent_note": "Searching TMDB for titles"}
        with patch("smart_news_service.explore_topic", return_value={"picks": []}):
            result = agent.ask_news_agent("general", "fixture", approved_plan=plan)
        self.assertNotIn("tmdb", result["agent_note"].lower())

    def test_chat_plan_does_not_claim_tmdb(self):
        response = {"data": {"assistant_reply": "Searching TMDB", "ready_to_execute": True,
                              "proposed_plan": {"search_query": "fixture", "agent_note": "TMDb lookup"}},
                    "provider": "fixture", "fallback": False}
        with patch.object(agent.llm_client, "generate_json", return_value=response):
            result = agent.chat_narrow_down("general", "fixture")
        self.assertNotIn("tmdb", result["assistant_reply"].lower())
        self.assertNotIn("tmdb", result["proposed_plan"]["agent_note"].lower())

    def test_agent_ask_and_for_you_routes(self):
        with patch("smart_news_service._tmdb_discover_for_topic", return_value=[]), \
             patch(
                 "news_scraper_engine.scrape_source_live",
                 return_value={
                     "ok": True,
                     "status": "ok",
                     "tier": "tier1_http",
                     "items": [{"title": "Dark City", "year": 1998, "poster_url": "", "score_label": "IMDb",
                                "source_url": "https://www.imdb.com/title/tt0000001/"}],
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

    def test_llm_titles_use_scraped_sources_and_local_person_credits(self):
        plan = {"recommended_titles": [{"title": "Children of Men", "year": 2006, "reason": "Drama"}],
                "person_name": "Agnez Mo", "search_query": "Agnez Mo", "target_sources": ["imdb_curated"],
                "agent_note": "Curated via Gemini + TMDB."}
        scraped = {"ok": True, "items": [{"title": "Children of Men", "year": 2006,
                   "poster_url": "https://images.example.invalid/cover.jpg",
                   "source_url": "https://www.imdb.com/title/tt0000001/"}]}
        artist = {"artist": {"name": "Agnez Mo"}, "works": [{"work_key": "w1", "title": "Pernikahan Dini",
                  "year": 2001, "source_name": "local", "source_url": "https://example.invalid/credits"}]}
        with patch.object(db, "get_settings", return_value={"tmdb_api_key": "fake-tmdb"}), \
             patch.object(agent, "_llm_plan", return_value={"provider": "gemini", "model": "fixture", "fallback": False, "llm_error": "", "plan": plan}), \
             patch("news_scraper_engine.scrape_source_live", return_value=scraped) as scrape, \
             patch("artists_service.list_artists", return_value={"artists": [{"id": 1}]}), \
             patch("artists_service.get_artist_detail", return_value=artist), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch("metadata_engine.HTTP_SESSION.get", side_effect=AssertionError("unexpected HTTP")) as http, \
             patch("smart_news_service.tmdb_lookup_title", side_effect=AssertionError("TMDb called")) as title_api, \
             patch("smart_news_service.tmdb_search_person_credits", side_effect=AssertionError("TMDb called")) as person_api:
            res = agent.ask_news_agent("general", "post apocalyptic or Agnez Mo")
        title_api.assert_not_called()
        person_api.assert_not_called()
        self.assertFalse(any("api.themoviedb.org" in str(call.args[0]).lower() for call in http.call_args_list if call.args))
        scrape.assert_called_once()
        picks = {p["title"]: p for p in res["picks"]}
        self.assertEqual(picks["Children of Men"]["source_name"], "Imdb Curated")
        self.assertEqual(picks["Children of Men"]["year"], 2006)
        self.assertEqual(picks["Pernikahan Dini"]["source_name"], "Artists DB")
        self.assertNotIn("tmdb", res["agent_note"].lower())
        self.assertTrue(any("Person credits" in n for n in res["scrape_notes"]))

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

    def test_watch_new_title_preserves_release_code_for_source_search(self):
        follow = self.client.post("/api/news/agent/watches", json={
            "category": "adult", "label": "Fixture watch", "prompt": "fixture", "seen_titles": [],
        })
        self.assertEqual(follow.status_code, 200)
        picks = [{"title": "TEST-123 Fixture release", "release_code": "TEST-123", "year": 2024,
                  "association_scope": "ai_curator_pick", "association_key": "fixture_pick",
                  "source_ids": ["ds_fixture"], "search_category": "jav"}]
        with patch.object(agent, "ask_news_agent", return_value={"ok": True, "picks": picks}):
            response = self.client.post("/api/news/agent/watches/check", json={"category": "adult"})
            result = wait_task_result(self.client, response)
        self.assertEqual(result["watches"][0]["new_titles"][0]["code"], "TEST-123")
        saved = self.client.get("/api/news/agent/watches?category=adult").get_json()
        self.assertEqual(saved["watches"][0]["new_titles"][0]["code"], "TEST-123")
        entry = saved["watches"][0]["new_titles"][0]
        self.assertEqual((entry["association_scope"], entry["association_key"]), ("ai_curator_pick", "fixture_pick"))
        self.assertEqual(entry["source_ids"], ["ds_fixture"])
        self.assertEqual(entry["search_category"], "jav")

    def test_watched_artist_uses_local_adult_filmography_and_preserves_metadata(self):
        import artists_service as artists
        artists.ensure_artists_schema()
        with db.get_connection() as conn:
            aid = artists._upsert_artist(conn, name="Fixture Artist", category="adult", alt_names=["Fixture Alias"])
            other = artists._upsert_artist(conn, name="Fixture Artist", category="general")
            conn.execute("INSERT INTO media_items (unique_key, file_name, title, created_at, updated_at) VALUES ('radar-fixture', 'film.mkv', 'In Library', datetime('now'), datetime('now'))")
            media_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
            artists._upsert_work(conn, aid, title="Fixture Release", release_code="TEST-123", year=2024, poster_url="https://example.invalid/cover.jpg", source_name="javword", media_id=media_id)
            artists._upsert_work(conn, other, title="Wrong Category", source_name="library")
            conn.commit()
        smart_db.upsert_topic_watch("artist-watch", "adult", "Artist", "fixture artist", plan={"person_name": "Fixture Alias"}, seen_titles=[])
        with patch.object(agent, "ask_news_agent", return_value={"picks": []}), \
             patch.object(artists, "scrape_javword_actor_detail", side_effect=AssertionError("unexpected network")):
            result = agent.check_followed_topics(category="adult")
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["total_new"], 1)
        row = result["watches"][0]["new_titles"][0]
        self.assertEqual(row["title"], "TEST-123 Fixture Release")
        self.assertEqual(row["code"], "TEST-123")
        self.assertEqual(row["source"], "javword")
        self.assertEqual(row["cover_url"], "https://example.invalid/cover.jpg")
        self.assertTrue(row["in_library"])

    def test_watched_artist_ignores_ambiguous_or_partial_matches(self):
        import artists_service as artists
        smart_db.upsert_topic_watch("artist-watch", "adult", "Artist", "fixture", plan={"person_name": "Fixture Alias"}, seen_titles=[])
        for candidates in (
            [],
            [{"id": 1, "category": "adult", "name": "One", "alt_names": ["Fixture Alias"]}, {"id": 2, "category": "adult", "name": "Two", "alt_names": ["Fixture Alias"]}],
            [{"id": 3, "category": "adult", "name": "Fixture Alias Other", "alt_names": []}],
            [{"id": 4, "category": "general", "name": "Fixture Alias", "alt_names": []}],
        ):
            with self.subTest(candidates=candidates), patch.object(agent, "ask_news_agent", return_value={"picks": [{"title": "Existing Pick"}]}), \
                 patch.object(artists, "list_artists", return_value={"ok": True, "total": len(candidates), "artists": candidates}), \
                 patch.object(artists, "get_artist_detail") as detail:
                result = agent.check_followed_topics(category="adult")
            detail.assert_not_called()
            self.assertEqual(result["checked"], 1)
            self.assertEqual(result["watches"][0]["last_count"], 1)

        with patch.object(agent, "ask_news_agent", return_value={"picks": []}), \
             patch.object(artists, "list_artists", return_value={"ok": True, "total": 201, "artists": [{"id": 5, "category": "adult", "name": "Fixture Alias"}]}), \
             patch.object(artists, "get_artist_detail") as detail:
            agent.check_followed_topics(category="adult")
        detail.assert_not_called()

    def test_watched_artist_deduplicates_release_code_and_survives_detail_failure(self):
        import artists_service as artists
        smart_db.upsert_topic_watch("artist-watch", "adult", "Artist", "fixture", plan={"person_name": "Fixture Artist"}, seen_titles=[])
        candidates = {"ok": True, "total": 1, "artists": [{"id": 7, "category": "adult", "name": "Fixture Artist", "alt_names": []}]}
        detail = {"ok": True, "works": [{"release_code": "TEST-123", "title": "Fixture Release"}, {"release_code": "TEST-456", "title": "Another Release", "source_name": "javword"}]}
        picks = [{"title": "TEST-123 Existing Name", "release_code": "TEST-123"}]
        with patch.object(agent, "ask_news_agent", return_value={"picks": picks}), \
             patch.object(artists, "list_artists", return_value=candidates), patch.object(artists, "get_artist_detail", return_value=detail) as lookup:
            result = agent.check_followed_topics(category="adult")
        lookup.assert_called_once_with(7, fetch_if_empty=False)
        self.assertEqual(result["watches"][0]["last_count"], 2)
        with patch.object(agent, "ask_news_agent", return_value={"picks": picks}), \
             patch.object(artists, "list_artists", return_value=candidates), patch.object(artists, "get_artist_detail", side_effect=RuntimeError("offline")):
            result = agent.check_followed_topics(category="adult")
        self.assertEqual(result["checked"], 1)
        self.assertEqual(result["watches"][0]["last_count"], 1)

    def test_general_person_watch_does_not_read_adult_artists(self):
        import artists_service as artists
        smart_db.upsert_topic_watch("general-watch", "general", "Artist", "fixture", plan={"person_name": "Fixture Artist"}, seen_titles=[])
        with patch.object(agent, "ask_news_agent", return_value={"picks": [{"title": "General Film"}]}), \
             patch.object(artists, "list_artists") as search:
            result = agent.check_followed_topics(category="general")
        search.assert_not_called()
        self.assertEqual(result["watches"][0]["new_titles"][0]["title"], "General Film")

    def test_jav_direct_source_persists_under_pick_association(self):
        import download_sources_service as sources
        with db.get_connection() as conn:
            conn.execute("INSERT INTO ds_catalog_items (site_id, guid, title, created_at, updated_at) VALUES (?, ?, ?, datetime('now'), datetime('now'))",
                         ("fixture", "fixture-jav-guid", "TEST-123 discovery release"))
            conn.commit()
        plan = {"content_hint": "jav", "search_query": "discovery", "adult_search_queries": ["discovery"]}
        with patch.object(db, "get_settings", return_value={}), \
             patch("adult_catalog.configured", return_value=False), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch("news_ai_agent._ensure_jav_covers", side_effect=lambda picks, **kwargs: picks), \
             patch("artists_service.list_artists", return_value={"artists": []}):
            result = agent.ask_news_agent("adult", "discovery", approved_plan=plan)
        pick = next(p for p in result["picks"] if p["title"] == "TEST-123 discovery release")
        rows = sources.lookup_download_sources("jav", association_scope=pick["association_scope"], association_key=pick["association_key"])
        self.assertEqual(len(rows), 1)
        self.assertEqual(pick["source_ids"], [rows[0]["source_id"]])
        self.assertEqual(sources.lookup_download_sources("english_adult", ids=pick["source_ids"]), [])

    def test_adult_thematic_query_balances_scenes_and_jav_without_jav_bias(self):
        plan = agent._heuristic_plan("adult", "find for me a defloration theme videos", {})
        self.assertEqual(plan["content_hint"], "all")
        self.assertIn("defloration", plan["search_query"].lower())

        calls = []

        def fake_tpdb_search(query="", site_id="", content="all", page=1, per_page=24, order="recently_released", pages=1):
            calls.append((query, content, order, pages))
            if content == "english_adult":
                return {
                    "ok": True,
                    "configured": True,
                    "items": [
                        {
                            "id": "sc1",
                            "title": "Czech Virgin Defloration Experience",
                            "site": "Czech",
                            "year": 2024,
                            "description": "Defloration theme",
                            "poster_url": "",
                        },
                        {
                            "id": "sc2",
                            "title": "First-Time Customer at Salon",
                            "site": "Generic",
                            "year": 2025,
                            "description": "Customer",
                            "poster_url": "",
                        },
                    ],
                }
            return {
                "ok": True,
                "configured": True,
                "items": [
                    {
                        "id": "jv1",
                        "code_id": "MUDR-999",
                        "title": "Pure Defloration Story",
                        "site": "Muku",
                        "year": 2027,
                        "description": "Defloration",
                        "poster_url": "",
                    }
                ],
            }

        with patch("adult_catalog.configured", return_value=True), \
             patch("adult_catalog.search", side_effect=fake_tpdb_search), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}):
            res = agent.ask_news_agent("adult", "find for me a defloration theme videos")
            self.assertTrue(res["ok"])
            self.assertTrue(any(c[1] == "english_adult" and c[2] == "most_relevant" for c in calls))
            self.assertTrue(any(c[1] == "jav" and c[2] == "most_relevant" for c in calls))
            titles = [p["title"] for p in res["picks"]]
            self.assertIn("Czech Virgin Defloration Experience", titles)
            self.assertIn("MUDR-999 Pure Defloration Story", titles)
            self.assertLess(
                titles.index("Czech Virgin Defloration Experience"),
                titles.index("First-Time Customer at Salon"),
            )

    def test_curator_removes_100_result_cap_for_general_and_adult(self):
        many_general = [
            {
                "pick_key": f"gen_{i}",
                "category": "general",
                "title": f"General Film {i}",
                "year": 2024,
                "rank_order": i,
            }
            for i in range(135)
        ]
        with patch("smart_news_service.explore_topic", return_value={"picks": many_general}):
            res_gen = agent.ask_news_agent("general", "world cinema gems")
            self.assertGreaterEqual(res_gen["total"], 135)
            self.assertEqual(res_gen["total"], len(res_gen["picks"]))

        many_adult_items = [
            {
                "id": f"ad_{i}",
                "title": f"Adult Scene {i}",
                "site": "Vixen",
                "year": 2024,
                "description": "Glamour",
                "poster_url": "",
            }
            for i in range(125)
        ]
        with patch("adult_catalog.configured", return_value=True), \
             patch("adult_catalog.search", return_value={"ok": True, "configured": True, "items": many_adult_items}), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}):
            res_ad = agent.ask_news_agent("adult", "couple romance drama")
            self.assertGreaterEqual(res_ad["total"], 125)
            self.assertEqual(res_ad["total"], len(res_ad["picks"]))

    def test_chat_narrow_turn2_preserves_original_theme_without_p1_seed_pollution(self):
        msgs = [
            {"role": "user", "content": "find for me a defloration theme videos"},
            {"role": "assistant", "content": "Apakah Anda lebih menyukai produksi Barat (English/European) atau gaya JAV (Jepang)?"},
            {"role": "user", "content": "Barat / English Adult"},
        ]
        with patch("ai_llm_client.generate_json", return_value={"data": {}, "provider": "local_heuristic", "fallback": True}):
            res = agent.chat_narrow_down("adult", "find for me a defloration theme videos", messages=msgs)
        self.assertTrue(res["ok"])
        plan = res["proposed_plan"]
        self.assertEqual(plan["content_hint"], "english_adult")
        self.assertIn("defloration", plan["search_query"].lower())
        joined_q = " ".join(plan.get("adult_search_queries") or []).lower()
        self.assertIn("defloration", joined_q)
        self.assertNotIn("burlesque", joined_q)
        self.assertNotIn("body art", joined_q)
        self.assertNotIn("public agent", joined_q)

    def test_defloration_search_and_library_refinement(self):
        messages = [
            {"role": "user", "content": "defloration"},
            {"role": "assistant", "content": "I prepared a search plan."},
            {"role": "user", "content": "Exclude titles in Library"},
        ]
        plan = agent._heuristic_chat_narrow("adult", messages, {})["proposed_plan"]
        self.assertEqual(plan["search_query"], "defloration")
        self.assertEqual(plan["adult_search_queries"], ["defloration"])

        items = [
            {"title": "Defloration Existing", "site": "Example", "year": 2024},
            {"title": "Defloration New", "site": "Example", "year": 2024},
        ]
        with db.get_connection() as conn:
            conn.execute("INSERT INTO media_items (unique_key, file_name, title, created_at, updated_at) VALUES (?, ?, ?, datetime('now'), datetime('now'))",
                         ("existing", "existing.mp4", "Defloration Existing"))
            conn.commit()
        with patch("adult_catalog.configured", return_value=True), \
             patch("adult_catalog.search", return_value={"items": items}) as search, \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch("news_ai_agent._search_local_jav_catalog", return_value=[]), \
             patch("news_ai_agent._ensure_jav_covers", side_effect=lambda picks, **kwargs: picks), \
             patch("artists_service.list_artists", return_value={"artists": []}):
            first = agent.ask_news_agent("adult", "defloration", approved_plan=plan)
            second = agent.ask_news_agent("adult", "defloration", approved_plan=plan, exclude_in_library=True)
        self.assertEqual({p["title"] for p in first["picks"]}, {"Defloration Existing", "Defloration New"})
        self.assertEqual([p["title"] for p in second["picks"]], ["Defloration New"])
        self.assertTrue(all(call.kwargs["query"] == "defloration" for call in search.call_args_list))

    def test_invalid_llm_plan_reports_local_fallback(self):
        with patch("ai_llm_client.generate_json", return_value={"data": {}, "provider": "gemini", "fallback": False}):
            result = agent.chat_narrow_down("adult", "defloration")
        self.assertEqual(result["provider"], "local_heuristic")
        self.assertTrue(result["fallback"])
        self.assertTrue(result["degraded"])

    def test_indonesian_prompt_gets_english_curator_copy_and_english_only_instruction(self):
        response = {"assistant_reply": "Saya sudah menyiapkan rencana pencarian.",
                    "suggested_refinements": ["Pilih tahun rilis"],
                    "proposed_plan": {"search_query": "mystery film", "content_hint": "all"}}
        captured = {}

        def generate_json(system_prompt, user_prompt, **kwargs):
            captured["system_prompt"] = system_prompt
            captured["user_prompt"] = user_prompt
            return {"data": response, "provider": "fixture", "fallback": False}

        with patch.object(agent.llm_client, "generate_json", side_effect=generate_json):
            result = agent.chat_narrow_down("general", "tolong cari film misteri")

        self.assertIn("Always reply in English", captured["system_prompt"])
        self.assertIn("tolong cari film misteri", captured["user_prompt"])
        self.assertIn("I prepared a curation plan", result["assistant_reply"])
        self.assertTrue(all("tahun" not in item.lower() for item in result["suggested_refinements"]))
        self.assertEqual(result["proposed_plan"]["search_query"], "mystery film")

    def test_english_model_copy_and_proper_title_are_preserved(self):
        response = {"assistant_reply": "I found a useful direction.",
                    "suggested_refinements": ["Focus on mystery"],
                    "proposed_plan": {"search_query": "mystery", "content_hint": "all"}}
        with patch.object(agent.llm_client, "generate_json", return_value={
            "data": response, "provider": "fixture", "fallback": False,
        }):
            result = agent.chat_narrow_down("general", "film misteri")
        self.assertEqual(result["assistant_reply"], "I found a useful direction.")
        self.assertEqual(result["suggested_refinements"], ["Focus on mystery"])

    def test_short_theme_prompt_uses_theme_in_fallback(self):
        messages = [{"role": "user", "content": "show me a defloration videos"}]
        plan = agent._heuristic_chat_narrow("adult", messages, {})["proposed_plan"]
        self.assertEqual(plan["search_query"], "defloration")
        self.assertEqual(plan["adult_search_queries"], ["defloration"])
        self.assertFalse(plan["recommended_titles"])

    def test_fallback_refinements_keep_theme_out_of_region_and_year_query_noise(self):
        for reply in ("Western Adult (English)", "2023–2026 releases only"):
            messages = [{"role": "user", "content": "defloration"}, {"role": "user", "content": reply}]
            plan = agent._heuristic_chat_narrow("adult", messages, {})["proposed_plan"]
            self.assertEqual(plan["search_query"], "defloration")
            self.assertEqual(plan["adult_search_queries"], ["defloration"])
            if reply.startswith("2023"):
                self.assertEqual((plan["year_min"], plan["year_max"]), (2023, 2026))
            else:
                self.assertEqual(plan["content_hint"], "english_adult")

    def test_model_chat_plan_keeps_short_theme_and_explicit_constraints(self):
        messages = [{"role": "user", "content": "defloration"},
                    {"role": "user", "content": "Western Adult (English)"},
                    {"role": "user", "content": "2023–2026 releases only"}]
        payload = {"assistant_reply": "Plan ready", "proposed_plan": {
            "search_query": "Czech", "adult_search_queries": ["Czech", "first time"], "content_hint": "all"}}
        with patch("ai_llm_client.generate_json", return_value={"data": payload, "provider": "gemini", "fallback": False}):
            plan = agent.chat_narrow_down("adult", "defloration", messages=messages)["proposed_plan"]
        self.assertEqual(plan["search_query"], "defloration")
        self.assertEqual(plan["adult_search_queries"], ["defloration", "first time"])
        self.assertEqual(plan["content_hint"], "english_adult")
        self.assertEqual((plan["year_min"], plan["year_max"]), (2023, 2026))

    def test_model_plan_preserves_multiword_theme_and_original_jav_code(self):
        bad_plan = {"search_query": "Czech", "adult_search_queries": ["Czech", "inexperienced"]}
        plan = agent._stabilize_short_theme_plan(bad_plan, "first time", "adult")
        self.assertEqual(plan["search_query"], "first time")
        self.assertEqual(plan["adult_search_queries"], ["first time", "inexperienced"])
        code_plan = {"search_query": "TEST-123", "adult_search_queries": ["TEST-123"]}
        self.assertEqual(agent._stabilize_short_theme_plan(code_plan, "TEST-123", "adult"), code_plan)
        fc2_plan = {"search_query": "FC2-PPV-123456", "adult_search_queries": ["FC2-PPV-123456"]}
        self.assertEqual(agent._stabilize_short_theme_plan(fc2_plan, "FC2-PPV-123456", "adult"), fc2_plan)

    def test_reference_expansion_does_not_add_unrelated_region_to_short_theme(self):
        plan = {"content_hint": "english_adult", "search_query": "defloration", "adult_search_queries": ["defloration"]}
        cfg = {"prowlarr_url": "http://127.0.0.1:9696", "prowlarr_api_key": "fixture"}
        with patch.object(db, "get_settings", return_value=cfg), \
             patch("reference_catalog_service.search_reference_index", return_value={"suggested_queries": ["Czech", "defloration classic"]}), \
             patch("discovery_indexers.search_prowlarr", return_value=[]) as search, \
             patch("adult_catalog.configured", return_value=False), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch("artists_service.list_artists", return_value={"artists": []}):
            agent.ask_news_agent("adult", "defloration", approved_plan=plan)
        self.assertEqual([call.args[0] for call in search.call_args_list], ["defloration", "defloration classic"])

    def test_explicit_new_topic_replaces_the_original_theme(self):
        for reply in ("Instead search for thriller", "Instead find thriller", "Instead look for thriller", "Ganti tema menjadi thriller"):
            with self.subTest(reply=reply):
                messages = [{"role": "user", "content": "defloration"}, {"role": "user", "content": reply}]
                with patch("ai_llm_client.generate_json", return_value={"data": {}, "provider": "local_heuristic", "fallback": True}):
                    plan = agent.chat_narrow_down("adult", "defloration", messages=messages)["proposed_plan"]
                self.assertEqual(plan["search_query"], "thriller")
                self.assertNotIn("defloration", " ".join(plan["adult_search_queries"]))

    def test_relevance_uses_token_boundaries(self):
        self.assertEqual(agent._curator_relevance("A Virginia story", "", ["virgin"])[0], 0)
        self.assertEqual(agent._curator_relevance("A virgin story", "", ["virgin"])[0], 3)
        self.assertEqual(agent._curator_intent_tokens("Japanese defloration videos"), ["defloration"])
        self.assertEqual(agent._heuristic_plan("adult", "Japanese defloration videos", {})["content_hint"], "jav")

    def test_relevance_labeled_synthetic_cases(self):
        path = os.path.join(os.path.dirname(__file__), "fixtures", "ai_curator_relevance_cases.json")
        with open(path, encoding="utf-8") as fh:
            cases = json.load(fh)
        for case in cases:
            with self.subTest(case=case["id"]):
                tier, _ = agent._curator_relevance(case["title"], case["metadata"], case["tokens"])
                self.assertEqual(tier, case["tier"])

    def test_relevance_and_constraints_across_sources_show_unknown_honestly(self):
        plan = {"content_hint": "english_adult", "search_query": "defloration",
                "adult_search_queries": ["defloration", "first time"], "year_min": 2023, "year_max": 2026}
        prow = [{"kind": "torrent", "title": "Fixture defloration exact", "hash": "a" * 40,
                 "prowlarr_indexer": "Fixture"}]
        catalog = {"items": [{"title": "Fixture metadata match", "description": "defloration", "year": 2024},
                             {"title": "Fixture old defloration", "year": 2020},
                             {"title": "Fixture unknown year", "year": "not-a-year"}]}
        topic = {"picks": [{"title": "Fixture generic suggestion", "source_name": "Fixture",
                            "keywords": ["defloration"], "year": 2024, "rank_order": 1},
                           {"title": "Fixture known JAV", "source_name": "JAV Local", "year": 2024},
                           {"title": "TEST-123 Fixture unclassified", "source_name": "Fixture", "year": 2024}]}
        cfg = {"prowlarr_url": "http://127.0.0.1:9696", "prowlarr_api_key": "fixture"}
        with patch.object(db, "get_settings", return_value=cfg), \
             patch("discovery_indexers.search_prowlarr", return_value=prow), \
             patch("adult_catalog.configured", return_value=True), \
             patch("adult_catalog.search", return_value=catalog), \
             patch("smart_news_service.explore_topic", return_value=topic), \
             patch("news_ai_agent._ensure_jav_covers", side_effect=lambda picks, **kwargs: picks), \
             patch("artists_service.list_artists", return_value={"artists": []}):
            result = agent.ask_news_agent("adult", "defloration", approved_plan=plan)
        picks = {p["title"]: p for p in result["picks"]}
        self.assertNotIn("Fixture known JAV", picks)
        self.assertNotIn("Fixture old defloration", picks)
        self.assertEqual(picks["Fixture defloration exact"]["relevance_label"], "Keywords in title")
        self.assertEqual(picks["Fixture defloration exact"]["year_constraint_status"], "unknown")
        self.assertEqual(picks["Fixture defloration exact"]["market_constraint_status"], "unknown")
        self.assertEqual(picks["Fixture metadata match"]["relevance_label"], "Keywords in source metadata")
        self.assertEqual(picks["Fixture metadata match"]["market_constraint_status"], "matched")
        self.assertNotIn("_relevance_source_text", picks["Fixture metadata match"])
        self.assertEqual(picks["Fixture generic suggestion"]["relevance_label"], "Relevance unverified")
        self.assertEqual(picks["Fixture unknown year"]["year_constraint_status"], "unknown")
        self.assertIsNone(picks["Fixture unknown year"]["year"])
        self.assertEqual(picks["TEST-123 Fixture unclassified"]["market_constraint_status"], "unknown")
        self.assertEqual(result["picks"][0]["title"], "Fixture defloration exact")

    def test_large_ai_result_is_retrievable_across_pages(self):
        picks = [{"title": f"Result {i}", "description": "x" * 1200} for i in range(250)]
        with patch.object(agent, "ask_news_agent", return_value={"ok": True, "total": len(picks), "picks": picks}):
            response = self.client.post("/api/news/agent/ask", json={"category": "adult", "prompt": "defloration"})
            result = wait_task_result(self.client, response)
        self.assertNotIn("truncated", result)
        self.assertEqual(result["result_count"], len(picks))
        token = result["result_token"]
        collected, offset, pages = [], 0, 0
        while offset is not None:
            response = self.client.get(f"/api/news/agent/results/{token}?offset={offset}")
            self.assertEqual(response.status_code, 200)
            body = response.get_json()
            collected.extend(body["items"])
            offset = body["next_offset"]
            pages += 1
        self.assertGreater(pages, 1)
        self.assertEqual(collected, picks)
        self.assertEqual(self.client.get(f"/api/news/agent/results/{token}?offset=-1").status_code, 400)
        self.assertEqual(self.client.get("/api/news/agent/results/not-a-token").status_code, 404)
        with agent._RESULT_LOCK:
            agent._RESULT_CACHE[token] = (0, [])
        self.assertEqual(self.client.get(f"/api/news/agent/results/{token}").status_code, 404)

    def test_prowlarr_results_survive_theporndb_quota(self):
        import adult_catalog
        rows = [{"title": "Defloration Sample", "prowlarr_indexer": "Example", "kind": "nzb", "url": ""}]
        cfg = {"prowlarr_url": "http://127.0.0.1:9696", "prowlarr_api_key": "test-key"}
        plan = {"content_hint": "english_adult", "search_query": "defloration", "adult_search_queries": ["defloration"]}
        with patch.object(db, "get_settings", return_value=cfg), \
             patch("discovery_indexers.search_prowlarr", return_value=rows) as prowlarr, \
             patch("adult_catalog.configured", return_value=True), \
             patch("adult_catalog.search", side_effect=adult_catalog.CatalogError("rate limited", 429)) as tpdb, \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch("news_ai_agent._ensure_jav_covers", side_effect=lambda picks, **kwargs: picks), \
             patch("artists_service.list_artists", return_value={"artists": []}):
            result = agent.ask_news_agent("adult", "defloration", approved_plan=plan)
        self.assertTrue(prowlarr.called)
        self.assertEqual(tpdb.call_count, 1)
        self.assertIn("Defloration Sample", [p["title"] for p in result["picks"]])
        self.assertTrue(any("rate limit" in note for note in result["scrape_notes"]))

    def test_drunkenslug_catalog_preserves_direct_nzb_reference(self):
        with db.get_connection() as conn:
            conn.execute("INSERT INTO ds_catalog_items (site_id, guid, title, created_at, updated_at) VALUES (?, ?, ?, datetime('now'), datetime('now'))",
                         ("fixture", "fixture-guid", "Fixture discovery release"))
            conn.commit()
        plan = {"content_hint": "english_adult", "search_query": "discovery", "adult_search_queries": ["discovery"]}
        with patch.object(db, "get_settings", return_value={}), \
             patch("adult_catalog.configured", return_value=False), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch("news_ai_agent._ensure_jav_covers", side_effect=lambda picks, **kwargs: picks), \
             patch("artists_service.list_artists", return_value={"artists": []}):
            result = agent.ask_news_agent("adult", "discovery", approved_plan=plan)
        pick = next(p for p in result["picks"] if p["title"] == "Fixture discovery release")
        self.assertIn("drunkenslug", pick["source_types"])
        source = pick["direct_sources"][0]
        self.assertEqual((source["kind"], source["nzb_indexer"], source["nzb_item_id"]),
                         ("usenet", "drunkenslug", "fixture-guid"))

    def test_drunkenslug_search_filters_before_popularity_limit(self):
        with db.get_connection() as conn:
            conn.executemany(
                "INSERT INTO ds_catalog_items (site_id, guid, title, grabs, created_at, updated_at) VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))",
                [("fixture", f"other-{i}", "Unrelated popular title", 1000) for i in range(3001)],
            )
            conn.execute(
                "INSERT INTO ds_browse_items (scope, guid, title, grabs, created_at, updated_at) VALUES (?, ?, ?, ?, datetime('now'), datetime('now'))",
                ("fixture", "low-grab-guid", "Fixture discovery release", 1),
            )
            conn.commit()
        plan = {"content_hint": "english_adult", "search_query": "discovery", "adult_search_queries": ["discovery"]}
        with patch.object(db, "get_settings", return_value={}), \
             patch("adult_catalog.configured", return_value=False), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch("news_ai_agent._ensure_jav_covers", side_effect=lambda picks, **kwargs: picks), \
             patch("artists_service.list_artists", return_value={"artists": []}):
            result = agent.ask_news_agent("adult", "discovery", approved_plan=plan)
        pick = next(p for p in result["picks"] if p["title"] == "Fixture discovery release")
        self.assertIn("drunkenslug", pick["source_types"])
        self.assertEqual(pick["direct_sources"][0]["nzb_item_id"], "low-grab-guid")

    def test_prowlarr_direct_reference_is_usable_and_drops_credentials(self):
        magnet = agent._prowlarr_direct_source({"kind": "torrent", "title": "Fixture", "hash": "a" * 40,
                                                "magnet": "magnet:?xt=urn:btih:" + "a" * 40 + "&tr=https://example.invalid/private"})
        self.assertEqual(magnet["magnet"], "magnet:?xt=urn:btih:" + "a" * 40)
        self.assertIsNone(magnet["cached"])
        self.assertIsNone(agent._prowlarr_direct_source({"kind": "torrent", "title": "No hash"}))
        nzb = agent._prowlarr_direct_source({"kind": "usenet", "title": "Fixture", "nzb_indexer": "prowlarr",
                                             "nzb_item_id": "/api/v1/indexer/1/download?apikey=secret&id=123"})
        self.assertNotIn("nzb_item_id", nzb)
        self.assertIn("id=123", agent.get_direct_source(nzb["source_token"])["nzb_item_id"])
        self.assertNotIn("secret", str(nzb))
        self.assertIsNone(agent._prowlarr_direct_source({"kind": "usenet", "nzb_indexer": "prowlarr", "nzb_item_id": "https://example.invalid/"}))

    def test_prowlarr_nzb_token_requires_user_submission_and_expires(self):
        source = agent._prowlarr_direct_source({"kind": "usenet", "title": "Fixture", "nzb_indexer": "prowlarr",
                                                "nzb_item_id": "/api/v1/indexer/1/download?id=123"})
        token = source["source_token"]
        with patch("routes_downloads.dispatch_submit", return_value={"ok": True}) as submit:
            response = self.client.post("/api/news/agent/direct-source/submit", json={"source_token": token, "category": "english_adult"})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(submit.call_args.args[0]["nzb_item_id"], "/api/v1/indexer/1/download?id=123")
            self.assertEqual(submit.call_args.args[0]["cache_mode"], "uncached")
            self.assertEqual(self.client.post("/api/news/agent/direct-source/submit", json={"source_token": token, "category": "general_movie"}).status_code, 400)
            self.assertEqual(submit.call_count, 1)
        with agent._DIRECT_SOURCE_LOCK:
            agent._DIRECT_SOURCE_CACHE[token] = (0, {})
        self.assertEqual(self.client.post("/api/news/agent/direct-source/submit", json={"source_token": token, "category": "english_adult"}).status_code, 404)

    def test_prowlarr_token_submission_passes_only_supported_cover_url(self):
        source = agent._prowlarr_direct_source({"kind": "usenet", "title": "Fixture", "nzb_indexer": "prowlarr",
                                                "nzb_item_id": "/api/v1/indexer/1/download?id=123"})
        token = source["source_token"]
        with patch("routes_downloads.dispatch_submit", return_value={"ok": True}) as submit:
            response = self.client.post("/api/news/agent/direct-source/submit", json={
                "source_token": token, "category": "jav", "poster_url": "https://example.invalid/fixture.jpg",
                "metadata": {"name": "must not pass"},
            })
            self.assertEqual(response.status_code, 200)
            payload = submit.call_args.args[0]
            self.assertEqual(payload["poster_url"], "https://example.invalid/fixture.jpg")
            self.assertNotIn("metadata", payload)
            response = self.client.post("/api/news/agent/direct-source/submit", json={
                "source_token": token, "category": "jav", "poster_url": "http://example.invalid/fixture.jpg",
            })
            self.assertEqual(response.status_code, 200)
            self.assertNotIn("poster_url", submit.call_args.args[0])

    def test_prowlarr_duplicate_merges_sources_and_available_cover(self):
        title = "Fixture Defloration Scene"
        rows = [
            {"kind": "torrent", "hash": "a" * 40, "title": title, "prowlarr_indexer": "Example"},
            {"kind": "torrent", "hash": "b" * 40, "title": title, "prowlarr_indexer": "Example"},
        ]
        plan = {"content_hint": "english_adult", "search_query": "defloration", "adult_search_queries": ["defloration"]}
        cfg = {"prowlarr_url": "http://127.0.0.1:9696", "prowlarr_api_key": "test-key"}
        with patch.object(db, "get_settings", return_value=cfg), \
             patch("discovery_indexers.search_prowlarr", return_value=rows), \
             patch("adult_catalog.configured", return_value=True), \
             patch("adult_catalog.search", return_value={"items": [{"title": title, "poster_url": "https://example.invalid/poster.jpg"}]}), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch("news_ai_agent._ensure_jav_covers", side_effect=lambda picks, **kwargs: picks), \
             patch("artists_service.list_artists", return_value={"artists": []}):
            result = agent.ask_news_agent("adult", "defloration", approved_plan=plan)
        pick = next(p for p in result["picks"] if p["title"] == title)
        self.assertEqual(set(pick["source_types"]), {"prowlarr", "theporndb"})
        self.assertEqual(len(pick["direct_sources"]), 2)
        self.assertEqual(pick["poster_url"], "https://example.invalid/poster.jpg")

    def test_prowlarr_drunkenslug_result_keeps_both_filter_sources(self):
        rows = [{"kind": "torrent", "hash": "a" * 40, "title": "Fixture discovery release",
                 "prowlarr_indexer": "Drunken Slug"}]
        plan = {"content_hint": "english_adult", "search_query": "discovery", "adult_search_queries": ["discovery"]}
        cfg = {"prowlarr_url": "http://127.0.0.1:9696", "prowlarr_api_key": "test-key"}
        with patch.object(db, "get_settings", return_value=cfg), \
             patch("discovery_indexers.search_prowlarr", return_value=rows), \
             patch("adult_catalog.configured", return_value=False), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch("news_ai_agent._ensure_jav_covers", side_effect=lambda picks, **kwargs: picks), \
             patch("artists_service.list_artists", return_value={"artists": []}):
            result = agent.ask_news_agent("adult", "discovery", approved_plan=plan)
        pick = next(p for p in result["picks"] if p["title"] == "Fixture discovery release")
        self.assertEqual(set(pick["source_types"]), {"prowlarr", "drunkenslug"})

    def test_adult_search_falls_back_to_recently_released_if_most_relevant_fails(self):
        calls = []

        def fake_tpdb(query="", site_id="", content="all", page=1, per_page=24, order="recently_released", pages=1):
            calls.append((query, content, order, pages))
            if order == "most_relevant":
                raise RuntimeError("ThePornDB returned HTTP 422.")
            return {
                "ok": True,
                "configured": True,
                "items": [
                    {
                        "id": "fb1",
                        "title": "Defloration Story Fallback",
                        "site": "Czech",
                        "year": 2024,
                        "description": "Defloration",
                        "poster_url": "",
                    }
                ],
            }

        plan = {
            "content_hint": "english_adult",
            "adult_search_queries": ["defloration"],
            "search_query": "defloration",
        }
        with patch("adult_catalog.configured", return_value=True), \
             patch("adult_catalog.search", side_effect=fake_tpdb), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}):
            res = agent.ask_news_agent("adult", "search for me a defloration theme videos", approved_plan=plan)
        self.assertTrue(res["ok"])
        self.assertTrue(any(c[2] == "most_relevant" for c in calls))
        self.assertTrue(any(c[2] == "recently_released" for c in calls))
        self.assertIn("Defloration Story Fallback", [p["title"] for p in res["picks"]])

    def test_prowlarr_ai_curator_search_excludes_6060_imageset_and_6080_sd(self):
        import discovery_indexers as disc_idx

        captured_params = []

        class FakeResp:
            status_code = 200

            def __init__(self, payload):
                import json
                self._raw = json.dumps(payload).encode("utf-8")

            def iter_content(self, chunk_size=65536):
                yield self._raw

            def close(self):
                pass

        fake_releases = [
            {
                "title": "Defloration.HD.1080p.MP4",
                "protocol": "torrent",
                "infoHash": "a" * 40,
                "seeders": 42,
                "indexer": "MockIndexer",
                "categories": [{"id": 6040, "name": "XXX/x264"}],
            },
            {
                "title": "Defloration.Unhashed.Torrent.1080p",
                "protocol": "torrent",
                "downloadUrl": "http://127.0.0.1:9696/1/download?apikey=x&file=test",
                "infoUrl": "https://example.invalid/release/123",
                "seeders": 15,
                "indexer": "MockIndexer",
                "categories": [{"id": 6040, "name": "XXX/x264"}],
            },
            {
                "title": "Defloration.Photo.Set.Imageset",
                "protocol": "torrent",
                "infoHash": "b" * 40,
                "seeders": 99,
                "indexer": "MockIndexer",
                "categories": [{"id": 6060, "name": "XXX/ImageSet"}],
            },
            {
                "title": "Defloration.SD.480p.XviD",
                "protocol": "torrent",
                "infoHash": "c" * 40,
                "seeders": 50,
                "indexer": "MockIndexer",
                "categories": [{"id": 6080, "name": "XXX/SD"}],
            },
        ]

        def fake_http_get(url, params=None, headers=None, timeout=None, stream=None):
            captured_params.append(dict(params or {}))
            return FakeResp(fake_releases)

        disc_idx.clear_prowlarr_cache()
        with patch.object(disc_idx.HTTP, "get", side_effect=fake_http_get):
            rows = disc_idx.search_prowlarr(
                "defloration",
                category="english_adult",
                limit=50,
                base_url="http://127.0.0.1:9696",
                api_key="test-prowlarr-key",
                exclude_categories={6060, 6080},
            )
        self.assertTrue(captured_params)
        sent_cats = captured_params[0].get("categories") or []
        self.assertNotIn(6060, sent_cats)
        self.assertNotIn(6080, sent_cats)
        self.assertIn(6040, sent_cats)
        row_titles = [r["title"] for r in rows]
        self.assertEqual(row_titles, ["Defloration.HD.1080p.MP4"])

        # Now verify ask_news_agent calls Prowlarr with exclude_categories={6060, 6080}
        plan = {
            "content_hint": "english_adult",
            "adult_search_queries": ["defloration"],
            "search_query": "defloration",
        }
        with patch.object(db, "get_settings", return_value={"prowlarr_url": "http://127.0.0.1:9696", "prowlarr_api_key": "test-prowlarr-key"}), \
             patch("adult_catalog.configured", return_value=False), \
             patch("smart_news_service.explore_topic", return_value={"picks": []}), \
             patch.object(disc_idx.HTTP, "get", side_effect=fake_http_get):
            disc_idx.clear_prowlarr_cache()
            res = agent.ask_news_agent("adult", "search for me a defloration theme videos", approved_plan=plan)
        self.assertTrue(res["ok"])
        pick_titles = [p["title"] for p in res["picks"]]
        self.assertIn("Defloration.HD.1080p.MP4", pick_titles)
        self.assertIn("Defloration.Unhashed.Torrent.1080p", pick_titles)
        self.assertNotIn("Defloration.Photo.Set.Imageset", pick_titles)
        self.assertNotIn("Defloration.SD.480p.XviD", pick_titles)


if __name__ == "__main__":
    unittest.main()
