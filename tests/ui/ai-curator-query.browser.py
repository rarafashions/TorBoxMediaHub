"""Exercise source query construction with mocked provider responses."""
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


with tempfile.TemporaryDirectory(prefix="ai_query_qa_") as data:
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
            page.add_init_script("localStorage.setItem('tbh_adult_v2_gate','1');sessionStorage.setItem('tmh_radar_auto_adult','1')")
            long_title = "Western fixture " + "x" * 170
            picks = [
                {"title": "JAV fixture " + "y" * 130, "release_code": "SDMM-120", "search_category": "jav"},
                {"title": "A fixture [JUL-808] " + "z" * 130, "search_category": "jav"},
                {"title": long_title, "search_category": "english_adult"},
                {"title": "JAV fixture without code", "search_category": "jav"},
            ]
            calls, errors = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))

            def handle(route):
                request = route.request
                parsed = urlparse(request.url)
                path = parsed.path
                if path == "/api/adult/availability/search":
                    calls.append(request.post_data_json)
                    route.fulfill(json={"ok": True, "stage2": {"configured": True}, "torrents": {}, "nzb": []})
                elif path == "/api/news/agent/chat":
                    route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {
                        "ok": True, "assistant_reply": "Fixture plan", "proposed_plan": {"search_query": "fixture"}}}})
                elif path == "/api/news/agent/ask":
                    route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {
                        "ok": True, "picks": picks, "total": len(picks)}}})
                elif path == "/api/news/feed":
                    route.fulfill(json={"ok": True, "articles": [], "picks": [], "keywords": [], "sources": [], "needs_refresh": False})
                elif path.startswith("/api/news/"):
                    route.fulfill(json={"ok": True, "watches": [], "sources": [], "picks": []})
                elif parsed.hostname not in ("127.0.0.1", "localhost"):
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", handle)
            page.goto(f"http://127.0.0.1:{server.server_port}/news/adult", wait_until="domcontentloaded")
            page.wait_for_timeout(500)
            page.get_by_label("Ask AI Curator").fill("fixture")
            page.get_by_role("button", name="Ask AI", exact=True).click()
            page.get_by_text("Fixture plan", exact=True).wait_for(timeout=15000)
            page.get_by_role("button", name="Approve & Execute Search").click()
            for pick in picks:
                page.get_by_label(f"Select {pick['title']} for source search").check(force=True)
            page.get_by_text("Checked 4 title(s)", exact=False).wait_for(timeout=15000)
            assert [call["q"] for call in calls] == ["SDMM-120", "SDMM-120", "JUL-808", "JUL-808", long_title[:150], long_title[:150]], calls
            assert [call["stage"] for call in calls] == ["local", "configured"] * 3
            page.get_by_text("No JAV release code found", exact=False).wait_for()
            assert not errors, errors
            browser.close()
            print("PASS: AI Curator JAV codes and missing-code guard; non-JAV 150-character query with mocked API")
    finally:
        server.shutdown()
        thread.join()
