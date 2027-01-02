"""Isolated News reader and curated AI action regression.

The article, related pick, and AI task responses are fixtures. External links
and discovery navigation are observed only; no real provider or refresh runs.
"""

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


article = {
    "id": "fixture-article",
    "category": "general",
    "title": "Fixture Article Detail",
    "summary": "A short fixture summary for the reader.",
    "body_text": "The first substantive fixture paragraph describes the event and its source.\n\nThe second substantive fixture paragraph explains why the event matters to cinema readers.",
    "content_status": "full_article",
    "content_label": "Full article",
    "source_name": "Fixture Publisher",
    "published_at": "2026-12-31",
    "source_url": "https://publisher.example/fixture-article",
    "source_notice": "Original report from Fixture Publisher.",
    "badge_label": "Cinema News",
}
short_article = {
    "id": "fixture-short-update", "category": "general", "title": "Fixture Short Update",
    "summary": "A brief publisher update.", "body_text": "A brief publisher update with the confirmed event and date.",
    "content_status": "short_update", "content_label": "Short feed update",
    "content_notice": "The publisher provided a short update, not a full article.",
    "source_name": "Fixture Wire", "published_at": "2026-12-30",
}
pick = {"title": "Fixture Film", "year": 2025, "category": "general_movie", "article_id": "fixture-article"}


with tempfile.TemporaryDirectory(prefix="news_reader_qa_") as data:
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
            page.on("pageerror", lambda error: errors.append(str(error)))

            def handle(route):
                request = route.request
                parsed = urlparse(request.url)
                path = parsed.path
                body = request.post_data_json if request.method == "POST" and request.post_data else {}
                if path.startswith("/api/"):
                    calls.append((request.method, path, body))
                if path == "/api/news/feed":
                    route.fulfill(json={"ok": True, "category": "general", "articles": [article, short_article], "picks": [pick], "keywords": [], "sources": [], "needs_refresh": False})
                elif path == "/api/news/agent/chat":
                    route.fulfill(json={"ok": True, "task": {"task_id": "fixture-chat", "status": "completed", "result": {
                        "ok": True, "provider": "fixture", "assistant_reply": "Fixture plan is ready.",
                        "proposed_plan": {"search_query": "Fixture Film"},
                    }}})
                elif path == "/api/news/agent/ask":
                    route.fulfill(json={"ok": True, "task": {"task_id": "fixture-search", "status": "completed", "result": {
                        "ok": True, "picks": [{"title": "Fixture Search Result", "year": 2025}], "total": 1,
                    }}})
                elif path.startswith("/api/news/"):
                    route.fulfill(json={"ok": True, "watches": [], "items": [], "picks": [], "articles": [], "sources": []})
                elif parsed.hostname not in ("127.0.0.1", "localhost"):
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", handle)
            page.goto(f"http://127.0.0.1:{server.server_port}/news/general", wait_until="domcontentloaded")
            page.get_by_role("button", name="Read Full Brief").wait_for(timeout=15000)
            page.get_by_role("button", name="Read Full Brief").click(timeout=5000)
            dialog = page.get_by_role("dialog", name="Fixture Article Detail")
            dialog.get_by_text("Fixture Publisher · 2026-12-31", exact=True).wait_for()
            dialog.get_by_text("Original report from Fixture Publisher.", exact=True).wait_for()
            dialog.get_by_text("Visit Fixture Publisher", exact=True).wait_for()
            body = dialog.locator(".tmh-news-brief__body--full")
            assert body.locator("p").count() == 2
            assert body.evaluate("node => getComputedStyle(node).textAlign") == "justify"
            cover = dialog.locator(".tmh-news-brief__cover")
            assert cover.count() == 1
            assert cover.locator("img").count() == 0
            assert cover.locator(".tmh-news-pick__fallback").count() == 1
            assert dialog.get_by_role("link", name="Visit Fixture Publisher").get_attribute("href") == article["source_url"]
            with page.expect_popup() as source_popup_info:
                dialog.get_by_role("link", name="Visit Fixture Publisher").click()
            source_popup = source_popup_info.value
            source_popup.close()

            # Related-title navigation has a precise destination and does not start an availability request.
            with page.expect_popup() as popup_info:
                dialog.get_by_role("button", name="Find in Discovery").click()
            popup = popup_info.value
            assert "/discover?finder_q=Fixture+Film&finder_mode=mainstream" in popup.url, popup.url
            popup.close()
            assert dialog.is_visible()
            assert not [call for call in calls if call[1] in ("/api/adult/availability/search", "/api/discover/search-cache")]

            # Reading-to-Curator opens the planner only; execution remains a separate explicit action.
            page.keyboard.press("Escape")
            dialog.wait_for(state="detached")
            page.get_by_role("button", name="Read Full Brief").click()
            curator_opener = page.get_by_role("button", name="Explore titles from this brief")
            curator_opener.click()
            curator = page.get_by_role("dialog", name="List popular and most watched titles related to Fixture Article Detail")
            page.get_by_text("Fixture plan is ready.", exact=True).wait_for(timeout=15000)
            curator_return_target = page.get_by_role("button", name="Read Full Brief")
            assert curator.evaluate("node => node.contains(document.activeElement)"), "focus did not enter Curator dialog"
            page.keyboard.press("Shift+Tab")
            assert curator.evaluate("node => node.contains(document.activeElement)"), "Shift+Tab escaped Curator dialog"
            page.keyboard.press("Tab")
            assert curator.evaluate("node => node.contains(document.activeElement)"), "Tab escaped Curator dialog"
            chat_calls = [call for call in calls if call[1] == "/api/news/agent/chat"]
            assert len(chat_calls) == 1 and chat_calls[0][2].get("prompt") == "List popular and most watched titles related to Fixture Article Detail"
            assert not [call for call in calls if call[1] == "/api/news/agent/ask"]
            curator.get_by_role("button", name="Approve & Execute Search").click()
            page.get_by_text("Fixture Search Result", exact=False).wait_for(timeout=15000)
            curator.get_by_role("button", name="Fold results").click()
            curator.get_by_role("button", name="Show results (1)").wait_for()
            curator.get_by_role("button", name="Show results (1)").click()
            curator.get_by_role("button", name="Fold results").wait_for()
            curator.get_by_role("button", name="Follow topic").click()
            page.get_by_text("Topic added to Watched Topics.", exact=True).wait_for()
            watch_calls = [call[2] for call in calls if call[1] == "/api/news/agent/watches" and call[0] == "POST"]
            assert watch_calls and watch_calls[-1].get("prompt") == "List popular and most watched titles related to Fixture Article Detail"
            curator.get_by_role("button", name="Re-scrape live").click()
            page.get_by_text("Fixture Search Result", exact=False).wait_for(timeout=15000)
            ask_calls = [call[2] for call in calls if call[1] == "/api/news/agent/ask"]
            assert [body.get("refresh") for body in ask_calls] == [False, True], ask_calls

            # Short feed updates retain an honest label and do not look like a full article.
            curator.get_by_role("button", name="Close showcase").click()
            curator.wait_for(state="detached")
            assert curator_return_target.evaluate("node => document.activeElement === node"), "focus was not restored after Curator closed"
            page.locator(".tmh-news-side-card").click()
            short_dialog = page.get_by_role("dialog", name="Fixture Short Update")
            short_dialog.get_by_text("Short feed update", exact=True).wait_for()
            short_dialog.get_by_text("The publisher provided a short update, not a full article.", exact=True).wait_for()
            assert short_dialog.locator(".tmh-news-brief__body--full").count() == 0
            assert short_dialog.locator(".tmh-news-brief__body p").count() == 1
            assert not errors, errors
            print("PASS: full/short article states, provenance/links, Discovery and Curator planning/execution actions")
            browser.close()
    finally:
        server.shutdown()
        thread.join()
