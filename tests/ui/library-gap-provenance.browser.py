"""Mocked browser coverage for Library gap provenance and legacy payloads."""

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


def stats_payload(kind="valid"):
    stats = {
        "total": 10,
        "has_metadata_count": 2,
        "missing_metadata_count": 8,
        "has_poster_count": 7,
        "missing_poster_count": 3,
        "has_subtitle_count": 4,
        "missing_subtitle_count": 6,
        "uncategorized_count": 0,
        "classification_needs_review_count": 0,
    }
    if kind == "valid":
        stats.update({
            "missing_metadata_actionable_count": 4,
            "missing_metadata_source_only_count": 3,
            "missing_metadata_unclassified_count": 1,
            "missing_poster_actionable_count": 1,
            "missing_poster_source_only_count": 2,
            "missing_poster_unclassified_count": 0,
        })
    elif kind == "zero":
        stats.update({
            "has_metadata_count": 10, "missing_metadata_count": 0,
            "has_poster_count": 10, "missing_poster_count": 0,
            "missing_metadata_actionable_count": 0,
            "missing_metadata_source_only_count": 0,
            "missing_metadata_unclassified_count": 0,
            "missing_poster_actionable_count": 0,
            "missing_poster_source_only_count": 0,
            "missing_poster_unclassified_count": 0,
        })
    elif kind == "partial":
        stats.update({
            "missing_metadata_actionable_count": 4,
            "missing_metadata_source_only_count": 3,
            # deliberately omit missing_metadata_unclassified_count
        })
    elif kind == "inconsistent":
        stats.update({
            "missing_metadata_actionable_count": 4,
            "missing_metadata_source_only_count": 3,
            "missing_metadata_unclassified_count": 2,
            "missing_poster_actionable_count": 1,
            "missing_poster_source_only_count": 2,
            "missing_poster_unclassified_count": 1,
        })
    elif kind == "oversized":
        stats.update({
            "missing_metadata_actionable_count": 9,
            "missing_metadata_source_only_count": 0,
            "missing_metadata_unclassified_count": 0,
            "missing_poster_actionable_count": 4,
            "missing_poster_source_only_count": 0,
            "missing_poster_unclassified_count": 0,
        })
    elif kind == "legacy":
        # Old payload keeps the metadata aggregate but omits the new splits and poster aggregate.
        stats.pop("missing_poster_count", None)
    # "legacy" deliberately returns only the original aggregate fields.
    return stats


with tempfile.TemporaryDirectory(prefix="library_gap_provenance_qa_") as data_dir:
    os.environ["TBH_DATA_DIR"] = os.path.abspath(data_dir)
    os.environ["TBH_NEWS_SCHEDULER"] = "0"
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
            page = browser.new_page(viewport={"width": 1440, "height": 950})
            errors, calls = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            scenario = {"name": "valid"}

            def handle(route):
                request = route.request
                parsed = urlparse(request.url)
                if parsed.path.startswith("/api/"):
                    calls.append((request.method, parsed.path))
                if parsed.path == "/api/bootstrap":
                    stats = stats_payload(scenario["name"])
                    route.fulfill(json={
                        "ok": True, "items": [{
                            "id": 51, "title": "Fixture Missing Detail", "file_name": "Fixture Missing Detail.mp4",
                            "content_category": "general_movie", "source_type": "local",
                            "has_metadata": False, "has_poster": False, "has_subtitle": False,
                        }], "marks": [], "playlists": [],
                        "total": stats["total"], "has_more": False, "stats": stats,
                        "task": {"running": False, "tasks": []},
                    })
                elif parsed.path == "/api/library-intelligence":
                    route.fulfill(json={"ok": True, "tags": [], "searches": [], "related": [], "genres": []})
                elif parsed.path == "/api/library-intelligence/deletions":
                    route.fulfill(json={"ok": True, "items": [], "deletions": [], "total": 0})
                elif parsed.path == "/api/intelligence/promo-ads":
                    route.fulfill(json={"ok": True, "items": [], "total_bytes": 0})
                elif parsed.path.startswith("/api/"):
                    route.fulfill(json={"ok": True, "items": [], "results": [], "tags": [], "watches": [], "tasks": []})
                elif parsed.hostname not in ("127.0.0.1", "localhost"):
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", handle)

            def open_stats(name):
                scenario["name"] = name
                page.goto(f"http://127.0.0.1:{server.server_port}/stats?qa={name}", wait_until="domcontentloaded")
                page.get_by_role("heading", name="Statistics", exact=True).wait_for(timeout=12000)

            open_stats("valid")
            metadata_line = page.locator('[data-gap-provenance="metadata"]')
            poster_line = page.locator('[data-gap-provenance="poster"]')
            page.wait_for_function("(() => { const text = document.querySelector('[data-gap-provenance=metadata]')?.textContent || ''; return text.startsWith('Actionable 4 ') && text.includes('Source-only 3') && text.includes('Needs classification 1'); })()")
            assert metadata_line.inner_text().startswith("Actionable 4 \u00b7 Source-only 3 \u00b7 Needs classification 1")
            assert poster_line.inner_text().startswith("Actionable 1 \u00b7 Source-only 2 \u00b7 Needs classification 0")
            assert "source-only or unclassified items may be included" in metadata_line.inner_text()
            coverage_values = page.locator(".tmh-coverage-list .v6-bar__value").all_inner_texts()
            assert "20% \u00b7 8 missing" in coverage_values
            assert "70% \u00b7 3 missing" in coverage_values

            page.get_by_role("button", name="Review all 8 missing metadata items in Library", exact=False).click()
            assert urlparse(page.url).path == "/library"
            assert page.get_by_label("Filter metadata").input_value() == "none"
            assert page.get_by_label("Filter cover").input_value() == "all"
            assert not any(method == "POST" and ("enrich" in path or "task" in path) for method, path in calls), calls

            open_stats("valid")
            page.get_by_role("button", name="Review all 3 missing cover items in Library", exact=False).click()
            assert urlparse(page.url).path == "/library"
            assert page.get_by_label("Filter metadata").input_value() == "all"
            assert page.get_by_label("Filter cover").input_value() == "missing"

            # A valid zero split is displayed as zero, not confused with missing keys.
            open_stats("zero")
            page.wait_for_function("document.querySelector('[data-gap-provenance=metadata]')?.textContent === 'Actionable 0 · Source-only 0 · Needs classification 0'")
            assert page.locator('[data-gap-provenance="metadata"]').inner_text() == "Actionable 0 \u00b7 Source-only 0 \u00b7 Needs classification 0"
            assert page.locator('[data-gap-provenance="poster"]').inner_text() == "Actionable 0 \u00b7 Source-only 0 \u00b7 Needs classification 0"

            # Legacy poster-count fallback remains; absent, partial, inconsistent and oversized splits fail closed.
            open_stats("legacy")
            page.wait_for_function("document.querySelector('[data-gap-provenance=metadata]')?.textContent === 'Provenance breakdown unavailable for this response.'")
            legacy_values = page.locator(".tmh-coverage-list .v6-bar__value").all_inner_texts()
            assert "20% \u00b7 8 missing" in legacy_values and "70% \u00b7 3 missing" in legacy_values
            assert page.locator('[data-gap-provenance="metadata"]').inner_text() == "Provenance breakdown unavailable for this response."
            assert page.locator('[data-gap-provenance="poster"]').inner_text() == "Provenance breakdown unavailable for this response."
            for name in ("partial", "inconsistent", "oversized"):
                open_stats(name)
                assert page.locator('[data-gap-provenance="metadata"]').inner_text() == "Provenance breakdown unavailable for this response."
                assert page.locator('[data-gap-provenance="poster"]').inner_text() == "Provenance breakdown unavailable for this response."

            scenario["name"] = "valid"
            page.goto(f"http://127.0.0.1:{server.server_port}/intelligence?qa=valid", wait_until="domcontentloaded")
            command = page.locator(".tmh-command__stat").filter(has_text="Missing metadata")
            command.wait_for(timeout=12000)
            command_text = command.inner_text()
            assert "8" in command_text
            assert "Actionable 4 · Source-only 3 · Needs classification 1" in command_text

            scenario["name"] = "legacy"
            page.goto(f"http://127.0.0.1:{server.server_port}/intelligence?qa=legacy", wait_until="domcontentloaded")
            command = page.locator(".tmh-command__stat").filter(has_text="Missing metadata")
            command.wait_for(timeout=12000)
            assert "Provider-actionable split unavailable" in command.inner_text()
            assert "8" in command.inner_text()

            assert not [path for _, path in calls if "provider" in path or "indexer" in path], calls
            assert not errors, errors
            print("PASS: valid/zero/legacy/partial/inconsistent/oversized splits; aggregate and poster fallback; Intelligence copy; no provider-health calls")
            browser.close()
    finally:
        server.shutdown()
        thread.join()
