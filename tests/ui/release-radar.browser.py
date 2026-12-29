"""Optional isolated browser regression for Release Radar.

Install Playwright and its Chromium browser, then run this file with Python.
Set TMH_QA_CHROMIUM to use an existing compatible Chromium executable instead.
All providers and queue submissions are mocked; no live Library is used.
"""

import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import parse_qs, urlparse
from playwright.sync_api import sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

with tempfile.TemporaryDirectory(prefix="radar_qa_") as data:
    os.environ["TBH_DATA_DIR"] = os.path.abspath(data)
    import app as app_module
    server = make_server("127.0.0.1", 0, app_module.app, threaded=True, request_handler=Quiet)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as p:
            launch = {"headless": True, "args": ["--no-sandbox"]}
            if os.environ.get("TMH_QA_CHROMIUM"):
                launch["executable_path"] = os.environ["TMH_QA_CHROMIUM"]
            browser = p.chromium.launch(**launch)
            for category, width, height in (("adult", 1440, 900), ("general", 1280, 800)):
                page = browser.new_page(viewport={"width": width, "height": height})
                page.add_init_script("localStorage.setItem('tbh_adult_v2_gate','1'); sessionStorage.setItem('tmh_radar_auto_adult','1'); sessionStorage.setItem('tmh_radar_auto_general','1')")
                calls, errors = [], []
                page.on("pageerror", lambda error: errors.append(str(error)))
                if category == "adult":
                    new_titles = [{"title": "Fixture JAV release", "code": "TEST-123", "year": 2024},
                                  {"title": "Fixture Western", "year": 2025},
                                  "Fixture string", {"title": "Fixture fourth", "direct_sources": [{"kind": "torrent", "title": "Fixture direct", "source": "Fixture", "hash": "b" * 40, "magnet": "magnet:?xt=urn:btih:" + "b" * 40}]},
                                  {"title": "Fixture fifth", "association_scope": "ai_curator_pick", "association_key": "fixture_saved"}, {"title": "Fixture sixth"}]
                    plan = {"content_hint": "english_adult"}
                else:
                    new_titles = [{"title": "Fixture series", "year": 2024}]
                    plan = {}
                watch = {"watch_key": "fixture", "label": "Fixture watch", "prompt": "fixture", "category": category,
                         "last_count": 10, "new_count": len(new_titles), "last_checked_at": "2099-01-01T00:00:00Z",
                         "new_titles": new_titles, "plan": plan}
                missing_watch = {"watch_key": "missing", "label": "Fixture missing", "prompt": "missing", "category": category,
                                 "last_count": 1, "new_count": 1, "last_checked_at": "2099-01-01T00:00:00Z", "new_titles": []}
                def handle(route):
                    request = route.request
                    parsed = urlparse(request.url)
                    path = parsed.path
                    body = request.post_data_json if request.method == "POST" and path.startswith("/api/") else None
                    if path.startswith("/api/"):
                        calls.append((path, parse_qs(parsed.query), body))
                    result = None
                    if path == "/api/news/agent/watches":
                        result = {"ok": True, "watches": [watch, missing_watch]}
                    elif path == "/api/adult/availability/search":
                        assert request.method == "POST"
                        params = {key: [str(value)] for key, value in (body or {}).items()}
                        if params.get("q") == ["Fixture Western"] and params.get("stage") == ["configured"]:
                            route.fulfill(status=503, content_type="application/json", body=json.dumps({"ok": False, "error": "Fixture unavailable"}))
                            return
                        result = {"ok": True, "stage2": {"configured": params.get("q") != ["Fixture string"]}, "torrents": {"cached": [], "uncached": [], "unknown": []},
                                  "nzb": [{"kind": "usenet", "title": "Fixture source", "indexer": "drunkenslug", "nzb_item_id": "fixture-guid"}] if params.get("q") == ["TEST-123"] and params.get("stage") == ["local"] else [],
                                  "search": {"errors": [], "torrent": [], "nzb": []}, "cache": {"ok": True}}
                    elif path == "/api/news/download-sources/lookup":
                        result = {"ok": True, "sources": [{"source_id": "ds_fixture", "source_kind": "nzb", "provider_key": "prowlarr", "display_title": "Fixture saved historical", "historical_only": True, "availability_state": "unknown", "stale": True}, {"source_id": "ds_torrent", "source_kind": "torrent", "identity_kind": "infohash", "release_identity": "a" * 40, "provider_key": "prowlarr", "display_title": "Fixture saved torrent", "availability_state": "cached", "stale": True}] if body.get("association_key") == "fixture_saved" else []}
                    elif path == "/api/news/download-sources/refresh":
                        if len([call for call in calls if call[0] == path]) > 1:
                            route.fulfill(status=409, content_type="application/json", body=json.dumps({"ok": False, "error": "Already running", "active_task": {"task_id": "fixture-task", "task_type": "news_source_refresh", "label": "News source refresh", "status": "running"}}))
                            return
                        result = {"ok": True, "task": {"status": "completed", "result": {"ok": True, "results": [{"source_id": "ds_torrent", "found": True, "availability_state": "cached", "last_check_outcome": "error", "stale": True}]}}}
                    elif path == "/api/tasks/fixture-task":
                        result = {"ok": True, "task": {"task_id": "fixture-task", "status": "completed", "result": {"ok": True}}}
                    elif path == "/api/discover/search-cache":
                        result = {"ok": True, "results": [{"kind": "torrent", "title": "Fixture source", "hash": "a" * 40, "magnet": "magnet:?xt=urn:btih:" + "a" * 40, "cached": False}] if body.get("stage") == "fast" else [], "provider_notices": []}
                    elif path == "/api/download/submit":
                        result = {"ok": True}
                    elif path.startswith("/api/news/"):
                        result = {"ok": True, "items": [], "watches": [], "sources": [], "articles": [], "picks": []}
                    if result is not None:
                        route.fulfill(status=200, content_type="application/json", body=json.dumps(result))
                    elif parsed.hostname not in ("127.0.0.1", "localhost"):
                        route.abort()
                    else:
                        route.continue_()
                page.route("**/*", handle)
                page.goto(f"http://127.0.0.1:{server.server_port}/news/{category}", wait_until="domcontentloaded")
                page.get_by_text("Fixture watch", exact=True).wait_for()
                page.get_by_text("New title details are unavailable. Open the topic to search.", exact=True).wait_for()
                if category == "adult":
                    page.get_by_role("button", name="Show 2 more").click()
                    page.get_by_role("button", name="Check sources for Fixture fifth").wait_for()
                    assert page.evaluate("document.activeElement.getAttribute('aria-label')") == "Check sources for Fixture fifth"
                    page.get_by_role("button", name="Check sources for Fixture JAV release").click()
                else:
                    page.get_by_role("button", name="Check sources for Fixture series").click()
                page.get_by_role("heading", name="Inline Source Search & Queue").wait_for()
                page.get_by_text("1 source(s) · 0 cached", exact=True).wait_for(timeout=10000)
                if category == "general":
                    page.get_by_text("Search type: movie. Review each source before sending it to the queue.").wait_for()
                    page.get_by_role("button", name="Search as TV show").click()
                    page.get_by_text("Search type: TV show. Review each source before sending it to the queue.").wait_for()
                    page.get_by_text("1 source(s) · 0 cached", exact=True).wait_for(timeout=10000)
                else:
                    page.get_by_text("Search type: JAV. Review each source before sending it to the queue.", exact=True).wait_for()
                assert not [c for c in calls if c[0] in ("/api/news/agent/chat", "/api/news/agent/ask", "/api/download/submit")]
                if category == "adult":
                    searches = [c for c in calls if c[0] == "/api/adult/availability/search"]
                    assert [c[2].get("stage") for c in searches] == ["local", "configured"]
                    assert all(c[2].get("q") == "TEST-123" and c[2].get("content") == "jav" for c in searches)
                else:
                    searches = [c for c in calls if c[0] == "/api/discover/search-cache"]
                    assert [c[2]["stage"] for c in searches] == ["fast", "configured", "fast", "configured"]
                    assert [c[2]["category"] for c in searches] == ["general_movie", "general_movie", "tv_show", "tv_show"]
                    assert all(c[2]["query"] == "Fixture series" and c[2]["year"] == 2024 for c in searches)
                page.get_by_label("Select source Fixture source").check(force=True)
                page.get_by_role("button", name="Send selected to Queue (1)").click()
                page.wait_for_timeout(200)
                submits = [c[2] for c in calls if c[0] == "/api/download/submit"]
                assert len(submits) == 1
                if category == "adult":
                    assert submits[0]["kind"] == "usenet" and submits[0]["nzb_indexer"] == "drunkenslug" and submits[0]["category"] == "jav"
                    page.get_by_role("button", name="Search as Western").click()
                    page.get_by_text("Search type: Western. Review each source before sending it to the queue.").wait_for()
                    switched = [c for c in calls if c[0] == "/api/adult/availability/search" and c[2].get("q") == "Fixture JAV release"]
                    assert [c[2].get("content") for c in switched] == ["english_adult", "english_adult"]
                    page.get_by_role("button", name="Close showcase").click()
                    page.get_by_role("button", name="Check sources for Fixture Western").click()
                    page.get_by_text("Search incomplete", exact=True).wait_for(timeout=10000)
                    assert page.get_by_text("No sources found", exact=True).count() == 0
                    page.get_by_role("button", name="Close showcase").click()
                    page.get_by_role("button", name="Check sources for Fixture string").click()
                    page.get_by_text("No sources found", exact=True).wait_for(timeout=10000)
                    page.get_by_role("button", name="Close showcase").click()
                    before = len([c for c in calls if c[0] == "/api/adult/availability/search"])
                    page.get_by_role("button", name="Check sources for Fixture fourth").click()
                    page.get_by_text("Source retained from the original search result.", exact=False).wait_for()
                    assert len([c for c in calls if c[0] == "/api/adult/availability/search"]) == before
                    assert len([c for c in calls if c[0] == "/api/download/submit"]) == 1
                    page.get_by_role("button", name="Close showcase").click()
                    page.get_by_role("button", name="Check sources for Fixture fifth").click()
                    page.get_by_text("Historical only — search again", exact=False).wait_for()
                    assert page.get_by_label("Select source Fixture saved historical").is_disabled()
                    page.get_by_role("button", name="Refresh availability").click()
                    page.get_by_text("Last check failed", exact=False).wait_for()
                    assert page.get_by_text("Fixture saved torrent", exact=True).count() == 1
                    page.get_by_role("button", name="Refresh availability").click()
                    page.get_by_text("The active refresh finished.", exact=False).wait_for()
                    assert any(c[0] == "/api/tasks/fixture-task" for c in calls)
                    assert len([c for c in calls if c[0] == "/api/download/submit"]) == 1
                else:
                    assert submits[0]["kind"] == "torrent" and submits[0]["category"] == "tv_show"
                assert not errors, errors
                assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")
                page.close()
            print("PASS: adult/JAV and general/TV radar; 1440/1280, sources, errors, empty results, explicit mocked queue, focus, no AI task or page errors")
            browser.close()
    finally:
        server.shutdown()
        thread.join()
