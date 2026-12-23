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


FNS_404_GUID = "019647c471748767e64a634d0b8e6c0261eedd6b"
FNS_200_GUID = "203ced8a7c9cfb2f29a915171536c1f827e2382d"


@unittest.skipUnless(_playwright_ready(), "Playwright with Chromium is not installed")
class DsDetailCoverE2ETests(unittest.TestCase):
    def test_sibling_cover_note_and_upload_fold_helpers_run_in_chromium(self):
        from playwright.sync_api import sync_playwright

        sibling_url = f"https://drunkenslug.com/covers/sample/{FNS_200_GUID}_thumb.jpg"
        own_url = f"https://drunkenslug.com/covers/sample/{FNS_404_GUID}_thumb.jpg"
        script = """
            async () => {
                const mod = await import("/static/ui/core/ds-browse.js");
                const sibling = {
                    id: "drunkenslug:__GUID200__",
                    nzb_item_id: "__GUID200__",
                    title: "FNS.288.1080p",
                    published: "2026-12-22T19:19:02+00:00",
                    size_bytes: 119151,
                    grabs: 4,
                    cover_url: "__SIBLING_URL__",
                    poster_url: "__SIBLING_URL__",
                    cover_status: "cached",
                };
                return {
                    seed: mod.dsSiblingDetailItem(sibling),
                    coverLabel: mod.dsSiblingCoverLabel(sibling.cover_status),
                    uploadCount: mod.dsUploadCount([sibling], 1),
                    empty: mod.dsCoverPlan({
                        nzb_item_id: "__GUID404__",
                        cover_url: "__OWN_URL__",
                        poster_missing: true,
                        poster: {
                            url: "__OWN_URL__",
                            source: "drunkenslug",
                            status: "missing",
                        },
                    }),
                    borrowed: mod.dsCoverPlan({
                        nzb_item_id: "__GUID404__",
                        cover_url: "__OWN_URL__",
                        fallback_cover_url: "__SIBLING_URL__",
                        poster_missing: true,
                        poster: {
                            url: "__SIBLING_URL__",
                            source: "drunkenslug-sibling",
                            status: "found",
                        },
                    }),
                };
            }
        """
        script = (
            script.replace("__GUID200__", FNS_200_GUID)
            .replace("__GUID404__", FNS_404_GUID)
            .replace("__SIBLING_URL__", sibling_url)
            .replace("__OWN_URL__", own_url)
        )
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
                    result = page.evaluate(script)
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)
        self.assertEqual(result["seed"]["nzb_item_id"], FNS_200_GUID)
        self.assertEqual(result["seed"]["date"], "2026-12-22T19:19:02+00:00")
        self.assertEqual(result["seed"]["source_kind"], "drunkenslug")
        self.assertEqual(result["coverLabel"], "Cover cached")
        self.assertEqual(result["uploadCount"], 2)
        self.assertEqual(result["empty"]["url"], "")
        self.assertEqual(result["empty"]["note"], "No thumbnail on DrunkenSlug.")
        self.assertEqual(result["borrowed"]["url"], sibling_url)
        self.assertEqual(result["borrowed"]["note"], "Cover from a matching upload.")


if __name__ == "__main__":
    unittest.main()
