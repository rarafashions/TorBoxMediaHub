"""Isolated General editorial and Adults segment filter regression."""
import os
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from playwright.sync_api import sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


def article(key, category):
    return {
        "id": key, "category": category, "title": f"{key.title()} fixture brief",
        "summary": f"Fixture content for {key}.", "body_text": "Fixture body.",
        "content_status": "full_article", "content_label": "Full article",
        "source_name": "Fixture Publisher", "published_at": "2026-12-31",
    }


def pick(title, segment="western"):
    return {"title": title, "year": 2025, "category": "adult_video", "segment": segment}


with tempfile.TemporaryDirectory(prefix="news_filters_qa_") as data:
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
            for width, height in ((1440, 900), (1280, 800)):
                page = browser.new_page(viewport={"width": width, "height": height})
                calls, errors = [], []
                page.on("pageerror", lambda error: errors.append(str(error)))

                def handle(route):
                    request = route.request
                    parsed = urlparse(request.url)
                    query = parse_qs(parsed.query)
                    if parsed.path == "/api/news/feed":
                        category = query.get("category", ["general"])[0]
                        kind = query.get("type", ["all"])[0]
                        calls.append((category, kind))
                        if category == "adult":
                            route.fulfill(json={
                                "ok": True, "category": category, "articles": [], "keywords": [], "sources": [],
                                "picks": [pick("Fixture Western Pick", "western"), pick("Fixture JAV Pick", "jav")],
                                "needs_refresh": False,
                            })
                        else:
                            key = "all" if kind == "all" else kind
                            route.fulfill(json={
                                "ok": True, "category": category, "articles": [article(key, category)],
                                "picks": [], "keywords": [], "sources": [], "needs_refresh": False,
                            })
                    elif parsed.path.startswith("/api/news/"):
                        route.fulfill(json={"ok": True, "watches": [], "sources": [], "picks": []})
                    elif parsed.path.startswith("/api/artists"):
                        route.fulfill(json={"ok": True, "items": [], "artists": [], "total": 0})
                    elif parsed.hostname not in ("127.0.0.1", "localhost"):
                        route.abort()
                    else:
                        route.continue_()

                page.route("**/*", handle)
                page.goto(f"http://127.0.0.1:{server.server_port}/news/general", wait_until="domcontentloaded")
                page.get_by_text("All fixture brief", exact=True).wait_for(timeout=15000)
                filters = page.get_by_role("group", name="Editorial filter")
                recommendation = filters.get_by_role("button", name="Recommendations")
                recommendation.click()
                recommendation.wait_for()
                page.get_by_text("Recommendation fixture brief", exact=True).wait_for(timeout=15000)
                assert recommendation.get_attribute("aria-pressed") == "true"
                awards = filters.get_by_role("button", name="Awards")
                awards.focus()
                page.keyboard.press("Enter")
                page.get_by_text("Awards fixture brief", exact=True).wait_for(timeout=15000)
                assert awards.get_attribute("aria-pressed") == "true"
                hot_news = filters.get_by_role("button", name="Hot news")
                hot_news.click()
                page.get_by_text("Hot_News fixture brief", exact=True).wait_for(timeout=15000)
                assert hot_news.get_attribute("aria-pressed") == "true"
                all_stories = filters.get_by_role("button", name="All stories")
                all_stories.click()
                page.get_by_text("All fixture brief", exact=True).wait_for(timeout=15000)
                assert all_stories.get_attribute("aria-pressed") == "true"
                assert calls[:4] == [("general", "all"), ("general", "recommendation"),
                                     ("general", "awards"), ("general", "hot_news")], calls

                page.add_init_script("localStorage.setItem('tbh_adult_v2_gate', '1')")
                page.goto(f"http://127.0.0.1:{server.server_port}/news/adult", wait_until="domcontentloaded")
                page.get_by_text("Fixture Western Pick", exact=False).wait_for(timeout=15000)
                segments = page.get_by_role("group", name="18+ release segment")
                jav = segments.get_by_role("button", name="JAV & Fanza (1)")
                jav.click()
                page.get_by_text("Fixture JAV Pick", exact=False).wait_for()
                assert page.get_by_text("Fixture Western Pick", exact=False).count() == 0
                assert jav.get_attribute("aria-pressed") == "true"
                western = segments.get_by_role("button", name="Western / Awards (1)")
                western.click()
                page.get_by_text("Fixture Western Pick", exact=False).wait_for()
                assert page.get_by_text("Fixture JAV Pick", exact=False).count() == 0
                assert western.get_attribute("aria-pressed") == "true"
                all_adult = segments.get_by_role("button", name="All 18+ (2)")
                all_adult.click()
                page.get_by_text("Fixture Western Pick", exact=False).wait_for()
                page.get_by_text("Fixture JAV Pick", exact=False).wait_for()
                assert all_adult.get_attribute("aria-pressed") == "true"
                category_tabs = page.get_by_role("tablist", name="News categories")
                general_tab = category_tabs.get_by_role("tab", name="General Cinema")
                adult_tab = category_tabs.get_by_role("tab", name="Adults 18+")
                assert adult_tab.get_attribute("aria-selected") == "true"
                general_tab.focus()
                page.keyboard.press("ArrowRight")
                assert adult_tab.get_attribute("aria-selected") == "true"
                assert page.url.endswith("/news/adult"), page.url
                page.keyboard.press("ArrowLeft")
                assert general_tab.get_attribute("aria-selected") == "true"
                assert page.url.endswith("/news/general"), page.url
                page.go_back(wait_until="domcontentloaded")
                assert adult_tab.get_attribute("aria-selected") == "true"
                assert page.url.endswith("/news/adult"), page.url
                assert not errors, errors
                page.close()
            browser.close()
            print("PASS: General editorial filters and keyboard activation, Adults segment isolation, 1440x900 and 1280x800")
    finally:
        server.shutdown()
        thread.join()
