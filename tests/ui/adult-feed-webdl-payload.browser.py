"""Browser-level mocked contract for the legacy adult-feed WebDL handoff."""

import os
import sys
import tempfile
import threading
from pathlib import Path

from playwright.sync_api import sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


with tempfile.TemporaryDirectory(prefix="adult_feed_webdl_qa_") as data:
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
            page = browser.new_page()
            submits = []

            def handle_submit(route):
                submits.append(route.request.post_data_json)
                route.fulfill(json={"ok": True, "message": "Fixture queued"})

            page.route("**/api/download/submit", handle_submit)
            page.goto(f"http://127.0.0.1:{server.server_port}/", wait_until="domcontentloaded")
            body = page.evaluate("""async () => {
              const { downloadRequest } = await import('/static/ui/core/discovery/download.js');
              const request = downloadRequest('webdl', {
                sourceKey: 'adult_feed', feedId: 'best_all_time', itemId: 'fixture-item-42',
                subtitles: [{ url: 'https://subs.example.test/fixture.srt', lang: 'en', name: 'English' }],
              });
              await fetch(request.endpoint, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(request.body) });
              return request.body;
            }""")
            assert body == submits[0]
            assert body["kind"] == "webdl"
            assert body["source_key"] == "adult_feed"
            assert body["feed_id"] == "best_all_time" and body["item_id"] == "fixture-item-42"
            assert body["subtitles"] == [{"url": "https://subs.example.test/fixture.srt", "lang": "en", "name": "English"}]
            assert "url" not in body and "title" not in body
            browser.close()
            print("PASS: adult-feed WebDL uses feed/item identity without client URL or title")
    finally:
        server.shutdown()
        thread.join()
