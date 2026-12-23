"""Browser check for the DrunkenSlug anchor jump, skipped without Playwright.

CI installs only ``requirements.txt`` and no browser, so this test skips there.
When Playwright and Chromium are available it serves the repository over
loopback, imports the real ES module in Chromium, and pins the update-jump
decision that keeps the reader on their release after Fetch new releases.
"""

import importlib.util
import threading
import unittest
from functools import lru_cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def _playwright_ready() -> bool:
    if importlib.util.find_spec("playwright") is None:
        return False
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            browser.close()
        return True
    except Exception:
        return False


class _QuietHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def do_GET(self):
        if self.path.split("?", 1)[0] == "/e2e.html":
            body = b"<!doctype html><html><body><main id='app'></main></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def log_message(self, _format, *_args):
        return


@unittest.skipUnless(_playwright_ready(), "Playwright with Chromium is not installed")
class DsBrowseAnchorE2ETests(unittest.TestCase):
    def test_anchor_update_jump_runs_in_chromium(self):
        from playwright.sync_api import sync_playwright

        handler = partial(_QuietHandler)
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            port = server.server_address[1]
            with sync_playwright() as pw:
                browser = pw.chromium.launch(headless=True)
                try:
                    page = browser.new_page()
                    page.goto(f"http://127.0.0.1:{port}/e2e.html", wait_until="load")
                    result = page.evaluate(
                        """async () => {
                            const mod = await import("/static/ui/core/ds-browse.js");
                            return mod.dsBrowseJump({
                                action: "update",
                                prevPage: 2,
                                target: 2,
                                anchorPage: 3,
                            });
                        }"""
                    )
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(result, {"page": 3, "action": "update-jump"})


if __name__ == "__main__":
    unittest.main()
