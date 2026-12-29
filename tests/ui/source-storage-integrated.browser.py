"""Isolated real-backend source dashboard regression; fixture data only."""

import os
import sqlite3
from contextlib import closing
import sys
import tempfile
import threading
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


(ROOT / "tmp").mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(prefix="source-dashboard-qa-", dir=ROOT / "tmp") as temporary:
    os.environ["TBH_DATA_DIR"] = temporary
    import app as app_module
    import database_manager as db
    import download_sources_service as sources
    import smart_news_db

    smart_news_db.init_smart_db()
    old = [{"provider_key": "fixture", "kind": "torrent", "hash": f"{i:040x}",
            "title": f"Fixture source {i}", "association_scope": "ai_curator_pick",
            "association_key": f"fixture_{i}"} for i in range(501)]
    assert sources.upsert_download_sources_chunked("jav", old, observed_at=datetime.now() - timedelta(days=91))["saved"] == 501
    fresh = {"provider_key": "fixture", "kind": "torrent", "hash": f"{9999:040x}",
             "title": "Fixture recent", "association_scope": "ai_curator_pick", "association_key": "recent"}
    assert sources.upsert_download_sources("jav", [fresh])["saved"] == 1
    smart_news_db.upsert_topic_watch("fixture_watch", "general", "Fixture watch", "fixture")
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
            errors = []
            test_state = {"conflict": True, "unrelated_task_reads": 0}
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.add_init_script("sessionStorage.setItem('tmh_radar_auto_general','1')")
            def intercept(route):
                path = urlparse(route.request.url).path
                if path == "/api/news/feed":
                    route.fulfill(json={"ok": True, "articles": [], "picks": [], "keywords": [], "sources": [], "needs_refresh": False})
                elif path == "/api/news/agent/watches":
                    route.fulfill(json={"ok": True, "watches": []})
                elif path == "/api/news/download-sources/cleanup" and test_state["conflict"]:
                    route.fulfill(status=409, json={"ok": False, "error": "Task limit reached", "active_task": {"task_id": "unrelated", "task_type": "batch_enrich", "label": "Fixture unrelated task", "status": "running"}})
                elif path.startswith("/api/tasks/unrelated"):
                    test_state["unrelated_task_reads"] += 1
                    route.fulfill(json={"ok": True, "task": {"task_id": "unrelated", "status": "completed", "result": {"ok": True}}})
                elif urlparse(route.request.url).hostname not in ("localhost", "127.0.0.1"):
                    route.abort()
                else:
                    route.continue_()
            page.route("**/*", intercept)
            page.goto(f"http://127.0.0.1:{server.server_port}/news/general", wait_until="domcontentloaded")
            page.get_by_role("button", name="Manage sources").click()
            dashboard = page.get_by_role("dialog", name="Download source storage")
            dashboard.get_by_text("Storage summary updated.").wait_for()
            dashboard.get_by_text("501", exact=True).first.wait_for()
            assert sources.download_source_storage_stats()["expired_sources"] == 501
            dashboard.get_by_role("button", name="Delete records older than 90 days").click()
            confirm = page.get_by_role("dialog", name="Delete old source records?")
            confirm.get_by_role("button", name="Cancel").click()
            assert sources.download_source_storage_stats()["expired_sources"] == 501
            dashboard.get_by_role("button", name="Delete records older than 90 days").click()
            confirm = page.get_by_role("dialog", name="Delete old source records?")
            confirm.get_by_role("button", name="Delete old records").click()
            dashboard.get_by_text("Fixture unrelated task is running.", exact=False).wait_for()
            assert test_state["unrelated_task_reads"] == 0
            assert dashboard.get_by_role("button", name="Cancel cleanup").is_hidden()
            assert sources.download_source_storage_stats()["expired_sources"] == 501
            test_state["conflict"] = False
            dashboard.get_by_role("button", name="Delete records older than 90 days").click()
            confirm = page.get_by_role("dialog", name="Delete old source records?")
            confirm.get_by_role("button", name="Delete old records").click()
            dashboard.get_by_text("Deleted 501 source record(s).", exact=False).wait_for(timeout=30000)
            assert sources.download_source_storage_stats()["total_sources"] == 1
            assert len(sources.lookup_download_sources("jav", association_scope="ai_curator_pick", association_key="recent")) == 1
            assert len(smart_news_db.list_topic_watches("general")) == 1
            backups = list(Path(db.BACKUP_DIR).glob("smart_app_backup_pre_source_cleanup_*.db"))
            assert len(backups) == 1
            with closing(sqlite3.connect(str(backups[0]))) as backup:
                assert backup.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
                assert backup.execute("SELECT COUNT(*) FROM download_sources").fetchone()[0] == 502
            assert not errors, errors
            browser.close()
            print("PASS: real isolated dashboard, 501 old sources, confirmation, verified-backup path, 2 batches, recent source and watch preserved")
    finally:
        server.shutdown()
        thread.join()
