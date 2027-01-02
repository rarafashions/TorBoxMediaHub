"""Isolated AI Curator cover propagation checks; all provider/queue calls mocked."""

import os
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import quote, urlparse

from playwright.sync_api import sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


with tempfile.TemporaryDirectory(prefix="ai_cover_qa_") as data:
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
                page.add_init_script("localStorage.setItem('tbh_adult_v2_gate','1');sessionStorage.setItem('tmh_radar_auto_adult','1')")
                calls, errors = [], []
                page.on("pageerror", lambda error: errors.append(str(error)))
                cover1 = "https://images.example.invalid/fixture-one.jpg"
                cover2 = "https://images.example.invalid/fixture-two.jpg"
                track = {"language": "en", "url": "https://subs.example.invalid/fixture.srt"}
                picks = [
                    {"title": "TEST-101 Fixture one", "release_code": "TEST-101", "poster_url": cover1,
                     "source_key": "curated_fixture", "metadata": {"name": "TEST-101 Fixture one", "_metadataSource": "fixture"},
                     "subtitles": [track], "series_title": "Fixture series",
                     "direct_sources": [{"kind": "torrent", "title": "TEST-101 Fixture one", "hash": "a" * 40,
                                         "magnet": "magnet:?xt=urn:btih:" + "a" * 40}]},
                    {"title": "TEST-102 Fixture two", "release_code": "TEST-102",
                     "poster_url": "/api/poster?url=" + quote(cover2, safe=""),
                     "source_key": "curated_fixture", "metadata": {"name": "TEST-102 Fixture two", "_metadataSource": "fixture"},
                     "subtitles": [track], "series_title": "Fixture series",
                     "direct_sources": [{"kind": "usenet", "title": "TEST-102 Fixture two", "source_token": "fixture-token",
                                         "source_key": "direct_fixture", "metadata": {"studio": "Fixture studio"}, "subtitles": [track]}]},
                    {"title": "TEST-103 Fixture three", "release_code": "TEST-103", "poster_url": cover1,
                     "direct_sources": [{"kind": "torrent", "title": "Unrelated release", "hash": "b" * 40,
                                         "magnet": "magnet:?xt=urn:btih:" + "b" * 40}]},
                ]
                def handle(route):
                    request = route.request
                    parsed = urlparse(request.url)
                    path = parsed.path
                    if path in ("/api/download/submit", "/api/news/agent/direct-source/submit"):
                        calls.append((path, request.post_data_json))
                        route.fulfill(json={"ok": True})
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
                page.get_by_role("button", name="Approve & Execute Search").click()
                for title in ("TEST-101 Fixture one", "TEST-102 Fixture two", "TEST-103 Fixture three"):
                    page.get_by_label(f"Select {title} for source search").check(force=True)
                page.get_by_text("Checked 3 title(s)", exact=False).wait_for(timeout=15000)
                for title in ("TEST-101 Fixture one", "TEST-102 Fixture two", "Unrelated release"):
                    page.get_by_label(f"Select source {title}").check(force=True)
                page.get_by_role("button", name="Send selected to Queue (3)").click()
                page.wait_for_function("() => document.querySelectorAll('.tmh-news-source-row.is-queued').length === 3")
                assert len(calls) == 3
                normal = next(body for path, body in calls if path == "/api/download/submit" and body.get("title") == "TEST-101 Fixture one")
                direct = next(body for path, body in calls if path == "/api/news/agent/direct-source/submit")
                mismatch = next(body for path, body in calls if path == "/api/download/submit" and body.get("title") == "Unrelated release")
                assert normal["poster_url"] == cover1
                assert normal["source_key"] == "curated_fixture"
                assert normal["metadata"]["_metadataSource"] == "fixture"
                assert normal["subtitles"] == [track] and normal["series_title"] == "Fixture series"
                assert direct["poster_url"] == cover2 and direct["source_token"] == "fixture-token"
                assert direct["source_key"] == "direct_fixture"
                assert direct["metadata"]["studio"] == "Fixture studio"
                assert direct["subtitles"] == [track] and direct["series_title"] == "Fixture series"
                assert "poster_url" not in mismatch
                assert not errors, errors
                page.close()
            browser.close()
            print("PASS: AI Curator metadata/source/subtitle/series/cover payloads, proxy unwrap, mismatch guard, desktop 1440/1280")
    finally:
        server.shutdown()
        thread.join()
