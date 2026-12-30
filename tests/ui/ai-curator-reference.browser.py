"""Verify AI suggestions and scraped sources are labeled in the Curator UI."""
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


with tempfile.TemporaryDirectory(prefix="curator_reference_browser_") as data:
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
            for width in (1440, 1280):
                page = browser.new_page(viewport={"width": width, "height": 900})
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))

                def handle(route):
                    parsed = urlparse(route.request.url)
                    if parsed.path == "/api/news/agent/chat":
                        route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {
                            "ok": True, "assistant_reply": "Fixture plan", "proposed_plan": {"search_query": "fixture"}}}})
                    elif parsed.path == "/api/news/agent/ask":
                        route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {
                            "ok": True, "picks": [
                                {"title": "Fixture Suggestion", "source_name": "AI Curator · unverified",
                                 "score_label": "AI suggestion · unverified", "year": None},
                                {"title": "Fixture Reference", "source_name": "Imdb Curated",
                                 "score_label": "Reference feed", "year": 2020}], "total": 2}}})
                    elif parsed.path == "/api/news/feed":
                        route.fulfill(json={"ok": True, "articles": [], "picks": [], "keywords": [], "sources": [], "needs_refresh": False})
                    elif parsed.path.startswith("/api/news/"):
                        route.fulfill(json={"ok": True, "watches": [], "sources": [], "picks": []})
                    elif parsed.hostname not in ("127.0.0.1", "localhost"):
                        route.abort()
                    else:
                        route.continue_()

                page.route("**/*", handle)
                page.goto(f"http://127.0.0.1:{server.server_port}/news/general", wait_until="domcontentloaded")
                page.wait_for_timeout(500)
                page.get_by_label("Ask AI Curator").fill("fixture")
                page.get_by_role("button", name="Ask AI", exact=True).click()
                page.get_by_role("button", name="Approve & Execute Search").click()
                page.get_by_text("Fixture Suggestion", exact=True).wait_for(timeout=15000)
                page.get_by_text("AI suggestion · unverified", exact=False).first.wait_for()
                page.get_by_text("Imdb Curated", exact=False).first.wait_for()
                assert not page.get_by_text("verified titles", exact=False).count()
                assert not errors, errors
                page.close()
            browser.close()
            print("PASS: AI Curator labels unverified suggestions and reference sources at 1440/1280")
    finally:
        server.shutdown()
        thread.join()
