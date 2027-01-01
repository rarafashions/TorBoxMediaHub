"""Isolated performer modal regression for local magnets and provider groups.

All API responses, indexer results, and TorBox submissions are intercepted.
This test never calls real providers or creates a real download job.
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


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


with tempfile.TemporaryDirectory(prefix="performer_sources_qa_") as data:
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
            page.add_init_script("localStorage.setItem('tbh_adult_v2_gate','1')")
            calls, errors = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))

            artist = {"id": 55123, "name": "Fixture Performer", "category": "adult", "sub_type": "jav", "works_count": 1}
            local_magnets = [
                {
                    "quality": "FHD", "release_name": "SDMM-120 Local Release", "size": "2.1 GB",
                    "seeds": 20, "source": "JAV Local", "has_sub": True,
                    "magnet": "magnet:?xt=urn:btih:" + "a" * 40,
                },
                {
                    "quality": "HD", "release_name": "SDMM-120 Uncached Release", "size": "1.4 GB",
                    "seeds": 10, "source": "JAV Local", "has_sub": False,
                    "magnet": "magnet:?xt=urn:btih:" + "b" * 40,
                },
                {
                    "quality": "SD", "release_name": "SDMM-120 Stale Cached Release", "size": "700 MB",
                    "seeds": 4, "source": "JAV Local", "has_sub": False,
                    "magnet": "magnet:?xt=urn:btih:" + "c" * 40,
                },
            ]
            detail = {"ok": True, "artist": artist, "works": [{
                "release_code": "SDMM-120", "title": "Fixture Local Release", "year": 2025,
                "poster_url": "", "media_id": None, "has_sub": 1, "magnets": local_magnets,
            }]}
            provider_rows = {
                "local": {"ok": True, "torrents": {"cached": [], "uncached": [], "unknown": []}, "nzb": [{
                    "kind": "usenet", "title": "SDMM-120 DrunkenSlug Release", "indexer": "drunkenslug",
                    "nzb_indexer": "drunkenslug", "nzb_item_id": "fixture-ds-guid", "indexer_label": "DrunkenSlug",
                    "file_size": 2000000000, "tags": ["1080p"],
                }], "provider_notices": []},
                "configured": {"ok": True, "torrents": {"cached": [], "uncached": [{
                    "kind": "torrent", "title": "SDMM-120 Prowlarr Release", "source": "Prowlarr",
                    "sources": ["Indexer A"], "magnet": "magnet:?xt=urn:btih:" + "b" * 40,
                    "hash": "b" * 40, "seeders": 30, "tags": ["1080p", "HEVC"], "cached": False,
                }], "unknown": []}, "nzb": [], "provider_notices": []},
            }

            def handle(route):
                request = route.request
                parsed = urlparse(request.url)
                path = parsed.path
                body = request.post_data_json if request.method == "POST" and request.post_data else None
                if path.startswith("/api/"):
                    calls.append((request.method, path, body or {}, parsed.query))
                if path == "/api/news/feed":
                    category = parse_qs(parsed.query).get("category", ["general"])[0]
                    route.fulfill(json={"ok": True, "category": category, "articles": [], "picks": [], "keywords": [], "sources": [], "needs_refresh": False})
                elif path == "/api/artists":
                    route.fulfill(json={"ok": True, "artists": [artist], "total": 1, "spotlight_counts": {}})
                elif path == "/api/artists/55123/sync-library":
                    route.fulfill(json={"ok": True, "synced": 0})
                elif path == "/api/artists/55123":
                    route.fulfill(json=detail)
                elif path == "/api/adult/availability/search":
                    stage = (body or {}).get("stage")
                    route.fulfill(json=provider_rows[stage])
                elif path == "/api/download/cache-check":
                    items = (body or {}).get("items") or []
                    def cache_state(item):
                        if item.get("hash") == "b" * 40:
                            return "uncached", False
                        if item.get("hash") == "c" * 40:
                            return "cached", True
                        return "cached", False

                    route.fulfill(json={
                        "ok": True,
                        "category": "jav",
                        "checked": len(items),
                        "cache_counts": {
                            "cached": sum(1 for item in items if cache_state(item)[0] == "cached"),
                            "uncached": sum(1 for item in items if cache_state(item)[0] == "uncached"),
                            "unknown": 0,
                        },
                        "results": [
                            {
                                "index": index,
                                "state": cache_state(item)[0],
                                "checked_at": "2027-01-01T19:00:00",
                                "stale": cache_state(item)[1],
                                "check_outcome": "ok",
                                "message": "",
                            }
                            for index, item in enumerate(items)
                        ],
                    })
                elif path == "/api/download/submit":
                    route.fulfill(json={"ok": True, "queued": True})
                elif path.startswith("/api/news/"):
                    route.fulfill(json={"ok": True, "watches": [], "items": [], "picks": [], "articles": [], "sources": []})
                elif parsed.hostname not in ("127.0.0.1", "localhost"):
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", handle)
            page.goto(f"http://127.0.0.1:{server.server_port}/news/adult", wait_until="domcontentloaded")
            page.get_by_role("button", name="JAV Performers").click(timeout=15000)
            spotlight = page.get_by_role("group", name="Performer spotlight filter")
            with page.expect_response(lambda response: "/api/artists?" in response.url and "spotlight=award_winner" in response.url):
                spotlight.get_by_role("button", name="Award Winners").click()
            award_queries = [call[3] for call in calls if call[1] == "/api/artists" and "spotlight=award_winner" in call[3]]
            assert award_queries and all("category=adult" in query and "sub_type=jav" in query for query in award_queries), award_queries
            with page.expect_response(lambda response: "/api/artists?" in response.url and "spotlight=" not in response.url):
                spotlight.get_by_role("button", name="All").click()

            performer_opener = page.get_by_role("button", name="Fixture Performer")
            performer_opener.click(timeout=15000)
            dialog = page.get_by_role("dialog", name="Fixture Performer")
            page.get_by_role("heading", name="Fixture Performer").wait_for()
            assert dialog.evaluate("node => node.contains(document.activeElement)"), "focus did not enter artist dialog"
            page.keyboard.press("Shift+Tab")
            assert dialog.evaluate("node => node.contains(document.activeElement)"), "Shift+Tab escaped artist dialog"
            page.keyboard.press("Tab")
            assert dialog.evaluate("node => node.contains(document.activeElement)"), "Tab escaped artist dialog"
            page.keyboard.press("Escape")
            dialog.wait_for(state="detached")
            assert performer_opener.evaluate("node => document.activeElement === node"), "focus was not restored to artist opener"
            performer_opener.click()
            dialog = page.get_by_role("dialog", name="Fixture Performer")
            page.get_by_role("heading", name="Fixture Performer").wait_for()

            # Local magnet is present and rendered from the detail response without Get Magnets.
            page.get_by_role("button", name="Magnets (3)").wait_for()
            page.get_by_role("button", name="Magnets (3)").click()
            page.get_by_text("JAV Local", exact=True).wait_for()
            page.get_by_role("button", name="Send cached").wait_for()
            page.get_by_role("button", name="Send uncached").first.wait_for()
            page.get_by_text("CACHED", exact=True).first.wait_for()
            page.get_by_text("UNCACHED", exact=True).wait_for()
            page.locator("span.tmh-news-badge:not([hidden])", has_text="STALE").wait_for()
            assert page.get_by_role("button", name="Send cached").count() == 1
            page.get_by_role("button", name="Send cached").click()
            page.get_by_text("Sent SDMM-120 (FHD) to TorBox from cache.", exact=True).wait_for()
            page.get_by_role("button", name="Send uncached").first.click()
            page.get_by_text("Sent SDMM-120 (FHD) to TorBox as uncached.", exact=True).wait_for()
            assert not [c for c in calls if c[1] == "/api/artists/work-magnets"]
            cache_checks = [c[2] for c in calls if c[1] == "/api/download/cache-check"]
            assert len(cache_checks) == 1, cache_checks
            assert cache_checks[0]["category"] == "jav", cache_checks
            assert cache_checks[0]["code"] == "SDMM-120", cache_checks
            assert len(cache_checks[0]["items"]) == 3, cache_checks
            assert cache_checks[0]["items"][0]["hash"] == "a" * 40, cache_checks
            page.get_by_role("button", name="Follow artist").click()
            page.get_by_role("button", name="Following ✓").wait_for(timeout=10000)
            follow_calls = [call[2] for call in calls if call[1] == "/api/news/agent/watches" and call[0] == "POST"]
            assert follow_calls and follow_calls[-1].get("label") == "Artist: Fixture Performer", follow_calls

            def search_groups_and_send(target_page, provider_index):
                target_page.get_by_role("button", name="Search Prowlarr + DrunkenSlug").click()
                target_page.get_by_text("Prowlarr", exact=True).wait_for()
                target_page.get_by_text("DrunkenSlug", exact=True).wait_for()
                target_page.get_by_role("button", name="Send to TorBox").nth(provider_index).click()

            # Keep each submit on a fresh page: the real UI's live queue bar intentionally overlays briefly after a handoff.
            search_groups_and_send(page, 0)
            page.get_by_text("Release sent to TorBox.", exact=True).wait_for()
            second_page = browser.new_page(viewport={"width": 1440, "height": 900})
            second_page.on("pageerror", lambda error: errors.append(str(error)))
            second_page.add_init_script("localStorage.setItem('tbh_adult_v2_gate','1')")
            second_page.route("**/*", handle)
            second_page.goto(f"http://127.0.0.1:{server.server_port}/news/adult", wait_until="domcontentloaded")
            second_page.get_by_role("button", name="JAV Performers").click(timeout=15000)
            second_page.get_by_role("button", name="Fixture Performer").click(timeout=15000)
            second_page.get_by_role("heading", name="Fixture Performer").wait_for()
            search_groups_and_send(second_page, 1)
            second_page.get_by_text("Release sent to TorBox.", exact=True).wait_for()

            searches = [call for call in calls if call[1] == "/api/adult/availability/search"]
            assert len(searches) == 4
            assert all(call[2].get("q") == "SDMM-120" and call[2].get("content") == "jav" for call in searches)
            assert [call[2].get("stage") for call in searches] == ["local", "configured", "local", "configured"]

            submits = [call[2] for call in calls if call[1] == "/api/download/submit"]
            assert len(submits) == 4, submits
            assert submits[0].get("cacheMode") == "cached", submits[0]
            assert submits[1].get("cacheMode") == "uncached", submits[1]
            assert submits[2].get("kind") == "torrent" and submits[2].get("category") == "jav", submits[2]
            assert submits[3].get("kind") == "usenet" and submits[3].get("nzb_indexer") == "drunkenslug", submits[3]

            general_page = browser.new_page(viewport={"width": 1280, "height": 800})
            general_page.on("pageerror", lambda error: errors.append(str(error)))
            general_page.route("**/*", handle)
            general_page.goto(f"http://127.0.0.1:{server.server_port}/news/general", wait_until="domcontentloaded")
            general_page.get_by_role("button", name="Artists & Directors").click(timeout=15000)
            role_filter = general_page.get_by_role("group", name="Artist role filter")
            for label, expected in (("Actors", "actor"), ("Directors", "director")):
                with general_page.expect_response(lambda response, value=expected: "/api/artists?" in response.url and f"sub_type={value}" in response.url):
                    role_filter.get_by_role("button", name=label).click()
            general_role_queries = [call[3] for call in calls if call[1] == "/api/artists" and "category=general" in call[3] and ("sub_type=actor" in call[3] or "sub_type=director" in call[3])]
            assert any("sub_type=actor" in query for query in general_role_queries), general_role_queries
            assert any("sub_type=director" in query for query in general_role_queries), general_role_queries
            general_spotlight = general_page.get_by_role("group", name="Performer spotlight filter")
            with general_page.expect_response(lambda response: "/api/artists?" in response.url and "category=general" in response.url and "spotlight=fan_favorite" in response.url):
                general_spotlight.get_by_role("button", name="Fan Favorites").click()
            assert not errors, errors
            print("PASS: local JAV magnet renders immediately; provider groups and mocked torrent/NZB TorBox actions work")
            second_page.close()
            browser.close()
    finally:
        server.shutdown()
        thread.join()
