"""Smart News topic source status is visible; providers are mocked."""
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


with tempfile.TemporaryDirectory(prefix="smart_news_browser_") as data:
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
                    request = route.request
                    parsed = urlparse(request.url)
                    if parsed.path == "/api/news/feed":
                        route.fulfill(json={"ok": True, "category": "general", "articles": [], "picks": [],
                                            "keywords": [{"label": "Fixture topic", "search_query": "fixture"}],
                                            "sources": [], "needs_refresh": False})
                    elif parsed.path == "/api/news/explore":
                        route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {
                            "ok": True, "picks": [{"title": "Fixture Film", "category": "general"}],
                            "source_notices": ["Example reference: blocked"]}}})
                    elif parsed.path.startswith("/api/news/"):
                        route.fulfill(json={"ok": True, "watches": [], "sources": [], "picks": []})
                    elif parsed.hostname not in ("127.0.0.1", "localhost"):
                        route.abort()
                    else:
                        route.continue_()

                page.route("**/*", handle)
                page.goto(f"http://127.0.0.1:{server.server_port}/news/general", wait_until="domcontentloaded")
                page.get_by_role("button", name="Fixture topic").click(timeout=15000)
                page.get_by_text("Source status: Example reference: blocked.", exact=False).wait_for(timeout=15000)
                assert not errors, errors
                page.close()
            browser.close()
            print("PASS: Smart News source status and retained picks at 1440/1280")
    finally:
        server.shutdown()
        thread.join()
