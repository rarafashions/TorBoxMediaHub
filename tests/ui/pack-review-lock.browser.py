"""Isolated browser regression for the Intelligence pack review and lock override."""
import os
import sys
import tempfile
import threading
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright
from werkzeug.serving import WSGIRequestHandler, make_server

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


class Quiet(WSGIRequestHandler):
    def log_request(self, *args, **kwargs):
        pass


with tempfile.TemporaryDirectory(prefix="pack_review_ui_") as data:
    os.environ["TBH_DATA_DIR"] = data
    os.environ["TBH_NEWS_SCHEDULER"] = "0"
    import app as app_module
    import database_manager as db

    now = datetime.now().isoformat(timespec="seconds")
    parent = "ShoplyfterMYLF 1080p Site Rip - Current as of 2nd Jan 2024"
    with db.get_connection() as conn:
        for index in range(3):
            conn.execute(
                """INSERT INTO media_items (
                     unique_key, source_type, torbox_kind, torbox_item_id,
                     parent_name, file_name, title, content_category,
                     classification_status, classification_method,
                     classification_locked, title_is_manual, is_adult,
                     created_at, updated_at
                   ) VALUES (?, 'cloud', 'torrent', '9001', ?, ?, ?,
                             'english_adult', 'manually_classified', 'manual',
                             1, 0, 1, ?, ?)""",
                (
                    f"ui-locked-{index}",
                    parent,
                    f"ShoplyfterMYLF.19.11.08.Scene.{index + 1}.1080p.mp4",
                    f"ShoplyfterMYLF Scene {index + 1}",
                    now,
                    now,
                ),
            )
        # A manually classified JAV child is not part of the adult pack's
        # lock override and must keep its own lock.
        conn.execute(
            """INSERT INTO media_items (
                 unique_key, source_type, torbox_kind, torbox_item_id,
                 parent_name, file_name, title, content_category,
                 classification_status, classification_method,
                 classification_locked, title_is_manual, is_adult,
                 created_at, updated_at
               ) VALUES ('ui-locked-jav', 'cloud', 'torrent', '9001', ?,
                         'SKY-1080.mp4', 'SKY-1080', 'jav',
                         'manually_classified', 'manual', 1, 0, 1, ?, ?)""",
            (parent, now, now),
        )
        conn.commit()

    db.consolidate_series_groups()
    with db.get_connection() as conn:
        pack_row = conn.execute(
            "SELECT decision, reason FROM pack_audit WHERE torbox_item_id='9001'"
        ).fetchone()
    assert pack_row["decision"] == "skipped", dict(pack_row)
    assert pack_row["reason"] == "classification_locked", dict(pack_row)

    server = make_server(
        "127.0.0.1", 0, app_module.app, threaded=True, request_handler=Quiet
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as p:
            opts = {"headless": True, "args": ["--no-sandbox"]}
            if os.environ.get("TMH_QA_CHROMIUM"):
                opts["executable_path"] = os.environ["TMH_QA_CHROMIUM"]
            browser = p.chromium.launch(**opts)
            page = browser.new_page(
                viewport={"width": int(os.environ.get("TMH_QA_WIDTH", "1440")), "height": 900}
            )
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.route(
                "**/*",
                lambda route: (
                    route.continue_()
                    if route.request.url.startswith(f"http://127.0.0.1:{server.server_port}/")
                    else route.abort()
                ),
            )

            # The pack panel no longer lives in Settings -> Maintenance.
            page.goto(
                f"http://127.0.0.1:{server.server_port}/settings",
                wait_until="domcontentloaded",
            )
            page.get_by_role("heading", name="Settings", exact=False).first.wait_for(
                timeout=15000
            )
            assert page.get_by_role("heading", name="Series packs", exact=True).count() == 0

            page.goto(
                f"http://127.0.0.1:{server.server_port}/intelligence",
                wait_until="domcontentloaded",
            )
            panel = page.locator("section.v6-panel", has=page.get_by_role(
                "heading", name="Series packs", exact=True
            ))
            panel.get_by_text("ShoplyfterMYLF 1080p Site Rip", exact=False).wait_for(
                timeout=15000
            )
            panel.get_by_text("LOCKED · 3", exact=True).wait_for(timeout=15000)
            assert panel.get_by_role("heading", name="Series packs", exact=True).count() == 1
            assert panel.get_by_text("1 locked", exact=False).count() == 1

            page.locator("details.v6-pack-review__row > summary").first.click()
            checkbox = panel.get_by_role(
                "checkbox",
                name=f"Override lock for {parent}",
                exact=True,
            )
            checkbox.wait_for(timeout=5000)
            save = panel.get_by_role("button", name="Save pack", exact=True)
            assert save.is_disabled(), "Locked packs must not save without the override."

            checkbox.check()
            assert not save.is_disabled(), "Override lock should enable Save."
            assert page.get_by_text("LOCKED · 3", exact=True).count() == 1
            save.click()

            dialog = page.get_by_role("dialog", name="Override pack lock")
            dialog.wait_for(timeout=5000)
            with page.expect_response(
                lambda response: response.url.endswith("/api/packs/update")
                and response.request.method == "POST"
            ) as response_info:
                dialog.get_by_role("button", name="Override lock", exact=True).click()
            update = response_info.value
            assert update.ok, update.status
            payload = update.json()
            assert payload.get("ok") is True, payload
            assert payload.get("unlocked_files") == 3, payload
            page.get_by_text("classification lock(s) overridden", exact=False).wait_for(
                timeout=10000
            )
            panel.get_by_text(
                "All 1 detected packs are already grouped.", exact=True
            ).wait_for(timeout=15000)

            with db.get_connection() as conn:
                rows = {
                    row["unique_key"]: dict(row)
                    for row in conn.execute(
                        "SELECT * FROM media_items WHERE torbox_kind='torrent' AND torbox_item_id='9001'"
                    ).fetchall()
                }
                audit = conn.execute(
                    "SELECT decision, reason, video_files FROM pack_audit "
                    "WHERE torbox_item_id='9001'"
                ).fetchone()
                history = conn.execute(
                    "SELECT COUNT(*) FROM media_classification_history "
                    "WHERE changed_by='pack_override'"
                ).fetchone()[0]
            assert all(rows[f"ui-locked-{i}"]["classification_locked"] == 0 for i in range(3))
            assert rows["ui-locked-jav"]["classification_locked"] == 1
            assert {rows[f"ui-locked-{i}"]["episode_num"] for i in range(3)} == {1, 2, 3}
            assert audit["decision"] == "grouped", dict(audit)
            assert audit["reason"] == "auto", dict(audit)
            assert audit["video_files"] == 3, dict(audit)
            assert history == 3, history
            assert not errors, errors
            browser.close()
        print(
            "PASS: Intelligence pack review, lock badge, override confirmation, "
            "audited unlock, regroup, and JAV child preserved"
        )
    finally:
        server.shutdown()
        thread.join()
