"""Verify AI Curator taste-profile opt-in remains explicit and consistent."""
import os
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


with tempfile.TemporaryDirectory(prefix="smart_ai_taste_qa_") as data:
    os.environ["TBH_DATA_DIR"] = os.path.abspath(data)
    import app as app_module

    server = make_server("127.0.0.1", 0, app_module.app, threaded=True, request_handler=Quiet)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as p:
            options = {"headless": True, "args": ["--no-sandbox"]}
            if os.environ.get("TMH_QA_CHROMIUM"):
                options["executable_path"] = os.environ["TMH_QA_CHROMIUM"]
            browser = p.chromium.launch(**options)
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            calls, errors = [], []
            feedback_state = {}
            page.on("pageerror", lambda error: errors.append(str(error)))

            def handle(route):
                request = route.request
                path = urlparse(request.url).path
                body = request.post_data_json if request.method == "POST" and request.post_data else {}
                if path in ("/api/news/agent/chat", "/api/news/agent/ask"):
                    calls.append((path, body))
                if path == "/api/news/agent/feedback":
                    calls.append((path, body))
                    key = f"{body.get('category')}|{body.get('title')}|{body.get('year')}"
                    feedback_state[key] = None if body.get("feedback") == "clear" else body.get("feedback")
                    route.fulfill(json={"ok": True, "feedback": feedback_state[key]})
                    return
                if path == "/api/news/feed":
                    route.fulfill(json={"ok": True, "category": "general", "articles": [], "picks": [],
                                        "keywords": [], "sources": [], "needs_refresh": False})
                elif path == "/api/news/agent/for-you":
                    key = "general|For You Feedback Fixture|2024"
                    route.fulfill(json={"ok": True, "category": "general", "taste_summary": "Fixture profile", "picks": [
                        {"title": "For You Feedback Fixture", "year": 2024, "genres": ["Drama"],
                         "taste_score": 71, "taste_reason": "Matches Drama", "user_feedback": feedback_state.get(key)}
                    ]})
                elif path == "/api/news/agent/chat":
                    route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {
                        "ok": True, "assistant_reply": "Fixture plan is ready.",
                        "proposed_plan": {"search_query": "Fixture query"},
                    }}})
                elif path == "/api/news/agent/ask":
                    route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {
                        "ok": True, "picks": [{"title": "Fixture Taste Result", "year": 2025, "genres": ["Drama"]}], "total": 1,
                    }}})
                elif path.startswith("/api/news/"):
                    route.fulfill(json={"ok": True, "watches": [], "sources": [], "picks": []})
                elif request.url.startswith("http://127.0.0.1"):
                    route.continue_()
                else:
                    route.abort()

            page.route("**/*", handle)
            page.goto(f"http://127.0.0.1:{server.server_port}/news/general", wait_until="domcontentloaded")
            page.get_by_role("button", name="Ask AI").wait_for(timeout=15000)
            page.get_by_role("button", name="More like this").first.wait_for(timeout=15000)
            for selection in ("More like this", "Not for me", "Not for me"):
                feedback_button = page.get_by_role("button", name=selection).first
                feedback_button.click()
                page.wait_for_timeout(80)
                if selection == "More like this":
                    assert feedback_button.get_attribute("aria-pressed") == "true"
                elif selection == "Not for me" and feedback_state.get("general|For You Feedback Fixture|2024") == "dislike":
                    assert feedback_button.get_attribute("aria-pressed") == "true"
            for expected in ("like", "dislike", "clear"):
                assert any(path == "/api/news/agent/feedback" and body.get("feedback") == expected
                           and body.get("category") == "general" for path, body in calls), calls
            calls.clear()
            page_preference = page.get_by_label("Personalize AI Curator with my taste")
            assert not page_preference.is_checked()

            def ask_ai(prompt):
                page.get_by_label("Ask AI Curator").fill(prompt)
                page.get_by_role("button", name="Ask AI", exact=True).click()
                modal = page.get_by_role("dialog", name=prompt)
                page.get_by_text("Fixture plan is ready.", exact=True).wait_for(timeout=15000)
                return modal

            # Default-off reaches both planning and approved execution.
            modal = ask_ai("Default profile behavior")
            modal.get_by_role("button", name="Approve & Execute Search").click()
            page.get_by_text("Fixture Taste Result", exact=False).wait_for(timeout=15000)
            curated_like = modal.get_by_role("button", name="More like this")
            curated_like.click()
            curated_like.wait_for(state="attached")
            assert any(path == "/api/news/agent/feedback" and body.get("title") == "Fixture Taste Result"
                       for path, body in calls), calls
            assert [(path, body.get("use_taste")) for path, body in calls[:2]] == [
                ("/api/news/agent/chat", False), ("/api/news/agent/ask", False)
            ], calls
            modal.get_by_role("button", name="Close showcase").click()
            modal.wait_for(state="detached")

            # Page-level opt-in is carried into planning and execution.
            page_preference.check()
            modal = ask_ai("Personalized profile behavior")
            dialog_preference = modal.get_by_label("Use my category taste profile")
            assert dialog_preference.is_checked()
            assert calls[-1][0] == "/api/news/agent/chat" and calls[-1][1].get("use_taste") is True, calls

            # Dialog opt-out updates both the next request and the page control.
            dialog_preference.uncheck()
            assert not page_preference.is_checked()
            modal.get_by_role("button", name="Approve & Execute Search").click()
            page.get_by_text("Fixture Taste Result", exact=False).wait_for(timeout=15000)
            assert calls[-1][0] == "/api/news/agent/ask" and calls[-1][1].get("use_taste") is False, calls

            # Re-enable for a fresh live-search request; both category and preference are explicit.
            dialog_preference.check()
            modal.get_by_role("button", name="Re-scrape live").click()
            page.get_by_text("Fixture Taste Result", exact=False).wait_for(timeout=15000)
            assert calls[-1][0] == "/api/news/agent/ask"
            assert calls[-1][1].get("category") == "general" and calls[-1][1].get("use_taste") is True, calls[-1]
            assert not errors, errors

            adult_page = browser.new_page(viewport={"width": 1440, "height": 900})
            adult_page.add_init_script("localStorage.setItem('tbh_adult_v2_gate','1')")
            adult_page.on("pageerror", lambda error: errors.append(str(error)))
            adult_page.route("**/*", handle)
            adult_page.goto(f"http://127.0.0.1:{server.server_port}/news/adult", wait_until="domcontentloaded")
            adult_page.get_by_label("Personalize AI Curator with my taste").check()
            adult_page.get_by_label("Ask AI Curator").fill("Adult category taste")
            adult_page.get_by_role("button", name="Ask AI", exact=True).click()
            adult_modal = adult_page.get_by_role("dialog", name="Adult category taste")
            adult_page.get_by_text("Fixture plan is ready.", exact=True).wait_for(timeout=15000)
            assert calls[-1][0] == "/api/news/agent/chat"
            assert calls[-1][1].get("category") == "adult" and calls[-1][1].get("use_taste") is True, calls[-1]
            adult_modal.get_by_role("button", name="Approve & Execute Search").click()
            adult_page.get_by_text("Fixture Taste Result", exact=False).wait_for(timeout=15000)
            assert calls[-1][0] == "/api/news/agent/ask"
            assert calls[-1][1].get("category") == "adult" and calls[-1][1].get("use_taste") is True, calls[-1]
            adult_page.close()
            browser.close()
            print("PASS: Curator taste opt-in and reversible like/dislike feedback work across For You and Curator")
    finally:
        server.shutdown()
        thread.join()
