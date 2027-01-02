"""Focused News article-cover fallback regression with mocked article data."""

import base64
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

GENERIC_XBIZ = "https://www.xbiz.com/static/images/xbiznews.jpg"
REAL_XBIZ = "https://images.xbiz.com/images/news/303048/900x506.jpg"
RELATED_POSTER = "https://images.example.test/related-poster.jpg"
UNRELATED_POSTER = "https://images.example.test/unrelated-poster.jpg"
PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/lWQAAAAASUVORK5CYII=")


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


def article(article_id, title, cover, source="XBIZ Movies & Stars"):
    return {
        "id": article_id,
        "article_key": f"fixture-{article_id}",
        "category": "general",
        "article_type": "news",
        "title": title,
        "subtitle": "Fixture article subtitle",
        "summary": "A mocked summary used to verify article image fallback behavior.",
        "body_text": "First paragraph with enough fixture content.\n\nSecond paragraph verifies the reader layout.",
        "source_name": source,
        "source_url": f"https://www.xbiz.com/news/{article_id}/fixture",
        "cover_url": cover,
        "badge_label": "Industry news",
        "published_at": "2027-01-02",
        "featured": 1 if article_id == 1 else 0,
        "tags": ["news"],
    }


articles = [
    article(1, "Featured generic without related pick", GENERIC_XBIZ),
    article(2, "Real XBIZ cover remains", REAL_XBIZ),
    article(3, "Generic with related poster", GENERIC_XBIZ),
    article(4, "Generic without related poster", GENERIC_XBIZ),
    article(5, "Grid generic without related poster", GENERIC_XBIZ),
    article(6, "Grid real XBIZ cover remains", REAL_XBIZ),
    article(7, "Grid generic with related poster", GENERIC_XBIZ),
    article(8, "Non XBIZ source keeps its own cover", "https://images.example.test/non-xbiz.jpg", "Rotten Tomatoes"),
]
picks = [
    {"article_id": 999, "title": "Unrelated pick", "poster_url": UNRELATED_POSTER, "category": "general"},
    {"article_id": 3, "title": "Related pick for article 3", "poster_url": RELATED_POSTER, "category": "general"},
    {"article_id": 7, "title": "Related pick for article 7", "poster_url": RELATED_POSTER, "category": "general"},
]


with tempfile.TemporaryDirectory(prefix="news_cover_qa_") as data:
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
            page = browser.new_page(viewport={"width": 1440, "height": 1000})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))

            def handle(route):
                parsed = urlparse(route.request.url)
                if parsed.path == "/api/news/feed":
                    route.fulfill(json={
                        "ok": True, "category": "general", "articles": articles, "picks": picks,
                        "keywords": [], "sources": [], "needs_refresh": False,
                        "daily_refresh": {"available": True, "due": False, "status": "completed", "local_date": "2027-01-02"},
                    })
                elif parsed.path.startswith("/api/"):
                    route.fulfill(json={"ok": True, "articles": [], "picks": [], "watches": [], "sources": []})
                elif parsed.hostname in ("images.xbiz.com", "www.xbiz.com", "images.example.test"):
                    route.fulfill(status=200, content_type="image/png", body=PNG)
                elif parsed.hostname not in ("127.0.0.1", "localhost"):
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", handle)
            page.goto(f"http://127.0.0.1:{server.server_port}/news/general", wait_until="domcontentloaded")
            page.get_by_role("heading", name="Featured generic without related pick").wait_for(timeout=15000)

            # Generic featured cover must not fall back to an unrelated global pick.
            assert page.locator(".tmh-news-hero-feature__bg").count() == 0

            side = page.locator(".tmh-news-side-card")
            assert side.count() == 3
            assert side.nth(0).locator("img").get_attribute("src") == REAL_XBIZ
            assert side.nth(1).locator("img").get_attribute("src") == RELATED_POSTER
            assert side.nth(2).locator("img").count() == 0
            assert side.nth(2).locator(".tmh-news-pick__fallback").count() == 1

            cards = page.locator(".tmh-news-card")
            assert cards.count() == 4
            assert cards.nth(0).locator("img").count() == 0
            assert cards.nth(0).locator(".tmh-news-pick__fallback").count() == 1
            assert cards.nth(1).locator("img").get_attribute("src") == REAL_XBIZ
            assert cards.nth(2).locator("img").get_attribute("src") == RELATED_POSTER
            assert cards.nth(3).locator("img").get_attribute("src") == "https://images.example.test/non-xbiz.jpg"

            # A real image failure falls back to the neutral monogram treatment.
            cards.nth(1).locator("img").evaluate("img => img.dispatchEvent(new Event('error'))")
            assert cards.nth(1).locator(".tmh-news-pick__fallback").count() == 1

            # Reader uses an article-linked poster, and uses a neutral source fallback when none exists.
            side.nth(1).click()
            dialog = page.get_by_role("dialog")
            dialog.locator(".tmh-news-brief__cover img").wait_for(timeout=5000)
            assert dialog.locator(".tmh-news-brief__cover img").get_attribute("src") == RELATED_POSTER
            dialog.locator(".tmh-news-brief__cover img").evaluate("img => img.dispatchEvent(new Event('error'))")
            assert dialog.locator(".tmh-news-brief__cover .tmh-news-pick__fallback").count() == 1
            dialog.get_by_role("button", name="Close dialog").click()
            side.nth(2).click()
            dialog = page.get_by_role("dialog")
            fallback = dialog.locator(".tmh-news-brief__cover .tmh-news-pick__fallback")
            fallback.wait_for(timeout=5000)
            assert "XBIZ Movies & Stars" in fallback.inner_text()
            assert not errors, errors
            print("PASS: generic XBIZ suppression, real XBIZ/non-XBIZ covers, related-only poster fallback, neutral fallback, image error, and article reader")
            browser.close()
    finally:
        server.shutdown()
        thread.join()
