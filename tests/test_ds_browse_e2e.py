"""Browser checks for the DrunkenSlug Browse tab, skipped without Playwright.

The main test job installs only ``requirements.txt`` and no browser, so these
checks skip there; the separate browser job installs Playwright and Chromium.
When Playwright and Chromium are available the tests serve the repository over
loopback, import the real ES module in Chromium, and pin the update-jump
decision that keeps the reader on their release after Fetch new releases.

The second check boots the real GUI shell from ``templates/home_v6.html`` with
the Bootstrap/Discovery API mocked at the browser route layer. It opens the
DrunkenSlug detail sheet, verifies focus stays inside the dialog, opens a
nested sheet from the uploads fold, and checks the repaint after a cover retry.

The third check boots the Settings view against a mocked cover health payload.
It starts the sweep with the keyboard, observes the disabled button and the
polite live-region progress, reads the final summary, stops a second sweep from
the keyboard, and checks that a batch click sends only its batch limit.
"""

import base64
import importlib.util
import json
import re
import threading
import unittest
import urllib.parse
from functools import lru_cache, partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def _gui_shell_html() -> str:
    """Render the real GUI shell without a Flask request context."""
    text = (ROOT / "templates" / "home_v6.html").read_text(encoding="utf-8")
    text = re.sub(
        r"\{\{\s*url_for\('[^']+',\s*filename='([^']+)'\)\s*\}\}",
        r"/static/\1",
        text,
    )
    text = text.replace("{{ asset_version }}", "e2e")
    text = text.replace("{{ app_version }}", "v1.11")
    if "{{" in text or "{%" in text:
        raise AssertionError("Unrendered Jinja expression left in the E2E shell")
    return text


# A valid 1x1 PNG so the proxied detail poster loads without a real network.
_PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk"
    "+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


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

    def _write_html(self, body: bytes):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/e2e.html":
            self._write_html(b"<!doctype html><html><body><main id='app'></main></body></html>")
            return
        # Every non-static path is a GUI view route: serve the same shell so
        # the client router can resolve /discover/drunkenslug.
        if not path.startswith("/static/"):
            self._write_html(_gui_shell_html().encode("utf-8"))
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


def _ds_cover_url(guid: str) -> str:
    return f"https://drunkenslug.com/covers/sample/{guid}_thumb.jpg"


def _ds_sibling_row() -> dict:
    own = _ds_cover_url(FNS_200_GUID)
    return {
        "id": f"drunkenslug:{FNS_200_GUID}",
        "nzb_item_id": FNS_200_GUID,
        "title": "FNS.288.1080p",
        "published": "2026-12-22T19:19:02+00:00",
        "date": "2026-12-22T19:19:02+00:00",
        "size_bytes": 119151,
        "category": "XXX",
        "grabs": 4,
        "release_url": f"https://drunkenslug.com/get/{FNS_200_GUID}",
        "cover_url": own,
        "poster_url": own,
        "cover_status": "cached",
        "poster": {"url": own, "source": "drunkenslug", "status": "found"},
    }


def _ds_missing_row() -> dict:
    own = _ds_cover_url(FNS_404_GUID)
    sibling = _ds_sibling_row()
    return {
        "id": f"drunkenslug:{FNS_404_GUID}",
        "nzb_item_id": FNS_404_GUID,
        "title": "FNS-288",
        "published": "2026-12-22T19:19:02+00:00",
        "date": "2026-12-22T19:19:02+00:00",
        "size_bytes": 117000,
        "category": "XXX",
        "grabs": 2,
        "release_url": f"https://drunkenslug.com/get/{FNS_404_GUID}",
        "cover_url": own,
        "poster_url": own,
        "cover_status": "missing",
        "poster_missing": True,
        "poster": {"url": sibling["cover_url"], "source": "drunkenslug-sibling", "status": "found"},
        "fallback_cover_url": sibling["cover_url"],
        "upload_sibling_count": 1,
        "upload_siblings": [sibling],
    }


def _ds_sources_payload(guid: str) -> dict:
    if guid == FNS_200_GUID:
        item = dict(_ds_sibling_row())
        item["upload_sibling_count"] = 0
        item["upload_siblings"] = []
    else:
        item = _ds_missing_row()
    return {
        "ok": True,
        "configured": True,
        "cache": {"checked": True, "cached": guid == FNS_200_GUID},
        "download": None,
        "play_url": "",
        "auto_add": {"note": ""},
        "item": item,
    }


def _ds_retry_payload() -> dict:
    own = _ds_cover_url(FNS_404_GUID)
    item = _ds_missing_row()
    item.update({
        "cover_status": "cached",
        "poster_missing": False,
        "fallback_cover_url": "",
        "poster": {"url": own, "source": "drunkenslug", "status": "found"},
        "upload_sibling_count": 0,
        "upload_siblings": [],
    })
    return {"ok": True, "cached": True, "item": item}


@unittest.skipUnless(_playwright_ready(), "Playwright with Chromium is not installed")
class DsGuiSheetE2ETests(unittest.TestCase):
    """Open the DrunkenSlug detail sheet in the real GUI shell."""

    def test_focus_nested_uploads_and_cover_retry_in_the_real_gui(self):
        from playwright.sync_api import sync_playwright

        calls = []
        unexpected = []

        def handle(route):
            request = route.request
            path = urllib.parse.urlparse(request.url).path
            calls.append((request.method, path))
            if path == "/api/discover/poster-proxy":
                route.fulfill(status=200, content_type="image/png", body=_PNG_1X1)
                return
            payload = None
            if path == "/api/bootstrap":
                payload = {
                    "items": [], "total": 0, "has_more": False,
                    "marks": [], "playlists": [], "stats": {}, "env": {},
                }
            elif path == "/api/trakt/status":
                payload = {"configured": False, "connected": False, "username": ""}
            elif path == "/api/discovery/drunkenslug/status":
                payload = {
                    "configured": True,
                    "key_length": 32,
                    "server": "api.drunkenslug.com",
                    "version": "1.0",
                    "xxx_categories": True,
                    "limit": 100,
                }
            elif path == "/api/discovery/drunkenslug/browse":
                # The saved grid row carries the cover plan but not the sibling
                # list: the uploads fold appears only after the sources call, so
                # the test can wait for the repaint deterministically.
                missing = _ds_missing_row()
                missing.pop("upload_siblings", None)
                missing["upload_sibling_count"] = 0
                payload = {
                    "ok": True,
                    "items": [missing, _ds_sibling_row()],
                    "total": 2,
                    "covered_pages": 1,
                    "scope_has_more": False,
                    "has_more": False,
                    "next_page": 0,
                    "from_cache": True,
                    "configured": True,
                    "added": 0,
                    "added_ids": [],
                    "last_fetched": "2026-12-22T19:20:00+00:00",
                    "page_fetched_at": "2026-12-22T19:20:00+00:00",
                }
            elif path == "/api/adult/drunkenslug/sources":
                query = urllib.parse.parse_qs(urllib.parse.urlparse(request.url).query)
                payload = _ds_sources_payload((query.get("guid") or [""])[0])
            elif path == "/api/adult/drunkenslug/cover/retry":
                payload = _ds_retry_payload()
            if payload is None:
                unexpected.append((request.method, path))
                route.fulfill(
                    status=404,
                    content_type="application/json",
                    body=b'{"ok": false, "error": "unexpected API call"}',
                )
                return
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(payload).encode("utf-8"),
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
                    page.set_default_timeout(15000)
                    page.add_init_script("localStorage.setItem('tbh_adult_v2_gate', '1');")
                    page.route("**/api/**", handle)
                    page.goto(
                        f"http://127.0.0.1:{port}/discover/drunkenslug",
                        wait_until="domcontentloaded",
                    )
                    page.locator(
                        "nav[aria-label='DrunkenSlug sub-channels'] button",
                        has_text="New Release DSG",
                    ).first.click()
                    page.wait_for_selector(".v6-grid--discovery .v6-card")

                    # The grid stays a monogram tile and only marks the card
                    # whose cover is borrowed from the matching upload.
                    notes = page.locator(".v6-grid--discovery .v6-ds-card-note")
                    self.assertEqual(notes.count(), 1)
                    self.assertEqual(
                        notes.first.inner_text().strip(), "Cover from another upload"
                    )

                    card = page.locator(
                        ".v6-grid--discovery .v6-card", has_text="FNS-288"
                    ).first
                    card.click()
                    page.wait_for_selector(".v6-modal")
                    self.assertTrue(page.evaluate(
                        """() => {
                            const active = document.activeElement;
                            return Boolean(
                                active
                                && active.closest(".v6-modal")
                                && active.getAttribute("aria-label") === "Close dialog"
                            );
                        }"""
                    ))

                    modal = page.locator(".v6-modal")
                    modal.locator(".v6-ds-uploads").wait_for(state="visible")
                    cover_note = modal.locator(".v6-ds-cover-note")
                    self.assertEqual(
                        cover_note.inner_text().strip(), "Cover from a matching upload."
                    )
                    self.assertIsNone(cover_note.get_attribute("hidden"))
                    self.assertIn(
                        FNS_200_GUID,
                        modal.locator(".v6-detail__poster img").first.get_attribute("src"),
                    )
                    modal.get_by_role("button", name="Try cover again", exact=True).wait_for()

                    modal.locator(".v6-ds-uploads summary").click()
                    sibling_row = modal.locator(".v6-ds-uploads__row--open").first
                    self.assertIn("FNS.288.1080p", sibling_row.inner_text())
                    with page.expect_response(
                        lambda response: "/api/adult/drunkenslug/sources" in response.url
                        and FNS_200_GUID in response.url
                    ):
                        sibling_row.click()
                    page.wait_for_function(
                        "document.querySelectorAll('.v6-modal-backdrop').length === 2"
                    )
                    top = page.locator(".v6-modal").last
                    self.assertTrue(page.evaluate(
                        """() => {
                            const modals = document.querySelectorAll(".v6-modal");
                            const top = modals[modals.length - 1];
                            return Boolean(
                                top
                                && top.contains(document.activeElement)
                                && top.getAttribute("aria-label") === "FNS.288.1080p"
                            );
                        }"""
                    ))

                    # Escape closes only the top sheet and returns focus to the
                    # sibling row that opened it.
                    page.keyboard.press("Escape")
                    page.wait_for_function(
                        "document.querySelectorAll('.v6-modal-backdrop').length === 1"
                    )
                    self.assertTrue(page.evaluate(
                        """() => {
                            const active = document.activeElement;
                            return Boolean(
                                active
                                && active.classList.contains("v6-ds-uploads__row--open")
                                && active.textContent.includes("FNS.288.1080p")
                            );
                        }"""
                    ))

                    # Escape again closes the release sheet and restores focus to
                    # the grid Detail button.
                    page.keyboard.press("Escape")
                    page.wait_for_function(
                        "document.querySelectorAll('.v6-modal-backdrop').length === 0"
                    )
                    self.assertTrue(page.evaluate(
                        """() => {
                            const active = document.activeElement;
                            const card = active && active.closest(".v6-card");
                            return Boolean(
                                active
                                && active.tagName === "BUTTON"
                                && active.textContent.trim() === "Detail"
                                && card
                                && card.textContent.includes("FNS-288")
                            );
                        }"""
                    ))

                    # Retrying the own sample repaints the open sheet: the note
                    # disappears, the own poster loads, and the retry button goes.
                    card.get_by_role("button", name="Detail", exact=True).click()
                    page.wait_for_selector(".v6-modal")
                    modal = page.locator(".v6-modal")
                    modal.locator(".v6-ds-uploads").wait_for(state="visible")
                    modal.get_by_role("button", name="Try cover again", exact=True).click()
                    page.wait_for_function(
                        """(guid) => {
                            const note = document.querySelector(".v6-modal .v6-ds-cover-note");
                            const img = document.querySelector(".v6-modal .v6-detail__poster img");
                            const retry = [...document.querySelectorAll(".v6-modal button")]
                                .find((btn) => btn.textContent.trim() === "Try cover again");
                            return Boolean(
                                note && note.hidden
                                && img && img.src.includes(guid)
                                && !retry
                            );
                        }""",
                        arg=FNS_404_GUID,
                    )
                    # The repaint must not drop focus to the page body; Escape
                    # only reaches the sheet while focus stays inside it.
                    self.assertTrue(page.evaluate(
                        """() => {
                            const active = document.activeElement;
                            return Boolean(active && active.closest(".v6-modal"));
                        }"""
                    ))
                    page.keyboard.press("Escape")
                    page.wait_for_function(
                        "document.querySelectorAll('.v6-modal-backdrop').length === 0"
                    )
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.assertEqual(unexpected, [])
        paths = {path for _method, path in calls}
        for path in (
            "/api/bootstrap",
            "/api/trakt/status",
            "/api/discovery/drunkenslug/status",
            "/api/discovery/drunkenslug/browse",
            "/api/adult/drunkenslug/sources",
            "/api/adult/drunkenslug/cover/retry",
            "/api/discover/poster-proxy",
        ):
            self.assertIn(path, paths)
        self.assertIn(("POST", "/api/adult/drunkenslug/cover/retry"), calls)


@unittest.skipUnless(_playwright_ready(), "Playwright with Chromium is not installed")
class DsSettingsSweepE2ETests(unittest.TestCase):
    """Run the Settings cover sweep flow in the real GUI shell."""

    def test_cover_sweep_start_progress_summary_and_stop_in_the_real_gui(self):
        from playwright.sync_api import sync_playwright

        calls = []
        posted_bodies = []
        unexpected = []
        mock = {"runs": 0, "health_calls": {}}

        def sweep_state(**overrides):
            state = {
                "running": False,
                "stop_requested": False,
                "total": 2,
                "done": 0,
                "cached": 0,
                "missing": 0,
                "failed": 0,
                "batch": 0,
                "remaining": 0,
                "started_at": "2026-12-23T09:00:00+00:00",
                "finished_at": "",
                "error": "",
            }
            state.update(overrides)
            return state

        def health_payload(cached, missing, sweep, *, unchecked=None, not_found=None):
            if unchecked is None:
                unchecked = missing
            if not_found is None:
                not_found = max(0, missing - unchecked)
            return {
                "ok": True,
                "library": {"found": 0, "pending": 0, "missing": 0},
                "items": [],
                "proxy": {"hits": 0, "fetches": 0, "errors": 0, "hosts": {}},
                "drunkenslug": {
                    "rows": 2,
                    "cached": cached,
                    "missing": missing,
                    "unchecked": unchecked,
                    "not_found": not_found,
                    "batch_size": 25,
                    "sweep": sweep,
                },
                "retry_endpoint": "/api/media/<id>/poster/retry",
            }

        def take_health_call(run):
            n = mock["health_calls"].get(run, 0)
            mock["health_calls"][run] = n + 1
            return n

        def handle(route):
            request = route.request
            path = urllib.parse.urlparse(request.url).path
            calls.append((request.method, path))
            payload = None
            if path == "/api/bootstrap":
                payload = {
                    "items": [], "total": 0, "has_more": False,
                    "marks": [], "playlists": [], "stats": {}, "env": {},
                }
            elif path == "/api/trakt/status":
                payload = {"configured": False, "connected": False, "username": ""}
            elif path == "/api/settings":
                payload = {
                    "settings": {},
                    "default_paths": {},
                    "detected_players": [],
                    "env": {},
                    "subtitle_preferences": {},
                    "default_download_path": "",
                }
            elif path == "/api/discovery/cover/health":
                run = mock["runs"]
                if run == 0:
                    payload = health_payload(
                        0, 2, sweep_state(total=0), unchecked=1, not_found=1,
                    )
                elif run == 1:
                    # Keep the running state visible across two polls so a slow
                    # CI runner cannot miss the intermediate progress line
                    # between the start snapshot and the final summary.
                    if take_health_call(1) < 2:
                        payload = health_payload(
                            0, 2, sweep_state(
                                running=True, done=1, cached=1, missing=0,
                            ),
                            unchecked=1, not_found=1,
                        )
                    else:
                        payload = health_payload(
                            1, 1, sweep_state(
                                done=2, cached=1, missing=1,
                                finished_at="2026-12-23T09:00:03+00:00",
                            ),
                            unchecked=0, not_found=1,
                        )
                elif run == 2:
                    if take_health_call(2) == 0:
                        payload = health_payload(
                            0, 2, sweep_state(
                                running=True, stop_requested=True,
                                done=1, cached=1, missing=0,
                            ),
                            unchecked=1, not_found=1,
                        )
                    else:
                        payload = health_payload(
                            1, 1, sweep_state(
                                done=1, cached=1, missing=0,
                                finished_at="2026-12-23T09:00:06+00:00",
                                error="The cover sweep was stopped.",
                            ),
                            unchecked=0, not_found=1,
                        )
                else:
                    payload = health_payload(
                        1, 1, sweep_state(
                            total=1, done=1, cached=0, missing=1,
                            batch=1, remaining=0,
                            finished_at="2026-12-23T09:00:09+00:00",
                        ),
                        unchecked=0, not_found=1,
                    )
            elif path == "/api/adult/drunkenslug/cover/retry-all":
                mock["runs"] += 1
                raw_body = request.post_data
                body = json.loads(raw_body) if raw_body else {}
                if body:
                    posted_bodies.append(body)
                batch = int(body.get("limit") or 0)
                total = 1 if batch else 2
                payload = {
                    "ok": True,
                    "started": True,
                    "total": total,
                    "sweep": sweep_state(
                        running=True, total=total,
                        batch=total if batch else 0, remaining=0,
                    ),
                }
            elif path == "/api/adult/drunkenslug/cover/retry-all/stop":
                payload = {
                    "ok": True,
                    "stopped": True,
                    "sweep": sweep_state(running=True, stop_requested=True),
                }
            if payload is None:
                unexpected.append((request.method, path))
                route.fulfill(
                    status=404,
                    content_type="application/json",
                    body=b'{"ok": false, "error": "unexpected API call"}',
                )
                return
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(payload).encode("utf-8"),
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
                    page.set_default_timeout(15000)
                    page.add_init_script("localStorage.setItem('tbh_adult_v2_gate', '1');")
                    page.route("**/api/**", handle)
                    page.goto(
                        f"http://127.0.0.1:{port}/settings",
                        wait_until="domcontentloaded",
                    )
                    page.locator(
                        ".tmh-settings-nav button[data-section='diagnostics']"
                    ).click()
                    panel = page.locator("fieldset.v6-panel").filter(
                        has=page.locator("legend", has_text="Cover health")
                    )
                    panel.wait_for()
                    panel.get_by_role("button", name="Check", exact=True).click()
                    panel.get_by_text(
                        "DrunkenSlug: 0 of 2 cached, 2 missing (1 unchecked, 1 not found)"
                    ).wait_for()
                    # The sweep line is a polite live region and starts empty.
                    sweep_note = panel.locator(".v6-ds-cover-sweep")
                    self.assertEqual(sweep_note.get_attribute("role"), "status")
                    self.assertEqual(sweep_note.get_attribute("aria-live"), "polite")
                    self.assertEqual(sweep_note.get_attribute("aria-atomic"), "true")
                    self.assertEqual(sweep_note.inner_text().strip(), "")

                    # Starting the sweep with the keyboard disables the start
                    # button and shows Stop sweep before the first health poll.
                    retry_all = panel.get_by_role(
                        "button", name="Try all missing covers", exact=True
                    )
                    retry_all.focus()
                    page.keyboard.press("Enter")
                    retrying = panel.get_by_role(
                        "button", name="Retrying...", exact=True
                    )
                    retrying.wait_for()
                    self.assertTrue(retrying.is_disabled())
                    panel.get_by_role(
                        "button", name="Stop sweep", exact=True
                    ).wait_for()
                    panel.get_by_text(
                        "Retrying covers: 1 of 2 checked."
                    ).wait_for()
                    sweep_note = panel.locator(".v6-ds-cover-sweep")
                    self.assertEqual(sweep_note.get_attribute("aria-live"), "polite")
                    self.assertEqual(
                        sweep_note.inner_text().strip(),
                        "Retrying covers: 1 of 2 checked.",
                    )
                    panel.get_by_text(
                        "Last cover retry: 2 checked \u00b7 1 cached \u00b7 1 still missing."
                    ).wait_for()
                    self.assertEqual(
                        panel.get_by_role(
                            "button", name="Stop sweep", exact=True
                        ).count(),
                        0,
                    )
                    batch_button = panel.get_by_role(
                        "button", name="Retry next 1", exact=True
                    )
                    batch_button.wait_for()
                    self.assertFalse(batch_button.is_disabled())

                    # A second sweep can be stopped from the keyboard; the
                    # state becomes Stopping and the summary keeps the note.
                    panel.get_by_role(
                        "button", name="Try all missing covers", exact=True
                    ).click()
                    stop_button = panel.get_by_role(
                        "button", name="Stop sweep", exact=True
                    )
                    stop_button.focus()
                    page.keyboard.press("Space")
                    stopping = panel.get_by_role(
                        "button", name="Stopping...", exact=True
                    )
                    stopping.wait_for()
                    self.assertTrue(stopping.is_disabled())
                    panel.get_by_text("Stopping cover retry:").wait_for()
                    panel.get_by_text(
                        "The cover sweep was stopped."
                    ).wait_for()

                    # A batch click retries only the highest-priority covers
                    # and reports its own summary.
                    panel.get_by_role(
                        "button", name="Retry next 1", exact=True
                    ).click()
                    panel.get_by_text(
                        "Last cover batch: 1 checked \u00b7 0 cached \u00b7 1 still missing."
                    ).wait_for()
                finally:
                    browser.close()
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=5)

        self.assertEqual(unexpected, [])
        self.assertEqual(posted_bodies, [{"limit": 25}])
        paths = {path for _method, path in calls}
        for path in (
            "/api/bootstrap",
            "/api/trakt/status",
            "/api/settings",
            "/api/discovery/cover/health",
            "/api/adult/drunkenslug/cover/retry-all",
            "/api/adult/drunkenslug/cover/retry-all/stop",
        ):
            self.assertIn(path, paths)
        self.assertIn(("POST", "/api/adult/drunkenslug/cover/retry-all"), calls)
        self.assertIn(("POST", "/api/adult/drunkenslug/cover/retry-all/stop"), calls)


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
