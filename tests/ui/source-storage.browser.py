"""Isolated source-storage dashboard interaction checks; all actions are mocked."""

from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import os
import threading

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.path != "/":
            return super().do_GET()
        html = b'''<!doctype html><html><head><link rel="stylesheet" href="/static/ui/styles/source-storage.css"></head>
<body style="background:#071526;color:white"><main id="host"></main>
<script type="module">
import { createSourceStorageDashboard } from '/static/ui/views/source-storage.js';
window.mock = { calls: 0, confirm: false, failLoad: false, failDelete: false, expired: 2 };
const dashboard = createSourceStorageDashboard({
  loadSummary: async () => { if (mock.failLoad) throw Error('offline'); return {
    ok: true, total_sources: mock.expired ? mock.expired + 3 : 0, recent_sources: mock.expired ? 3 : 0, expired_sources: mock.expired,
    database_size_bytes: 1048576, oldest_observed_at: '2026-01-01T00:00:00',
    newest_observed_at: '2026-12-01T00:00:00', providers: mock.expired ? [{provider:'Fixture provider',total:5,expired:2}] : [] }; },
  confirmDelete: async () => mock.confirm,
  deleteExpired: async () => { mock.calls++; if (mock.failDelete) throw Error('failed'); const deleted=mock.expired; mock.expired=0; return {ok:true,deleted}; },
});
document.querySelector('#host').append(dashboard.element); window.dashboard=dashboard; dashboard.load();
</script></body></html>'''
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html)))
        self.end_headers()
        self.wfile.write(html)


server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
thread = threading.Thread(target=server.serve_forever, daemon=True)
thread.start()
try:
    with sync_playwright() as playwright:
        options = {"headless": True, "args": ["--no-sandbox"]}
        if os.environ.get("TMH_QA_CHROMIUM"):
            options["executable_path"] = os.environ["TMH_QA_CHROMIUM"]
        browser = playwright.chromium.launch(**options)
        for width in (1440, 1280):
            page = browser.new_page(viewport={"width": width, "height": 900})
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(f"http://127.0.0.1:{server.server_port}/")
            page.get_by_text("Storage summary updated.").wait_for()
            assert page.get_by_text("Fixture provider").count() == 1
            assert page.get_by_text("1.0 MiB").count() == 1
            assert page.evaluate("mock.calls") == 0
            delete = page.get_by_role("button", name="Delete records older than 90 days")
            delete.click()
            assert page.evaluate("mock.calls") == 0
            page.evaluate("mock.confirm = true; mock.failDelete = true")
            delete.click()
            page.get_by_text("Cleanup stopped or failed.", exact=False).wait_for()
            assert page.evaluate("mock.calls") == 1
            page.evaluate("mock.failDelete = false")
            delete.click()
            page.get_by_text("Deleted 2 source record(s). Storage summary updated.").wait_for()
            assert delete.is_disabled()
            page.get_by_text("No source records are stored yet.").wait_for()
            page.evaluate("mock.failLoad = true")
            page.get_by_role("button", name="Refresh summary").click()
            page.get_by_text("Could not load storage summary.", exact=False).wait_for()
            assert delete.is_disabled()
            assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
            assert not errors, errors
            page.close()
        browser.close()
        print("PASS: dashboard populated, empty, confirm/cancel, cleanup failure, success, stale summary; 1440/1280")
finally:
    server.shutdown()
    thread.join()
