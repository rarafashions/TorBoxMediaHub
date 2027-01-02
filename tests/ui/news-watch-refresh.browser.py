"""Isolated News watch and refresh action regression with mocked task APIs."""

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


with tempfile.TemporaryDirectory(prefix="news_watch_qa_") as data:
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
            errors, calls = [], []
            page.on("pageerror", lambda error: errors.append(str(error)))
            watches = [{
                "watch_key": "fixture-watch", "label": "Fixture topic", "prompt": "Fixture topic",
                "category": "general", "last_count": 5, "new_count": 1,
                "last_checked_at": "2099-01-01T00:00:00Z", "new_titles": ["Fixture new film"], "plan": {},
            }]
            task_state = {"refresh_cancelled": False}
            cleanup_calls = []
            daily_state = {"due": True, "automatic_calls": 0}

            def handle(route):
                request = route.request
                parsed = urlparse(request.url)
                path = parsed.path
                body = request.post_data_json if request.method == "POST" and request.post_data else {}
                if path.startswith("/api/"):
                    calls.append((request.method, path, body))
                if path == "/api/news/feed":
                    daily = {
                        "available": True,
                        "local_date": "2027-01-02",
                        "due": daily_state["due"],
                        "categories_due": ["general", "adult"] if daily_state["due"] else [],
                        "completed_categories": [] if daily_state["due"] else ["general", "adult"],
                        "automatic_attempted": not daily_state["due"],
                        "status": "due" if daily_state["due"] else "completed",
                    }
                    route.fulfill(json={"ok": True, "category": "general", "articles": [], "picks": [], "keywords": [], "sources": [], "needs_refresh": False, "daily_refresh": daily})
                elif path == "/api/news/agent/watches" and request.method == "GET":
                    route.fulfill(json={"ok": True, "watches": list(watches)})
                elif path == "/api/news/agent/watches/check":
                    route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {"ok": True, "checked": 1, "failed": 0, "partial": 0, "total_new": 1}}})
                elif path == "/api/news/agent/watches/fixture-watch/ack":
                    watches[0]["new_count"] = 0
                    watches[0]["new_titles"] = []
                    route.fulfill(json={"ok": True})
                elif path == "/api/news/agent/watches/fixture-watch" and request.method == "DELETE":
                    watches.clear()
                    route.fulfill(json={"ok": True})
                elif path == "/api/news/agent/for-you":
                    route.fulfill(json={"ok": True, "taste_summary": "Fixture taste", "picks": [{"title": "Fixture taste pick", "year": 2025}]})
                elif path == "/api/news/agent/taste/refresh":
                    route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {
                        "ok": True, "taste_summary": "Updated fixture taste", "picks": [{"title": "Fixture taste pick", "year": 2025}],
                    }}})
                elif path == "/api/news/download-sources/stats":
                    route.fulfill(json={"ok": True, "total_sources": 8, "recent_sources": 5, "expired_sources": 3,
                                        "database_size_bytes": 1024, "providers": [{"provider": "Fixture", "total": 8, "expired": 3}]})
                elif path == "/api/news/download-sources/cleanup":
                    cleanup_calls.append(body)
                    route.fulfill(json={"ok": True, "task": {"status": "completed", "result": {"ok": True, "deleted": 3, "remaining": 0}}})
                elif path == "/api/news/refresh":
                    if body.get("automatic"):
                        daily_state["automatic_calls"] += 1
                        daily_state["due"] = False
                        route.fulfill(json={"ok": True, "task": {"task_id": "fixture-daily-refresh", "status": "completed", "running": False, "result": {"ok": True, "status": "completed", "note": "Daily refresh complete"}}})
                    else:
                        route.fulfill(json={"ok": True, "task": {"task_id": "fixture-refresh", "status": "running", "running": True, "cancellable": True, "message": "Mock refresh in progress"}})
                elif path == "/api/tasks/fixture-refresh/cancel":
                    task_state["refresh_cancelled"] = True
                    route.fulfill(json={"ok": True})
                elif path == "/api/tasks/fixture-refresh":
                    if task_state["refresh_cancelled"]:
                        task = {"task_id": "fixture-refresh", "status": "cancelled", "running": False, "error": "Mock cancellation"}
                    else:
                        task = {"task_id": "fixture-refresh", "status": "running", "running": True, "cancellable": True, "message": "Mock refresh in progress"}
                    route.fulfill(json={"ok": True, "task": task})
                elif path.startswith("/api/news/"):
                    route.fulfill(json={"ok": True, "watches": list(watches), "items": [], "picks": [], "articles": [], "sources": []})
                elif parsed.hostname not in ("127.0.0.1", "localhost"):
                    route.abort()
                else:
                    route.continue_()

            page.route("**/*", handle)
            page.goto(f"http://127.0.0.1:{server.server_port}/news/general", wait_until="domcontentloaded")
            page.get_by_role("heading", name="Watched topics & alerts").wait_for(timeout=15000)
            page.get_by_text("AUTO CHECKED TODAY", exact=True).wait_for(timeout=15000)
            automatic_calls = [call for call in calls if call[1] == "/api/news/refresh" and call[2].get("automatic")]
            assert len(automatic_calls) == 1 and automatic_calls[0][2].get("category") == "all"
            assert daily_state["automatic_calls"] == 1

            page.get_by_role("button", name="Refresh taste").click()
            page.get_by_text("Taste profile updated from your library.", exact=True).wait_for(timeout=15000)
            taste_calls = [call for call in calls if call[1] == "/api/news/agent/taste/refresh"]
            assert len(taste_calls) == 1 and taste_calls[0][2].get("category") == "general"

            page.get_by_role("button", name="Check updates").click()
            page.get_by_text("Release Radar check completed.", exact=False).first.wait_for(timeout=15000)
            checks = [call for call in calls if call[1] == "/api/news/agent/watches/check"]
            assert len(checks) == 1 and checks[0][2].get("force") is True

            page.get_by_role("button", name="Mark seen").click()
            page.get_by_text("Marked new alerts as seen.", exact=True).wait_for()
            assert not [call for call in calls if call[1].endswith("/ack") and call[0] != "POST"]
            assert len([call for call in calls if call[1].endswith("/ack")]) == 1
            page.get_by_role("button", name="Unfollow").click()
            page.get_by_text("Topic unfollowed.", exact=True).wait_for()
            assert len([call for call in calls if call[1] == "/api/news/agent/watches/fixture-watch" and call[0] == "DELETE"]) == 1

            # Source cleanup is gated by a second explicit confirmation and is mocked end-to-end.
            page.get_by_role("button", name="Manage sources").click()
            dashboard = page.get_by_role("dialog", name="Download source storage")
            dashboard.get_by_text("Older than 90 days", exact=True).first.wait_for()
            cleanup = dashboard.get_by_role("button", name="Delete records older than 90 days")
            cleanup.click()
            confirm = page.get_by_role("dialog", name="Delete old source records?")
            confirm.get_by_text("The latest summary contains 3 eligible records.", exact=False).wait_for()
            confirm.get_by_role("button", name="Cancel").click()
            assert not cleanup_calls
            cleanup.click()
            confirm = page.get_by_role("dialog", name="Delete old source records?")
            confirm.get_by_role("button", name="Delete old records").click()
            dashboard.get_by_text("Deleted 3 source record(s). 0 older record(s) remain. Storage summary updated.", exact=True).wait_for(timeout=15000)
            assert cleanup_calls == [{"confirm": True}], cleanup_calls
            dashboard.get_by_role("button", name="Close dialog").click()

            page.get_by_role("button", name="Refresh", exact=True).click()
            cancel = page.get_by_role("button", name="Cancel refresh")
            cancel.wait_for(state="visible", timeout=5000)
            cancel.click()
            page.get_by_text("Stopping news refresh; saved changes are kept.", exact=True).wait_for(timeout=5000)
            page.wait_for_function("document.querySelector('.tmh-news-refresh-status').hidden")
            assert len([call for call in calls if call[1] == "/api/news/refresh" and not call[2].get("automatic")]) == 1
            assert len([call for call in calls if call[1] == "/api/tasks/fixture-refresh/cancel"]) == 1
            assert not errors, errors
            print("PASS: daily auto refresh, manual refresh cancellation, taste refresh, watched-topic actions, and confirmed source cleanup")
            browser.close()
    finally:
        server.shutdown()
        thread.join()
