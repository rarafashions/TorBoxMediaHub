"""Mocked browser QA for the exact media-to-catalog detail read path."""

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


def catalog_payload(kind):
    metadata = {
        "status": "missing", "fields": [],
        "missing_fields": ["title", "release_date", "year", "runtime", "studio", "director", "actresses", "genres", "rating"],
        "total_observations": 0, "truncated": False,
    }
    assets = {
        "items": [], "total": 0,
        "counts": {state: 0 for state in ("candidate", "found", "missing", "invalid_url", "invalid_image", "unreachable", "load_error", "unsupported")},
        "truncated": False,
    }
    if kind == "single_source":
        metadata = {
            "status": "single_source", "total_observations": 3, "truncated": False,
            "missing_fields": ["release_date", "year", "runtime", "director", "actresses", "genres", "rating"],
            "fields": [{
                "field_key": "title", "status": "single_source", "truncated": False,
                "values": [{
                    "value": "Canonical JAV title", "provider_keys": ["jav_catalog", "drunkenslug"],
                    "observation_count": 3, "first_observed_at": "2026-12-30T10:00:00Z", "last_observed_at": "2027-01-02T11:00:00Z",
                }],
            }, {"field_key": "studio", "status": "missing", "truncated": False, "values": []}],
        }
        assets["total"] = 8
        assets["counts"].update({"candidate": 1, "found": 1, "missing": 1, "invalid_url": 1, "invalid_image": 1, "unreachable": 1, "load_error": 1, "unsupported": 1})
        assets["truncated"] = True
        assets["items"] = [{
            "asset_kind": "poster", "provider_key": "jav_catalog", "state": "found",
            "mime_type": "image/jpeg", "byte_size": 12345, "verified_at": "2027-01-02T11:00:00Z",
            "updated_at": "2027-01-02T11:00:00Z", "has_local_file": True,
            "path": "PRIVATE-PATH-MUST-NOT-RENDER", "content_hash": "PRIVATE-HASH-MUST-NOT-RENDER", "url": "https://private.invalid/secret",
        }]
    elif kind == "conflict":
        metadata = {
            "status": "conflict", "total_observations": 4, "truncated": True,
            "missing_fields": ["release_date", "year", "runtime", "studio", "director", "actresses", "genres", "rating"],
            "fields": [{
                "field_key": "title", "status": "conflict", "truncated": True,
                "values": [
                    {"value": "Title A", "provider_keys": ["jav_catalog"], "observation_count": 2, "first_observed_at": "2026-11-01", "last_observed_at": "2026-11-02"},
                    {"value": "Title B", "provider_keys": ["drunkenslug"], "observation_count": 2, "first_observed_at": "2026-12-01", "last_observed_at": "2026-12-02"},
                ],
            }],
        }
    return {"ok": True, "item": {"metadata": metadata, "assets": assets}}


with tempfile.TemporaryDirectory(prefix="catalog_provenance_ui_qa_") as data_dir:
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
            valid_refs = [{
                "catalog_item_id": 42, "namespace": "jav_code", "value": "ABCD-123",
                "match_method": "exact_canonical_jav_code",
            }]
            scenario = {"refs": valid_refs, "catalog": "empty", "media_status": 200, "catalog_status": 200, "catalog_network_error": False}
            media_item = {
                "id": 7, "title": "ABCD-123", "file_name": "ABCD-123.mp4", "source_type": "local",
                "content_category": "jav", "code_id": "ABCD-123", "updated_at": "2027-01-02T00:00:00Z",
                "genres": [], "is_watched": False, "has_metadata": False, "has_poster": False,
            }

            def handle(route):
                request = route.request
                parsed = urlparse(request.url)
                if parsed.path.startswith("/api/"):
                    calls.append((request.method, parsed.path))
                if parsed.path == "/api/bootstrap":
                    route.fulfill(json={
                        "ok": True, "items": [media_item], "marks": [], "playlists": [],
                        "total": 1, "has_more": False,
                        "stats": {"total": 1, "has_metadata_count": 0, "missing_metadata_count": 1, "has_poster_count": 0, "missing_poster_count": 1},
                    })
                elif parsed.path == "/api/media/7":
                    body = {"ok": True, "item": {**media_item}}
                    if scenario["refs"] is not None:
                        body["item"]["catalog_refs"] = scenario["refs"]
                    route.fulfill(status=scenario["media_status"], json=body)
                elif parsed.path == "/api/catalog/items/42":
                    if scenario["catalog_network_error"]:
                        route.abort()
                    elif scenario["catalog"] == "legacy":
                        route.fulfill(json={"ok": True, "item": {"id": 42}})
                    else:
                        route.fulfill(status=scenario["catalog_status"], json=catalog_payload(scenario["catalog"]))
                elif parsed.path == "/api/library-intelligence":
                    route.fulfill(json={"ok": True, "tags": [], "searches": [], "related": [], "genres": []})
                elif parsed.path == "/api/library-intelligence/deletions":
                    route.fulfill(json={"ok": True, "items": [], "deletions": [], "total": 0})
                elif parsed.path.startswith("/api/"):
                    route.fulfill(json={"ok": True, "items": [], "results": [], "tags": [], "watches": [], "tasks": []})
                elif parsed.hostname not in ("127.0.0.1", "localhost"):
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", handle)

            def open_detail(refs, catalog="empty", media_status=200, catalog_status=200, catalog_network_error=False):
                calls.clear()
                scenario.update({"refs": refs, "catalog": catalog, "media_status": media_status, "catalog_status": catalog_status, "catalog_network_error": catalog_network_error})
                page.goto(f"http://127.0.0.1:{server.server_port}/library?case={catalog}-{len(calls)}", wait_until="domcontentloaded")
                card = page.locator(".v6-card").filter(has_text="ABCD-123").first
                card.wait_for(timeout=10000)
                card.click()
                page.get_by_role("dialog").wait_for(timeout=10000)
                return page.get_by_role("dialog")

            def open_catalog_tab(dialog):
                dialog.get_by_role("tab", name="Catalog data").click()
                return dialog

            dialog = open_catalog_tab(open_detail(valid_refs, "empty"))
            dialog.get_by_text("No local observations/assets recorded.").wait_for(timeout=10000)
            assert calls.count(("GET", "/api/media/7")) == 1
            assert calls.count(("GET", "/api/catalog/items/42")) == 1

            dialog = open_catalog_tab(open_detail(valid_refs, "single_source"))
            dialog.get_by_text("Metadata · Single stored value · 3 observations").wait_for(timeout=10000)
            assert "jav_catalog, drunkenslug" in dialog.inner_text()
            assert "Local file" in dialog.inner_text() and "Available" in dialog.inner_text()
            assert "Showing 1 of 8 asset records." in dialog.inner_text()
            for state in ("candidate", "found", "missing", "invalid url", "invalid image", "unreachable", "load error", "unsupported"):
                assert state in dialog.inner_text()
            assert "PRIVATE-PATH-MUST-NOT-RENDER" not in dialog.inner_text()
            assert "PRIVATE-HASH-MUST-NOT-RENDER" not in dialog.inner_text()
            assert "private.invalid" not in dialog.inner_text()
            assert dialog.get_by_role("button", name="Play in browser").count() == 1

            dialog = open_catalog_tab(open_detail(valid_refs, "conflict"))
            dialog.get_by_text("Metadata · Conflicting stored values · 4 observations").wait_for(timeout=10000)
            assert "Title A" in dialog.inner_text() and "Title B" in dialog.inner_text()
            assert "More stored values exist than are shown here." in dialog.inner_text()

            # Empty, multiple, malformed and non-JAV references never trigger a catalog GET.
            for refs, category in (([], "jav"), ([scenario["refs"][0], scenario["refs"][0]], "jav"), ([{"catalog_item_id": "42"}], "jav"), (scenario["refs"], "general_movie")):
                media_item["content_category"] = category
                dialog = open_detail(refs, "empty")
                assert dialog.locator("[data-catalog-provenance]").count() == 0
                assert not any(path.startswith("/api/catalog/items/") for _, path in calls), calls
            media_item["content_category"] = "jav"

            # Old server: property absent; an older media request failure keeps the normal detail usable.
            dialog = open_catalog_tab(open_detail(None, "empty"))
            dialog.get_by_text("Provenance details unavailable from this server version.").wait_for()
            assert not any(path.startswith("/api/catalog/items/") for _, path in calls), calls

            dialog = open_catalog_tab(open_detail(valid_refs, "empty", catalog_status=404))
            dialog.get_by_text("Catalog item was not found.").wait_for()
            dialog.get_by_role("button", name="Play in browser").wait_for()
            dialog = open_catalog_tab(open_detail(valid_refs, "empty", catalog_status=500))
            dialog.get_by_text("Catalog data is unavailable.").wait_for()
            dialog = open_catalog_tab(open_detail(valid_refs, "legacy"))
            dialog.get_by_text("Provenance details unavailable from this server version.").wait_for()
            dialog = open_catalog_tab(open_detail(valid_refs, "empty", catalog_network_error=True))
            dialog.get_by_text("Local catalog provenance could not be loaded.").wait_for()
            dialog = open_detail(valid_refs, "empty", media_status=500)
            assert dialog.locator("[data-catalog-provenance]").count() == 0
            dialog.get_by_role("button", name="Play in browser").wait_for()

            assert not errors, errors
            browser.close()
        print("PASS: exact ref gating; empty/single-source/conflict/truncated/assets; legacy and errors; no private asset data; existing detail actions retained")
    finally:
        server.shutdown()
        thread.join()
