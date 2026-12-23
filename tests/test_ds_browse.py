"""Offline tests for the DrunkenSlug Browse release table and cover cache.

The Browse tab used to spend one Newznab call per page view and persisted cards
in ``cache/drunkenslug_items.json``. These tests pin the replacement contract:
rows live in SQLite (name, release URL, cover, meta), "Load more" fetches only
missing pages, refreshes append without deleting, public covers warm the poster
cache without an API key, and the HTTP route never leaks the key.
"""

import hashlib
import json
import os
import queue
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

# CI discovers tests as top-level modules, so ``tests/__init__.py`` and its
# offline default are skipped there. Keep the cover worker off here so the
# suite never touches DrunkenSlug or a temp database from a background thread.
os.environ.setdefault("TBH_DS_COVER_WARM", "0")

import adult_ds_browse as ds_browse
import adult_nzb_discovery as adult_nzb
import database_manager as db
import discovery_indexers as disc_idx

db.init_db()

GUID = "a8bec31d4049513b6d3acf7f23a972c7e125ab11"


def _row(guid, title="Scene 1080p", *, size=2048, published="2026-01-01T00:00:00+00:00", grabs=5):
    return {
        "kind": "usenet",
        "hash": "abc",
        "title": title,
        "source": "DrunkenSlug",
        "indexer": "drunkenslug",
        "indexer_label": "DrunkenSlug",
        "nzb_indexer": "drunkenslug",
        "nzb_item_id": guid,
        "file_size": size,
        "published": published,
        "category": "XXX",
        "grabs": grabs,
    }


def _cards(rows):
    return [adult_nzb._drunkenslug_catalog_item(row, site=None) for row in rows]


def _clear_tables():
    with db.get_connection() as conn:
        conn.execute("DELETE FROM ds_browse_items")
        conn.execute("DELETE FROM ds_browse_state")
        conn.execute("DELETE FROM ds_cover_status")


class BrowseMigrationTests(unittest.TestCase):
    def test_migration_is_idempotent_and_records_its_id(self):
        db.migrate_ds_browse_schema()
        db.migrate_ds_browse_schema()
        with db.get_connection() as conn:
            columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(ds_browse_items)").fetchall()
            }
            state_columns = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(ds_browse_state)").fetchall()
            }
            applied = conn.execute(
                "SELECT COUNT(*) AS total FROM schema_migrations WHERE migration_id = ?",
                (db.DS_BROWSE_MIGRATION_ID,),
            ).fetchone()["total"]
            indexes = {
                row["name"]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'index' "
                    "AND tbl_name = 'ds_browse_items'"
                ).fetchall()
            }
            cover_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' "
                "AND name = 'ds_cover_status'"
            ).fetchone()
        self.assertTrue(cover_table)
        self.assertTrue(
            {"scope", "guid", "title", "release_url", "cover_url", "meta",
             "size_bytes", "published", "grabs", "created_at", "updated_at"}
            <= columns
        )
        self.assertTrue(
            {"scope", "item_count", "pages_fetched", "last_has_more",
             "new_sync_at", "page_sync"} <= state_columns
        )
        self.assertIn("idx_ds_browse_scope", indexes)
        self.assertIn("idx_ds_browse_guid", indexes)
        self.assertEqual(applied, 1)

    def test_existing_state_table_gains_per_page_columns_without_losing_rows(self):
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            conn.execute(
                "CREATE TABLE schema_migrations (migration_id TEXT PRIMARY KEY, applied_at TEXT)"
            )
            conn.execute(
                """CREATE TABLE ds_browse_state (
                    scope TEXT PRIMARY KEY,
                    item_count INTEGER NOT NULL DEFAULT 0,
                    last_sync_at TEXT,
                    last_error TEXT DEFAULT '',
                    pages_fetched INTEGER NOT NULL DEFAULT 0,
                    last_has_more INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT DEFAULT ''
                )"""
            )
            conn.execute(
                "INSERT INTO ds_browse_state (scope, item_count, last_sync_at, "
                "pages_fetched, last_has_more, created_at) VALUES (?,?,?,?,?,?)",
                ("newest|50||", 300, "2026-12-22T18:51:46+00:00", 6, 1, "2026-12-20T00:00:00+00:00"),
            )
            db.migrate_ds_browse_schema(conn)
            row = conn.execute(
                "SELECT * FROM ds_browse_state WHERE scope = ?", ("newest|50||",)
            ).fetchone()
        finally:
            conn.close()
        # The live coverage row survives and its old sync becomes the page-1 stamp.
        self.assertEqual(row["pages_fetched"], 6)
        self.assertEqual(row["last_has_more"], 1)
        self.assertEqual(row["new_sync_at"], "2026-12-22T18:51:46+00:00")
        self.assertEqual(row["page_sync"], "{}")


class BrowseScopeTests(unittest.TestCase):
    def test_scope_normalizes_order_query_page_size_and_site_order(self):
        self.assertEqual(
            ds_browse.scope_for(
                site_ids=["Brazzers", "pornhub", "pornhub"],
                query="  Office  ",
                order="SIZE",
                per_page=40,
            ),
            "size|40|brazzers,pornhub|office",
        )
        self.assertEqual(
            ds_browse.scope_for(query="", order="newest", per_page=50),
            "newest|50||",
        )


class BrowseStoreTests(unittest.TestCase):
    def setUp(self):
        _clear_tables()
        adult_nzb.reset_drunkenslug_item_cache(disk=False)

    def test_store_writes_name_release_url_cover_and_meta(self):
        card = _cards([_row(GUID, "Pornhub scene 1080p")])[0]
        result = ds_browse.store_items("newest|50||", [card])
        self.assertEqual(result["stored"], 1)
        self.assertEqual(result["added"], 1)
        with db.get_connection() as conn:
            row = conn.execute(
                "SELECT * FROM ds_browse_items WHERE scope = ? AND guid = ?",
                ("newest|50||", GUID),
            ).fetchone()
        self.assertEqual(row["title"], "Pornhub scene 1080p")
        self.assertEqual(row["release_url"], f"https://drunkenslug.com/details/{GUID}")
        self.assertEqual(
            row["cover_url"],
            f"https://drunkenslug.com/covers/sample/{GUID}_thumb.jpg",
        )
        meta = json.loads(row["meta"])
        self.assertEqual(meta["indexer"], "drunkenslug")
        self.assertEqual(meta["source"], "DrunkenSlug")
        self.assertEqual(meta["poster"]["status"], "found")
        self.assertNotIn("apikey", row["meta"].lower())

    def test_store_is_append_only_and_upserts_the_same_guid(self):
        first_card = _cards([_row(GUID, "First title")])[0]
        ds_browse.store_items("s", [first_card])
        updated_card = _cards([_row(GUID, "Updated title")])[0]
        again = ds_browse.store_items("s", [updated_card, _cards([_row("b" * 40, "Second")])[0]])
        self.assertEqual(again["stored"], 2)
        self.assertEqual(again["added"], 1)
        saved = ds_browse.item_by_guid(GUID)
        self.assertEqual(saved["title"], "Updated title")
        self.assertEqual(saved["cover_url"], f"https://drunkenslug.com/covers/sample/{GUID}_thumb.jpg")
        self.assertEqual(saved["poster"]["source"], "drunkenslug")

    def test_invalid_guids_are_skipped(self):
        card = _cards([_row(GUID)])[0]
        bad = dict(card, nzb_item_id="../../etc/passwd")
        result = ds_browse.store_items("s", [bad, dict(card, title="")])
        self.assertEqual(result["stored"], 0)
        self.assertIsNone(ds_browse.item_by_guid("../../etc/passwd"))

    def test_read_page_orders_by_newest_size_and_grabs(self):
        cards = _cards([
            _row("1" * 40, "Small old", size=10, published="2025-01-01T00:00:00+00:00", grabs=1),
            _row("2" * 40, "Big newest", size=900, published="2026-02-01T00:00:00+00:00", grabs=9),
            _row("3" * 40, "Middle grabbed", size=100, published="2026-01-15T00:00:00+00:00", grabs=50),
        ])
        ds_browse.store_items("s", cards)
        self.assertEqual(
            [row["nzb_item_id"] for row in ds_browse.read_page("s", page=1, per_page=10, order="newest")],
            ["2" * 40, "3" * 40, "1" * 40],
        )
        self.assertEqual(
            [row["nzb_item_id"] for row in ds_browse.read_page("s", page=1, per_page=10, order="size")],
            ["2" * 40, "3" * 40, "1" * 40],
        )
        self.assertEqual(
            [row["nzb_item_id"] for row in ds_browse.read_page("s", page=1, per_page=10, order="grabs")],
            ["3" * 40, "2" * 40, "1" * 40],
        )


class BrowseFeedTests(unittest.TestCase):
    def setUp(self):
        _clear_tables()
        adult_nzb.reset_drunkenslug_item_cache(disk=False)

    def _batch(self, start, count=50, *, published="2026-01-31T00:00:00+00:00"):
        from datetime import datetime, timedelta, timezone

        base = datetime.fromisoformat(published)
        if base.tzinfo is None:
            base = base.replace(tzinfo=timezone.utc)
        rows = [
            _row(
                f"{start + index:040x}",
                f"Release {start + index}",
                published=(
                    base - timedelta(seconds=start + index)
                ).isoformat(timespec="seconds"),
            )
            for index in range(count)
        ]
        return _cards(rows)

    def test_first_page_is_cached_and_the_second_view_skips_the_api(self):
        calls = []

        def fetch(page):
            calls.append(page)
            return self._batch((page - 1) * 50)

        first = ds_browse.browse_feed(
            "newest|50||", page=1, per_page=50, order="newest", fetch=fetch
        )
        self.assertEqual(calls, [1])
        self.assertFalse(first["from_cache"])
        self.assertEqual(len(first["items"]), 50)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["total"], 50)

        def explode(_page):
            raise AssertionError("saved page must not call DrunkenSlug")

        second = ds_browse.browse_feed(
            "newest|50||", page=1, per_page=50, order="newest", fetch=explode
        )
        self.assertTrue(second["from_cache"])
        self.assertEqual(second["fetched_pages"], 0)
        self.assertEqual([row["nzb_item_id"] for row in second["items"]],
                         [row["nzb_item_id"] for row in first["items"]])
        self.assertTrue(second["has_more"])
        self.assertEqual(first["next_page"], 2)
        self.assertEqual(first["last_scan_at"], "")
        self.assertTrue(first["last_fetched"])
        self.assertFalse(first["expired"])

    def test_fetch_new_releases_only_checks_page_one(self):
        calls = []

        def fetch(page):
            calls.append(page)
            return self._batch((page - 1) * 50)

        first = ds_browse.browse_feed(
            "newest|50||", page=1, per_page=50, order="newest", fetch=fetch
        )
        self.assertEqual(calls, [1])
        self.assertEqual(first["total"], 50)

        # Fetch new releases checks page 1 only; the older archive grows only
        # when the user asks for it.
        updated = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=fetch,
            refresh=True,
        )
        self.assertEqual(calls, [1, 1])
        self.assertEqual(updated["fetched_pages"], 1)
        self.assertEqual(updated["fetched_page"], 1)
        self.assertEqual(updated["added"], 0)
        self.assertEqual(updated["covered_pages"], 1)
        self.assertEqual(updated["total"], 50)
        self.assertFalse(updated["from_cache"])
        self.assertTrue(updated["scope_has_more"])
        self.assertEqual(updated["next_page"], 2)
        self.assertEqual(updated["last_scan_at"], "")
        self.assertTrue(updated["last_fetched"])

    def test_fetch_older_appends_the_next_saved_page_and_paging_stays_local(self):
        calls = []

        def fetch(page):
            calls.append(page)
            return self._batch((page - 1) * 50)

        first = ds_browse.browse_feed(
            "newest|50||", page=1, per_page=50, order="newest", fetch=fetch
        )
        self.assertEqual(calls, [1])
        self.assertEqual(first["total"], 50)

        older = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=fetch,
            older=True,
        )
        self.assertEqual(calls, [1, 2])
        self.assertEqual(older["fetched_pages"], 1)
        self.assertEqual(older["fetched_page"], 2)
        self.assertEqual(older["added"], 50)
        self.assertEqual(older["total"], 100)
        self.assertEqual(older["covered_pages"], 2)
        self.assertEqual(older["next_page"], 3)
        self.assertEqual(older["last_fetched"], first["last_fetched"])
        self.assertTrue(older["last_scan_at"])
        self.assertEqual(
            sorted(json.loads(ds_browse.scope_state("newest|50||")["page_sync"])),
            ["1", "2"],
        )
        self.assertEqual(len(older["items"]), 50)
        self.assertEqual(older["items"][0]["nzb_item_id"], f"{0:040x}")
        self.assertIsNotNone(ds_browse.item_by_guid(f"{50:040x}"))

        # Page 2 is read locally, and asking for a page past the saved rows
        # never calls the API: Next stops instead of fetching older releases.
        again = ds_browse.browse_feed(
            "newest|50||",
            page=2,
            per_page=50,
            order="newest",
            fetch=lambda _page: (_ for _ in ()).throw(AssertionError("unexpected fetch")),
        )
        self.assertTrue(again["from_cache"])
        self.assertEqual(len(again["items"]), 50)
        beyond = ds_browse.browse_feed(
            "newest|50||",
            page=3,
            per_page=50,
            order="newest",
            fetch=lambda _page: (_ for _ in ()).throw(AssertionError("unexpected fetch")),
        )
        self.assertEqual(beyond["items"], [])
        self.assertFalse(beyond["has_more"])
        self.assertEqual(calls, [1, 2])

    def test_fetch_older_stops_at_the_last_page_or_the_page_cap(self):
        ds_browse.store_items(
            "newest|50||", self._batch(0), page=1, has_more=False, synced=True
        )
        finished = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=lambda _page: (_ for _ in ()).throw(AssertionError("unexpected fetch")),
            older=True,
        )
        self.assertFalse(finished["scope_has_more"])
        self.assertEqual(finished["fetched_page"], 0)
        self.assertEqual(finished["next_page"], 0)
        self.assertEqual(finished["total"], 50)

        # A feed that already reached the 40-page cap never asks for page 41.
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE ds_browse_state SET pages_fetched = ?, last_has_more = 1 "
                "WHERE scope = ?",
                (ds_browse.BROWSE_MAX_PAGES, "newest|50||"),
            )
        capped = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=lambda _page: (_ for _ in ()).throw(AssertionError("unexpected fetch")),
            older=True,
        )
        self.assertEqual(capped["fetched_page"], 0)
        self.assertEqual(capped["covered_pages"], ds_browse.BROWSE_MAX_PAGES)
        self.assertEqual(capped["next_page"], 0)

    def test_fetch_older_sweeps_the_next_api_page_even_when_rows_repeat(self):
        # The live feed grows at the top, so page 2 can hold releases that are
        # already saved. The scan still advances to page 3 instead of claiming
        # the archive is finished (a stable page number, not a row count).
        ds_browse.store_items(
            "newest|50||", self._batch(0), page=1, has_more=True, synced=True
        )
        calls = []

        def fetch(page):
            calls.append(page)
            return self._batch(0)

        older = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=fetch,
            older=True,
        )
        self.assertEqual(calls, [2])
        self.assertEqual(older["added"], 0)
        self.assertEqual(older["fetched_page"], 2)
        self.assertEqual(older["total"], 50)
        self.assertTrue(older["scope_has_more"])
        self.assertEqual(older["next_page"], 3)

    def test_fetch_older_does_not_make_page_one_look_fresh(self):
        ds_browse.store_items(
            "newest|50||", self._batch(0), page=1, has_more=True, synced=True
        )
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE ds_browse_state SET last_sync_at = ?, new_sync_at = ? "
                "WHERE scope = ?",
                (
                    "2020-01-01T00:00:00+00:00",
                    "2020-01-01T00:00:00+00:00",
                    "newest|50||",
                ),
            )
        older = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=lambda page: self._batch((page - 1) * 50),
            older=True,
        )
        self.assertEqual(older["fetched_page"], 2)
        # The tail has a fresh per-page stamp, but page 1 still needs Fetch new
        # releases before the tab can call the copy fresh.
        self.assertTrue(older["last_scan_at"])
        self.assertTrue(older["expired"])
        self.assertEqual(older["last_fetched"], "2020-01-01T00:00:00+00:00")

    def test_anchor_page_follows_the_saved_release_when_new_rows_arrive(self):
        first = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=lambda _page: self._batch(0),
        )
        anchor = first["items"][10]["nzb_item_id"]
        older = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=lambda _page: self._batch(50),
            older=True,
            anchor=anchor,
        )
        self.assertEqual(older["anchor_page"], 1)
        self.assertEqual(
            ds_browse.page_of_guid(
                "newest|50||", anchor, per_page=50, order="newest"
            ),
            1,
        )

        # Fifty newer releases push the anchored row to page 2; the tab follows
        # the release instead of assuming page 3 still starts with it.
        grown = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=lambda _page: self._batch(1000, published="2026-02-15T00:00:00+00:00"),
            refresh=True,
            anchor=anchor,
        )
        self.assertEqual(grown["added"], 50)
        self.assertEqual(grown["anchor_page"], 2)
        page_two = ds_browse.read_page(
            "newest|50||", page=2, per_page=50, order="newest"
        )
        self.assertIn(anchor, [row["nzb_item_id"] for row in page_two])
        self.assertEqual(
            ds_browse.page_of_guid("newest|50||", "f" * 40, per_page=50, order="newest"),
            0,
        )

    def test_explicit_refresh_ignores_the_ttl_and_keeps_the_saved_rows(self):
        first_batch = self._batch(0)
        ds_browse.store_items(
            "newest|50||", first_batch, page=1, has_more=True, synced=True
        )
        fresh = self._batch(1000, published="2026-02-15T00:00:00+00:00")
        calls = []

        def fetch(page):
            calls.append(page)
            return fresh

        # The saved copy is still inside the TTL, so only the explicit refresh
        # flag forces a DrunkenSlug call.
        cached = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=lambda _page: (_ for _ in ()).throw(AssertionError("unexpected fetch")),
        )
        self.assertTrue(cached["from_cache"])
        refreshed = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=fetch,
            refresh=True,
        )
        self.assertEqual(calls, [1])
        self.assertEqual(refreshed["fetched_pages"], 1)
        self.assertFalse(refreshed["from_cache"])
        self.assertEqual(refreshed["total"], 100)
        self.assertEqual(refreshed["items"][0]["nzb_item_id"], f"{1000:040x}")
        self.assertIsNotNone(ds_browse.item_by_guid(f"{0:040x}"))

    def test_stale_copy_is_served_until_update_is_requested(self):
        old_cards = self._batch(0, published="2026-01-15T00:00:00+00:00")
        ds_browse.store_items(
            "newest|50||", old_cards, page=1, has_more=True, synced=True
        )
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE ds_browse_state SET last_sync_at = ?, new_sync_at = ? "
                "WHERE scope = ?",
                (
                    "2020-01-01T00:00:00+00:00",
                    "2020-01-01T00:00:00+00:00",
                    "newest|50||",
                ),
            )
        fresh = self._batch(1000, published="2026-02-15T00:00:00+00:00")
        calls = []

        def fetch(page):
            calls.append(page)
            return fresh

        # Opening the tab (or pressing Refresh) reads the saved page even when
        # it is older than the TTL; only Fetch new releases spends an API call.
        cached = ds_browse.browse_feed(
            "newest|50||", page=1, per_page=50, order="newest", fetch=fetch
        )
        self.assertEqual(calls, [])
        self.assertTrue(cached["from_cache"])
        self.assertTrue(cached["expired"])
        self.assertEqual(len(cached["items"]), 50)

        refreshed = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=fetch,
            refresh=True,
        )
        self.assertEqual(calls, [1])
        self.assertEqual(refreshed["fetched_page"], 1)
        self.assertEqual(refreshed["total"], 100)
        self.assertEqual(refreshed["items"][0]["nzb_item_id"], f"{1000:040x}")
        self.assertFalse(refreshed["expired"])
        # The old rows are still in the table and findable by guid.
        self.assertIsNotNone(ds_browse.item_by_guid(f"{0:040x}"))

    def test_fetch_failure_keeps_the_saved_page(self):
        ds_browse.store_items(
            "newest|50||", self._batch(0), page=1, has_more=True, synced=True
        )
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE ds_browse_state SET last_sync_at = ? WHERE scope = ?",
                ("2020-01-01T00:00:00+00:00", "newest|50||"),
            )

        def fail(_page):
            raise RuntimeError("upstream down")

        result = ds_browse.browse_feed(
            "newest|50||",
            page=1,
            per_page=50,
            order="newest",
            fetch=fail,
            refresh=True,
        )
        self.assertTrue(result["stale"])
        self.assertEqual(len(result["items"]), 50)
        self.assertIn("upstream down", ds_browse.scope_state("newest|50||")["last_error"])

    def test_fetch_failure_with_no_saved_page_raises(self):
        with self.assertRaises(RuntimeError):
            ds_browse.browse_feed(
                "newest|50||",
                page=1,
                per_page=50,
                order="newest",
                fetch=lambda _page: (_ for _ in ()).throw(RuntimeError("upstream down")),
            )


class _FakeCoverResponse:
    def __init__(self, body=b"\xff\xd8" + b"x" * 400, status=200, content_type="image/jpeg"):
        self.status_code = status
        self.headers = {"Content-Type": content_type}
        self._body = body
        self.closed = False

    def iter_content(self, _size=65536):
        yield self._body

    def close(self):
        self.closed = True


class CoverCacheTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        cache_patch = patch.object(db, "CACHE_DIR", self.tmp.name)
        cache_patch.start()
        self.addCleanup(cache_patch.stop)
        _clear_tables()

    def test_cache_cover_writes_the_proxy_cache_file_without_an_api_key(self):
        url = f"https://drunkenslug.com/covers/sample/{GUID}_thumb.jpg"
        response = _FakeCoverResponse()
        with patch.object(ds_browse._COVER_HTTP, "get", return_value=response) as get:
            path = ds_browse._cache_cover(url)
        expected_dir = os.path.join(self.tmp.name, "discover_posters")
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        self.assertEqual(path, os.path.join(expected_dir, f"{digest}.jpg"))
        self.assertTrue(os.path.isfile(path))
        self.assertGreater(os.path.getsize(path), 256)
        self.assertTrue(response.closed)
        called_url = get.call_args.args[0]
        self.assertEqual(called_url, url)
        self.assertNotIn("apikey", called_url.lower())
        self.assertEqual(get.call_args.kwargs["allow_redirects"], False)
        # A saved cover is reused without another network request.
        with patch.object(ds_browse._COVER_HTTP, "get", side_effect=AssertionError("refetch")):
            self.assertEqual(ds_browse._cache_cover(url), path)

    def test_poster_proxy_serves_the_warmed_cover_without_a_network_call(self):
        """The warmed file must match the proxy's cache key, or the card still misses."""
        import app as app_module
        import requests

        url = f"https://drunkenslug.com/covers/sample/{GUID}_thumb.jpg"
        with patch.object(ds_browse._COVER_HTTP, "get", return_value=_FakeCoverResponse()):
            path = ds_browse._cache_cover(url)
        self.assertTrue(os.path.isfile(path))
        client = app_module.app.test_client()
        with patch(
            "routes_discovery.meta_eng._poster_url_is_public", return_value=(True, "")
        ), patch.object(
            requests.Session, "get", side_effect=AssertionError("proxy must not fetch")
        ):
            res = client.get("/api/discover/poster-proxy", query_string={"url": url})
        try:
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.mimetype, "image/jpeg")
            body = res.get_data()
        finally:
            res.close()
        self.assertEqual(len(body), 402)

    def test_cover_cache_only_accepts_public_drunkenslug_hosts(self):
        for url in (
            "http://drunkenslug.com/covers/sample/x_thumb.jpg",
            "https://evil.example/covers/sample/x_thumb.jpg",
            "https://drunkenslug.com.evil.example/cover.jpg",
            "",
        ):
            with self.subTest(url=url):
                self.assertFalse(ds_browse._is_drunkenslug_cover(url))
                with patch.object(ds_browse._COVER_HTTP, "get") as get:
                    self.assertEqual(ds_browse._cache_cover(url), "")
                get.assert_not_called()

    def test_cover_cache_rejects_non_image_or_tiny_responses(self):
        url = f"https://drunkenslug.com/covers/sample/{GUID}_thumb.jpg"
        for response in (
            _FakeCoverResponse(content_type="text/html"),
            _FakeCoverResponse(body=b"tiny"),
            _FakeCoverResponse(status=404),
        ):
            with self.subTest(response=response):
                with patch.object(ds_browse._COVER_HTTP, "get", return_value=response):
                    self.assertEqual(ds_browse._cache_cover(url), "")
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "discover_posters", "x")))

    def test_enqueue_warms_only_public_uncached_covers_when_enabled(self):
        queue_stub = queue.Queue()
        pending = set()
        started = []

        def fake_start():
            started.append(True)

        urls = [
            f"https://drunkenslug.com/covers/sample/{GUID}_thumb.jpg",
            "https://evil.example/cover.jpg",
        ]
        with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}), \
                patch.object(ds_browse, "_COVER_QUEUE", queue_stub), \
                patch.object(ds_browse, "_COVER_PENDING", pending), \
                patch.object(ds_browse, "_start_cover_worker", side_effect=fake_start):
            ds_browse._enqueue_covers(urls)
        self.assertEqual(started, [True])
        self.assertEqual(queue_stub.qsize(), 1)
        self.assertEqual(queue_stub.get_nowait(), urls[0])
        self.assertIn(urls[0], pending)


class BrowseRouteCacheTests(unittest.TestCase):
    def setUp(self):
        _clear_tables()
        adult_nzb.reset_drunkenslug_item_cache(disk=False)

    def test_route_reuses_the_saved_page_and_never_returns_the_key(self):
        import app as app_module

        rows = [
            _row(f"{index:040x}", f"Route release {index}")
            for index in range(50)
        ]
        client = app_module.app.test_client()
        settings = {"drunkenslug_api_key": "k" * 32}
        with patch("database_manager.get_settings", return_value=settings), \
                patch.object(disc_idx, "search_drunkenslug", return_value=rows) as spy:
            first = client.get("/api/discovery/drunkenslug/browse?page=1&per_page=50&order=newest")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(len(first.get_json()["items"]), 50)
        self.assertNotIn("k" * 32, first.get_data(as_text=True))

        with patch("database_manager.get_settings", return_value=settings), \
                patch.object(
                    disc_idx,
                    "search_drunkenslug",
                    side_effect=AssertionError("saved page must not call DrunkenSlug"),
                ):
            second = client.get("/api/discovery/drunkenslug/browse?page=1&per_page=50&order=newest")
        self.assertEqual(second.status_code, 200)
        self.assertEqual(
            [item["nzb_item_id"] for item in second.get_json()["items"]],
            [item["nzb_item_id"] for item in first.get_json()["items"]],
        )
        self.assertNotIn("k" * 32, second.get_data(as_text=True))

    def test_route_reports_saved_listing_count_and_cache_flags(self):
        # The DrunkenSlug tab prints a listing count and whether the page came
        # from the local table; both fields are additive to the browse payload.
        import app as app_module

        rows = [
            _row(f"{index:040x}", f"Count release {index}")
            for index in range(50)
        ]
        client = app_module.app.test_client()
        settings = {"drunkenslug_api_key": "k" * 32}
        with patch("database_manager.get_settings", return_value=settings), \
                patch.object(disc_idx, "search_drunkenslug", return_value=rows):
            first = client.get("/api/discovery/drunkenslug/browse?page=1&per_page=50&order=newest")
            second = client.get("/api/discovery/drunkenslug/browse?page=1&per_page=50&order=newest")
        first_body = first.get_json()
        second_body = second.get_json()
        self.assertEqual(first_body["total"], 50)
        self.assertEqual(first_body["covered_pages"], 1)
        self.assertFalse(first_body["from_cache"])
        self.assertFalse(first_body["stale"])
        self.assertEqual(second_body["total"], 50)
        self.assertEqual(second_body["covered_pages"], 1)
        self.assertTrue(second_body["from_cache"])

    def test_route_reports_the_saved_total_not_just_the_page_in_hand(self):
        # Regression: a 149-row table used to render "Showing 1-50 of 50
        # loaded listings" because the UI counted the page it held. The route
        # must report every saved row in the scope.
        import app as app_module

        scope = "newest|50||"
        for page in (1, 2, 3):
            ds_browse.store_items(
                scope,
                [
                    _row(f"{page * 100 + index:040x}", f"Saved release {page}-{index}")
                    for index in range(50)
                ],
                page=page,
                has_more=page < 3,
                synced=True,
            )
        client = app_module.app.test_client()
        settings = {"drunkenslug_api_key": "k" * 32}
        with patch("database_manager.get_settings", return_value=settings), \
                patch.object(
                    disc_idx,
                    "search_drunkenslug",
                    side_effect=AssertionError("saved scope must not call DrunkenSlug"),
                ):
            res = client.get("/api/discovery/drunkenslug/browse?page=1&per_page=50&order=newest")
        body = res.get_json()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(len(body["items"]), 50)
        self.assertEqual(body["total"], 150)
        self.assertEqual(body["covered_pages"], 3)
        self.assertTrue(body["from_cache"])

    def test_route_fetches_new_releases_then_older_and_keeps_paging_local(self):
        import app as app_module

        calls = []

        def fake_search(keyword, **kwargs):
            offset = int(kwargs.get("offset") or 0)
            calls.append(offset)
            return [
                _row(f"{offset + index:040x}", f"Route release {offset + index}")
                for index in range(50)
            ]

        client = app_module.app.test_client()
        settings = {"drunkenslug_api_key": "k" * 32}
        with patch("database_manager.get_settings", return_value=settings), \
                patch.object(disc_idx, "search_drunkenslug", side_effect=fake_search):
            page1 = client.get("/api/discovery/drunkenslug/browse?page=1&per_page=50&order=newest")
            updated = client.get(
                "/api/discovery/drunkenslug/browse?page=1&per_page=50&order=newest&refresh=1"
            )
            older = client.get(
                "/api/discovery/drunkenslug/browse?page=1&per_page=50&order=newest&older=1"
            )
            page2 = client.get("/api/discovery/drunkenslug/browse?page=2&per_page=50&order=newest")
            page2_again = client.get(
                "/api/discovery/drunkenslug/browse?page=2&per_page=50&order=newest"
            )
        # The first load and Fetch new releases both read offset 0; Fetch older
        # appends offset 50. Paging itself is local.
        self.assertEqual(calls, [0, 0, 50])
        self.assertEqual(len(page1.get_json()["items"]), 50)
        self.assertEqual(updated.get_json()["fetched_page"], 1)
        self.assertEqual(updated.get_json()["added"], 0)
        self.assertEqual(updated.get_json()["total"], 50)
        self.assertEqual(older.get_json()["fetched_page"], 2)
        self.assertEqual(older.get_json()["added"], 50)
        self.assertEqual(older.get_json()["total"], 100)
        # Fetch older advances the API scan page; the tab pages the saved rows.
        self.assertEqual(older.get_json()["next_page"], 3)
        self.assertTrue(older.get_json()["last_scan_at"])
        self.assertEqual(len(page2.get_json()["items"]), 50)
        self.assertEqual(
            page2.get_json()["items"][0]["nzb_item_id"],
            page2_again.get_json()["items"][0]["nzb_item_id"],
        )
        self.assertEqual(page2.get_json()["offset"], 50)

        anchor = page1.get_json()["items"][5]["nzb_item_id"]
        expected_anchor_page = ds_browse.page_of_guid(
            "newest|50||", anchor, per_page=50, order="newest"
        )
        with patch("database_manager.get_settings", return_value=settings), \
                patch.object(
                    disc_idx,
                    "search_drunkenslug",
                    side_effect=AssertionError("anchor read must stay local"),
                ):
            anchored = client.get(
                f"/api/discovery/drunkenslug/browse?page=2&per_page=50&order=newest&anchor={anchor}"
            )
        self.assertGreater(expected_anchor_page, 0)
        self.assertEqual(anchored.get_json()["anchor_page"], expected_anchor_page)
        self.assertEqual(anchored.get_json()["next_page"], 3)

    def test_route_forwards_refresh_and_older_and_caps_an_extreme_page(self):
        import app as app_module

        client = app_module.app.test_client()
        settings = {"drunkenslug_api_key": "k" * 32}
        payload = {
            "items": [],
            "has_more": False,
            "total": 0,
            "covered_pages": 0,
            "from_cache": True,
            "stale": False,
        }
        with patch("database_manager.get_settings", return_value=settings), \
                patch.object(ds_browse, "browse_feed", return_value=payload) as feed:
            res = client.get(
                "/api/discovery/drunkenslug/browse?page=9999&per_page=50&order=newest&refresh=1"
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(feed.call_args.kwargs["page"], 40)
        self.assertTrue(feed.call_args.kwargs["refresh"])
        self.assertFalse(feed.call_args.kwargs["older"])
        self.assertEqual(feed.call_args.kwargs["anchor"], "")
        with patch("database_manager.get_settings", return_value=settings), \
                patch.object(ds_browse, "browse_feed", return_value=payload) as feed:
            res = client.get(
                "/api/discovery/drunkenslug/browse?page=1&per_page=50&order=newest&older=1"
                f"&anchor={GUID}"
            )
        self.assertEqual(res.status_code, 200)
        self.assertFalse(feed.call_args.kwargs["refresh"])
        self.assertTrue(feed.call_args.kwargs["older"])
        self.assertEqual(feed.call_args.kwargs["anchor"], GUID)


class BrowseStampsAndRotationTests(unittest.TestCase):
    def setUp(self):
        _clear_tables()
        adult_nzb.reset_drunkenslug_item_cache(disk=False)

    def test_page_fetch_stamp_tracks_the_shown_page_not_page_one(self):
        ds_browse.store_items(
            "newest|50||",
            _cards([_row("1" * 40, "Older release", published="2026-01-01T00:00:00+00:00")]),
            page=2,
            has_more=True,
            synced=True,
        )
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE ds_browse_items SET updated_at = ? WHERE guid = ?",
                ("2026-01-01T00:00:00+00:00", "1" * 40),
            )
        ds_browse.store_items(
            "newest|50||",
            _cards([_row("2" * 40, "Newer release", published="2026-02-01T00:00:00+00:00")]),
            page=1,
            has_more=False,
            synced=True,
        )
        page_one = ds_browse.browse_feed(
            "newest|50||", page=1, per_page=1, order="newest",
            fetch=lambda _page: (_ for _ in ()).throw(AssertionError("cached")),
        )
        page_two = ds_browse.browse_feed(
            "newest|50||", page=2, per_page=1, order="newest",
            fetch=lambda _page: (_ for _ in ()).throw(AssertionError("cached")),
        )
        self.assertNotEqual(page_one["page_fetched_at"], "2026-01-01T00:00:00+00:00")
        self.assertEqual(page_two["page_fetched_at"], "2026-01-01T00:00:00+00:00")

    def test_added_ids_lists_only_rows_new_to_the_scope(self):
        first = _cards([_row(f"{index:040x}", f"Release {index}") for index in range(2)])
        stored = ds_browse.store_items("newest|50||", first, page=1, has_more=True)
        self.assertEqual(stored["added_ids"], [f"{0:040x}", f"{1:040x}"])
        second = _cards([
            _row(f"{1:040x}", "Release 1"),
            _row(f"{2:040x}", "Release 2"),
        ])
        again = ds_browse.store_items("newest|50||", second, page=1, has_more=True)
        self.assertEqual(again["added"], 1)
        self.assertEqual(again["added_ids"], [f"{2:040x}"])

    def test_trim_scope_keeps_the_newest_rows_when_over_window(self):
        cards = _cards([
            _row("1" * 40, "Oldest", published="2026-01-01T00:00:00+00:00"),
            _row("2" * 40, "Middle", published="2026-02-01T00:00:00+00:00"),
            _row("3" * 40, "Newest", published="2026-03-01T00:00:00+00:00"),
        ])
        ds_browse.store_items("newest|50||", cards)
        with db.get_connection() as conn:
            removed = ds_browse._trim_scope(conn, "newest|50||", 2)
            left = {
                row["guid"]
                for row in conn.execute(
                    "SELECT guid FROM ds_browse_items WHERE scope = ?", ("newest|50||",)
                ).fetchall()
            }
        self.assertEqual(removed, 1)
        self.assertEqual(left, {"2" * 40, "3" * 40})

    def test_prune_scopes_rotates_old_and_excess_scopes_but_keeps_the_active_one(self):
        for scope in ("old|50||", "older|50||", "keep|50||"):
            ds_browse.store_items(
                scope,
                _cards([_row(GUID, f"Title {scope}")]),
                page=1,
                has_more=False,
            )
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE ds_browse_state SET last_sync_at = ? WHERE scope = ?",
                ("2026-08-01T00:00:00+00:00", "old|50||"),
            )
            conn.execute(
                "UPDATE ds_browse_state SET last_sync_at = ? WHERE scope = ?",
                ("2020-01-01T00:00:00+00:00", "older|50||"),
            )
            conn.execute(
                "UPDATE ds_browse_state SET last_sync_at = ? WHERE scope = ?",
                ("2026-12-20T00:00:00+00:00", "keep|50||"),
            )
        result = ds_browse.prune_scopes(max_scopes=1, max_age_days=90, keep="keep|50||")
        self.assertIn("old|50||", result["scopes"])
        self.assertIn("older|50||", result["scopes"])
        self.assertNotIn("keep|50||", result["scopes"])
        with db.get_connection() as conn:
            remaining = {
                row["scope"]
                for row in conn.execute("SELECT scope FROM ds_browse_state").fetchall()
            }
            rows = {
                row["scope"]
                for row in conn.execute("SELECT DISTINCT scope FROM ds_browse_items").fetchall()
            }
        self.assertEqual(remaining, {"keep|50||"})
        self.assertEqual(rows, {"keep|50||"})


FNS_404_GUID = "019647c471748767e64a634d0b8e6c0261eedd6b"
FNS_200_GUID = "203ced8a7c9cfb2f29a915171536c1f827e2382d"


class CoverFallbackTests(unittest.TestCase):
    """Cover matching and the 404 negative cache for DrunkenSlug Browse."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        cache_patch = patch.object(db, "CACHE_DIR", self.tmp.name)
        cache_patch.start()
        self.addCleanup(cache_patch.stop)
        _clear_tables()
        self._reset_cover_sweep()
        self.addCleanup(self._reset_cover_sweep)

    def _reset_cover_sweep(self):
        with ds_browse._COVER_SWEEP_LOCK:
            ds_browse._COVER_SWEEP.update({
                "running": False,
                "stop_requested": False,
                "total": 0,
                "done": 0,
                "cached": 0,
                "missing": 0,
                "failed": 0,
                "batch": 0,
                "remaining": 0,
                "started_at": "",
                "finished_at": "",
                "error": "",
            })
        ds_browse._COVER_SWEEP_STOP.clear()

    def _cover_url(self, guid):
        return f"https://drunkenslug.com/covers/sample/{guid}_thumb.jpg"

    def _cache_cover_file(self, guid):
        cache_dir = os.path.join(self.tmp.name, "discover_posters")
        os.makedirs(cache_dir, exist_ok=True)
        url = self._cover_url(guid)
        digest = hashlib.sha256(url.encode("utf-8")).hexdigest()[:24]
        path = os.path.join(cache_dir, f"{digest}.jpg")
        with open(path, "wb") as handle:
            handle.write(b"\xff\xd8" + b"x" * 400)
        return url

    def test_upload_identity_uses_a_strict_code_and_the_full_title_key(self):
        self.assertEqual(ds_browse.upload_code("FNS-288"), "FNS-288")
        self.assertEqual(ds_browse.upload_code("FNS.288.1080p"), "FNS-288")
        self.assertEqual(ds_browse.upload_code("WKED.008.1080p"), "WKED-008")
        self.assertEqual(
            ds_browse.upload_code("FC2.PPV.5026640.*65%.OFF.for.first.time"),
            "FC2-PPV-5026640",
        )
        # A resolution or year is not a production code.
        self.assertEqual(ds_browse.upload_code("The.1080p.Release"), "")
        self.assertEqual(ds_browse.upload_code("Studio.2024.Scene"), "")
        # A site date right after the name is not a code either.
        self.assertEqual(
            ds_browse.upload_code("ATKExotics.26.12.22.Kate.Legend.XXX.1080p"), ""
        )
        self.assertEqual(
            ds_browse.upload_code("Milfty.26.12.21.Bunny.Madison.XXX.2160p"), ""
        )
        # Three-token titles are too short to pair unrelated uploads.
        self.assertEqual(ds_browse.upload_title_key("ABMEA JHO A"), "")
        self.assertFalse(
            ds_browse.is_upload_sibling(
                ds_browse.upload_identity("ABMEA JHO A"),
                ds_browse.upload_identity("ABMEA JHO A"),
            )
        )
        left = ds_browse.upload_identity("Studio Name Scene Alpha 1080p")
        right = ds_browse.upload_identity("Studio Name Scene Alpha 2160p")
        self.assertEqual(left[1], right[1])
        self.assertTrue(ds_browse.is_upload_sibling(left, right))
        # A shared uploader prefix is not a shared release.
        self.assertFalse(
            ds_browse.is_upload_sibling(
                ds_browse.upload_identity(
                    'ABMEA JHO A TTP All Natural MILF [00/11] - "All Natural MILF.nzb"'
                ),
                ds_browse.upload_identity(
                    'ABMEA JHO A TTP Amateurs In Heat 6 [00/15] - "Amateurs In Heat 6.nzb"'
                ),
            )
        )
        # Two different production codes never pair even with similar text.
        self.assertFalse(
            ds_browse.is_upload_sibling(
                ds_browse.upload_identity("AAA-111 Scene One 1080p"),
                ds_browse.upload_identity("BBB-222 Scene One 1080p"),
            )
        )

    def test_negative_cover_cache_expires_after_ttl_and_skips_warming(self):
        url = self._cover_url(FNS_404_GUID)
        ds_browse.mark_cover_missing(FNS_404_GUID)
        self.assertTrue(ds_browse.cover_missing(FNS_404_GUID))
        queue_stub = queue.Queue()
        with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}), \
                patch.object(ds_browse, "_COVER_QUEUE", queue_stub), \
                patch.object(ds_browse, "_start_cover_worker", side_effect=AssertionError("start")):
            ds_browse._enqueue_covers([url])
        self.assertEqual(queue_stub.qsize(), 0)
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE ds_cover_status SET checked_at = ? WHERE guid = ?",
                ("2020-01-01T00:00:00+00:00", FNS_404_GUID),
            )
        self.assertFalse(ds_browse.cover_missing(FNS_404_GUID))

    def test_cache_cover_404_is_remembered_and_not_retried(self):
        url = self._cover_url(FNS_404_GUID)
        response = _FakeCoverResponse(status=404, body=b"x" * 18307)
        with patch.object(ds_browse._COVER_HTTP, "get", return_value=response) as get:
            self.assertEqual(ds_browse._cache_cover(url), "")
        url_calls = [
            call for call in get.call_args_list
            if call.args and call.args[0] == url
        ]
        self.assertEqual(len(url_calls), 1)
        self.assertTrue(ds_browse.cover_missing(FNS_404_GUID))
        with patch.object(ds_browse._COVER_HTTP, "get", side_effect=AssertionError("retry")):
            self.assertEqual(ds_browse._cache_cover(url), "")

    def test_cached_sibling_cover_is_offered_only_for_a_missing_main_cover(self):
        scope = "newest|50||"
        ds_browse.store_items(
            scope,
            _cards([
                _row(FNS_404_GUID, "FNS-288", published="2026-12-22T19:55:32+00:00"),
                _row(FNS_200_GUID, "FNS.288.1080p", published="2026-12-22T19:19:02+00:00"),
            ]),
            page=1,
            has_more=False,
        )
        sibling_url = self._cache_cover_file(FNS_200_GUID)
        ds_browse.mark_cover_missing(FNS_404_GUID)

        feed = ds_browse.browse_feed(
            scope, page=1, per_page=50, order="newest",
            fetch=lambda _page: (_ for _ in ()).throw(AssertionError("cached")),
        )
        by_guid = {item["nzb_item_id"]: item for item in feed["items"]}
        target = by_guid[FNS_404_GUID]
        self.assertEqual(target["fallback_cover_url"], sibling_url)
        self.assertTrue(target["poster_missing"])
        self.assertEqual(target["upload_sibling_count"], 1)
        self.assertEqual(target["cover_url"], self._cover_url(FNS_404_GUID))
        self.assertNotIn("fallback_cover_url", by_guid[FNS_200_GUID])
        # Both uploads stay separate rows in the saved table.
        self.assertEqual(len(feed["items"]), 2)

        detail = ds_browse.item_by_guid(FNS_404_GUID)
        self.assertEqual(detail["poster"]["source"], "drunkenslug-sibling")
        self.assertEqual(detail["poster"]["url"], sibling_url)
        self.assertEqual(
            [row["nzb_item_id"] for row in detail["upload_siblings"]],
            [FNS_200_GUID],
        )
        sibling_detail = ds_browse.item_by_guid(FNS_200_GUID)
        self.assertEqual(sibling_detail["poster"]["source"], "drunkenslug")
        self.assertEqual(sibling_detail["upload_siblings"][0]["nzb_item_id"], FNS_404_GUID)

    def test_missing_main_cover_without_sibling_has_no_fallback(self):
        scope = "newest|50||"
        ds_browse.store_items(
            scope,
            _cards([_row(FNS_404_GUID, "FNS-288")]),
            page=1,
        )
        ds_browse.mark_cover_missing(FNS_404_GUID)
        item = ds_browse.item_by_guid(FNS_404_GUID)
        self.assertNotIn("fallback_cover_url", item)
        self.assertTrue(item["poster_missing"])
        self.assertEqual(item["poster"]["status"], "missing")
        self.assertEqual(item["poster"]["source"], "drunkenslug")
        self.assertEqual(item["upload_siblings"], [])
        feed = ds_browse.browse_feed(
            scope, page=1, per_page=50, order="newest",
            fetch=lambda _page: (_ for _ in ()).throw(AssertionError("cached")),
        )
        self.assertNotIn("fallback_cover_url", feed["items"][0])

    def test_three_token_title_never_borrows_a_sibling_cover(self):
        scope = "newest|50||"
        other = "b" * 40
        ds_browse.store_items(
            scope,
            _cards([
                _row(FNS_404_GUID, "ABMEA JHO A"),
                _row(other, "ABMEA JHO A"),
            ]),
            page=1,
        )
        self._cache_cover_file(other)
        ds_browse.mark_cover_missing(FNS_404_GUID)
        item = ds_browse.item_by_guid(FNS_404_GUID)
        self.assertNotIn("fallback_cover_url", item)
        self.assertEqual(item["upload_sibling_count"], 0)

    def test_cached_main_cover_is_never_replaced_by_a_sibling(self):
        scope = "newest|50||"
        ds_browse.store_items(
            scope,
            _cards([
                _row(FNS_404_GUID, "FNS-288"),
                _row(FNS_200_GUID, "FNS.288.1080p"),
            ]),
            page=1,
        )
        self._cache_cover_file(FNS_404_GUID)
        self._cache_cover_file(FNS_200_GUID)
        ds_browse.mark_cover_missing(FNS_404_GUID)
        item = ds_browse.item_by_guid(FNS_404_GUID)
        self.assertNotIn("fallback_cover_url", item)
        self.assertEqual(item["poster"]["source"], "drunkenslug")
        self.assertEqual(item["poster"]["status"], "found")

    def test_sources_route_returns_the_sibling_cover_for_the_detail_sheet(self):
        import app as app_module

        scope = "newest|50||"
        ds_browse.store_items(
            scope,
            _cards([
                _row(FNS_404_GUID, "FNS-288"),
                _row(FNS_200_GUID, "FNS.288.1080p"),
            ]),
            page=1,
        )
        sibling_url = self._cache_cover_file(FNS_200_GUID)
        ds_browse.mark_cover_missing(FNS_404_GUID)
        client = app_module.app.test_client()
        with patch("database_manager.get_settings", return_value={}), \
                patch("routes_adult._ds_source_rate_allowed", return_value=True):
            res = client.get(
                f"/api/adult/drunkenslug/sources?guid={FNS_404_GUID}"
            )
        body = res.get_json()
        self.assertEqual(res.status_code, 200)
        self.assertEqual(body["item"]["poster"]["source"], "drunkenslug-sibling")
        self.assertEqual(body["item"]["poster"]["url"], sibling_url)
        self.assertEqual(body["item"]["fallback_cover_url"], sibling_url)
        self.assertTrue(body["item"]["poster_missing"])
        self.assertEqual(
            body["item"]["upload_siblings"][0]["nzb_item_id"], FNS_200_GUID
        )

    def test_poster_proxy_remembers_a_drunkenslug_404(self):
        import app as app_module
        import dns_pin

        class _Upstream:
            status_code = 404
            headers = {}
            closed = False

            def close(self):
                self.closed = True

        upstream = _Upstream()
        client = app_module.app.test_client()
        url = self._cover_url(FNS_404_GUID)
        with patch(
            "routes_discovery.meta_eng._poster_url_is_public",
            return_value=(True, ""),
        ), patch.object(
            dns_pin, "host_is_pinned", return_value=False
        ), patch.object(
            dns_pin, "fetch_response", return_value=upstream
        ) as fetch:
            res = client.get(
                "/api/discover/poster-proxy", query_string={"url": url}
            )
        self.assertEqual(res.status_code, 404)
        self.assertEqual(fetch.call_count, 1)
        self.assertTrue(upstream.closed)
        self.assertTrue(ds_browse.cover_missing(FNS_404_GUID))

    def test_sibling_rows_mark_which_upload_has_a_cached_cover(self):
        scope = "newest|50||"
        ds_browse.store_items(
            scope,
            _cards([
                _row(FNS_404_GUID, "FNS-288"),
                _row(FNS_200_GUID, "FNS.288.1080p"),
            ]),
            page=1,
        )
        self._cache_cover_file(FNS_200_GUID)
        ds_browse.mark_cover_missing(FNS_404_GUID)

        detail = ds_browse.item_by_guid(FNS_404_GUID)
        sibling = detail["upload_siblings"][0]
        self.assertEqual(sibling["nzb_item_id"], FNS_200_GUID)
        self.assertEqual(sibling["cover_status"], "cached")
        self.assertFalse(sibling["poster_missing"])
        self.assertEqual(sibling["poster"]["status"], "found")
        self.assertEqual(sibling["category"], "XXX")
        self.assertEqual(
            sibling["release_url"],
            ds_browse.adult_ds_catalog.release_url_for_guid(FNS_200_GUID),
        )

        other = ds_browse.item_by_guid(FNS_200_GUID)
        back = other["upload_siblings"][0]
        self.assertEqual(back["nzb_item_id"], FNS_404_GUID)
        self.assertEqual(back["cover_status"], "missing")
        self.assertTrue(back["poster_missing"])
        self.assertEqual(back["poster"]["status"], "missing")

    def test_backfill_scope_queues_only_unchecked_covers_once(self):
        scope = "newest|50||"
        third = "c" * 40
        ds_browse.store_items(
            scope,
            _cards([
                _row(FNS_404_GUID, "FNS-288"),
                _row(FNS_200_GUID, "FNS.288.1080p"),
                _row(third, "Other.Scene.Name.Here.1080p"),
            ]),
            page=1,
        )
        self._cache_cover_file(FNS_200_GUID)
        ds_browse.mark_cover_missing(FNS_404_GUID)
        ds_browse._COVER_BACKFILL_SEEN.clear()
        self.addCleanup(ds_browse._COVER_BACKFILL_SEEN.clear)
        queue_stub = queue.Queue()
        started = []
        with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}), \
                patch.object(ds_browse, "_COVER_QUEUE", queue_stub), \
                patch.object(ds_browse, "_COVER_PENDING", set()), \
                patch.object(
                    ds_browse, "_start_cover_worker",
                    side_effect=lambda: started.append(True),
                ):
            queued = ds_browse.backfill_scope_covers(scope)
            again = ds_browse.backfill_scope_covers(scope)
        self.assertEqual(queued, 1)
        self.assertEqual(again, 0)
        self.assertEqual(queue_stub.qsize(), 1)
        self.assertEqual(queue_stub.get_nowait(), self._cover_url(third))
        self.assertEqual(started, [True])

    def test_retry_cover_clears_the_negative_entry_and_caches_the_file(self):
        scope = "newest|50||"
        ds_browse.store_items(
            scope, _cards([_row(FNS_404_GUID, "FNS-288")]), page=1
        )
        ds_browse.mark_cover_missing(FNS_404_GUID)
        self.assertTrue(ds_browse.cover_missing(FNS_404_GUID))
        with patch.object(ds_browse._COVER_HTTP, "get", return_value=_FakeCoverResponse()):
            result = ds_browse.retry_cover(FNS_404_GUID)
        self.assertTrue(result["ok"])
        self.assertTrue(result["cached"])
        self.assertFalse(result["poster_missing"])
        self.assertFalse(ds_browse.cover_missing(FNS_404_GUID))
        self.assertTrue(
            ds_browse._cached_cover_path(self._cover_url(FNS_404_GUID))
        )
        self.assertEqual(result["item"]["poster"]["status"], "found")

    def test_retry_cover_records_a_fresh_404(self):
        scope = "newest|50||"
        ds_browse.store_items(
            scope, _cards([_row(FNS_404_GUID, "FNS-288")]), page=1
        )
        ds_browse.mark_cover_missing(FNS_404_GUID)
        response = _FakeCoverResponse(status=404, body=b"x" * 18307)
        with patch.object(ds_browse._COVER_HTTP, "get", return_value=response):
            result = ds_browse.retry_cover(FNS_404_GUID)
        self.assertTrue(result["ok"])
        self.assertFalse(result["cached"])
        self.assertTrue(result["poster_missing"])
        self.assertTrue(ds_browse.cover_missing(FNS_404_GUID))
        self.assertTrue(result["item"]["poster_missing"])
        # The cleared entry keeps its history so a repeated 404 ranks lower.
        self.assertEqual(ds_browse._cover_missing_tries(FNS_404_GUID), 2)

    def test_cover_status_counts_and_prune_keep_the_health_numbers_honest(self):
        scope = "newest|50||"
        third = "d" * 40
        ds_browse.store_items(
            scope,
            _cards([
                _row(FNS_404_GUID, "FNS-288"),
                _row(FNS_200_GUID, "FNS.288.1080p"),
                _row(third, "Other.Scene.Name.Here.1080p"),
            ]),
            page=1,
        )
        self._cache_cover_file(FNS_200_GUID)
        ds_browse.mark_cover_missing(FNS_404_GUID)
        counts = ds_browse.cover_status_counts()
        self.assertEqual(
            counts,
            {
                "rows": 3, "cached": 1, "missing": 2,
                "unchecked": 1, "not_found": 1,
            },
        )
        ds_browse.mark_cover_missing(third)
        counts = ds_browse.cover_status_counts()
        self.assertEqual(counts["unchecked"], 0)
        self.assertEqual(counts["not_found"], 2)
        # An expired 404 counts as unchecked again; the read-only health check
        # never deletes the row itself.
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE ds_cover_status SET checked_at = ? WHERE guid = ?",
                ("2020-01-01T00:00:00+00:00", third),
            )
        counts = ds_browse.cover_status_counts()
        self.assertEqual(counts["missing"], 2)
        self.assertEqual(counts["unchecked"], 1)
        self.assertEqual(counts["not_found"], 1)
        self.assertEqual(ds_browse.prune_cover_status(max_age_days=30), 1)
        with db.get_connection() as conn:
            left = conn.execute(
                "SELECT COUNT(*) AS total FROM ds_cover_status"
            ).fetchone()["total"]
        self.assertEqual(left, 1)
        counts = ds_browse.cover_status_counts()
        self.assertEqual(counts["missing"], 2)
        self.assertEqual(counts["unchecked"], 1)
        self.assertEqual(counts["not_found"], 1)

    def test_cover_retry_route_returns_the_refreshed_plan(self):
        import app as app_module

        scope = "newest|50||"
        ds_browse.store_items(
            scope, _cards([_row(FNS_404_GUID, "FNS-288")]), page=1
        )
        ds_browse.mark_cover_missing(FNS_404_GUID)
        client = app_module.app.test_client()
        with patch("routes_adult._ds_source_rate_allowed", return_value=True), \
                patch.object(ds_browse._COVER_HTTP, "get", return_value=_FakeCoverResponse()):
            res = client.post(
                "/api/adult/drunkenslug/cover/retry",
                json={"guid": FNS_404_GUID},
            )
        body = res.get_json()
        self.assertEqual(res.status_code, 200)
        self.assertTrue(body["ok"])
        self.assertTrue(body["cached"])
        self.assertFalse(body["poster_missing"])
        self.assertEqual(body["item"]["poster"]["status"], "found")

    def test_cover_retry_route_rejects_a_missing_guid(self):
        import app as app_module

        client = app_module.app.test_client()
        res = client.post("/api/adult/drunkenslug/cover/retry", json={})
        self.assertEqual(res.status_code, 400)
        self.assertFalse(res.get_json()["ok"])

    def test_cover_sweep_retries_uncached_covers_with_counters(self):
        scope = "newest|50||"
        ds_browse.store_items(
            scope,
            _cards([
                _row(FNS_404_GUID, "FNS-288"),
                _row(FNS_200_GUID, "FNS.288.1080p"),
            ]),
            page=1,
        )
        self._cache_cover_file(FNS_200_GUID)
        calls = []

        def fake_cache(url, **_kwargs):
            calls.append(url)
            if url == self._cover_url(FNS_404_GUID):
                ds_browse.mark_cover_missing(FNS_404_GUID)
                return ""
            return "/unexpected"

        with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}), \
                patch.object(ds_browse, "_cache_cover", side_effect=fake_cache), \
                patch.object(ds_browse, "COVER_SWEEP_DELAY_SECONDS", 0):
            started = ds_browse.start_cover_sweep()
            self.assertTrue(started["started"])
            self.assertEqual(started["total"], 1)
            deadline = time.time() + 5
            while ds_browse.cover_sweep_state()["running"] and time.time() < deadline:
                time.sleep(0.01)
        state = ds_browse.cover_sweep_state()
        self.assertFalse(state["running"])
        self.assertEqual(state["done"], 1)
        self.assertEqual(state["cached"], 0)
        self.assertEqual(state["missing"], 1)
        self.assertEqual(state["failed"], 0)
        self.assertEqual(state["error"], "")
        self.assertEqual(calls, [self._cover_url(FNS_404_GUID)])

    def test_cover_sweep_runs_one_at_a_time_and_handles_zero_rows(self):
        with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}):
            empty = ds_browse.start_cover_sweep()
        self.assertTrue(empty["ok"])
        self.assertFalse(empty["started"])
        self.assertEqual(empty["total"], 0)
        self.assertFalse(ds_browse.cover_sweep_state()["running"])

        release = threading.Event()
        rows = [(FNS_404_GUID, self._cover_url(FNS_404_GUID))]
        with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}), \
                patch.object(ds_browse, "_saved_uncached_covers", return_value=rows), \
                patch.object(
                    ds_browse, "_run_cover_sweep",
                    side_effect=lambda _rows: release.wait(2),
                ):
            first = ds_browse.start_cover_sweep()
            second = ds_browse.start_cover_sweep()
            release.set()
        self.assertTrue(first["started"])
        self.assertFalse(second["started"])
        self.assertEqual(second["total"], 1)

    def test_cover_sweep_puts_unchecked_covers_before_repeated_404s(self):
        scope = "newest|50||"
        unchecked = "a" * 40
        once = "b" * 40
        twice = "c" * 40
        ds_browse.store_items(
            scope,
            _cards([
                _row(unchecked, "Fresh Scene", published="2026-01-03T00:00:00+00:00"),
                _row(once, "Once Scene", published="2026-01-02T00:00:00+00:00"),
                _row(twice, "Twice Scene", published="2026-01-01T00:00:00+00:00"),
            ]),
            page=1,
        )
        ds_browse.mark_cover_missing(once)
        ds_browse.mark_cover_missing(twice)
        ds_browse.mark_cover_missing(twice)
        ordered = [guid for guid, _url in ds_browse._saved_uncached_covers()]
        self.assertEqual(ordered, [unchecked, once, twice])

    def test_cover_sweep_keeps_the_404_count_across_manual_retries(self):
        scope = "newest|50||"
        ds_browse.store_items(
            scope, _cards([_row(FNS_404_GUID, "FNS-288")]), page=1
        )
        ds_browse.mark_cover_missing(FNS_404_GUID)
        ds_browse.mark_cover_missing(FNS_404_GUID)
        self.assertEqual(ds_browse._cover_missing_tries(FNS_404_GUID), 2)
        response = _FakeCoverResponse(status=404, body=b"x" * 18307)
        with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}), \
                patch.object(ds_browse, "COVER_SWEEP_DELAY_SECONDS", 0), \
                patch.object(
                    ds_browse._COVER_HTTP, "get", return_value=response
                ):
            ds_browse._run_cover_sweep([
                (FNS_404_GUID, self._cover_url(FNS_404_GUID))
            ])
        self.assertEqual(ds_browse._cover_missing_tries(FNS_404_GUID), 3)
        self.assertEqual(ds_browse.cover_sweep_state()["missing"], 1)

    def test_cover_sweep_batch_queues_only_the_limit_and_reports_the_rest(self):
        scope = "newest|50||"
        guids = ["a" * 40, "b" * 40, "c" * 40]
        ds_browse.store_items(
            scope,
            _cards([
                _row(guid, f"Scene {index}", published=f"2026-01-0{3 - index}T00:00:00+00:00")
                for index, guid in enumerate(guids)
            ]),
            page=1,
        )
        release = threading.Event()
        captured = []
        try:
            with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}), \
                    patch.object(
                        ds_browse, "_run_cover_sweep",
                        side_effect=lambda rows: (
                            captured.append(rows),
                            release.wait(2),
                        ),
                    ):
                started = ds_browse.start_cover_sweep(limit=1)
                deadline = time.time() + 5
                while not captured and time.time() < deadline:
                    time.sleep(0.01)
        finally:
            release.set()
        self.assertTrue(started["started"])
        self.assertEqual(started["total"], 1)
        self.assertEqual(started["sweep"]["total"], 1)
        self.assertEqual(started["sweep"]["batch"], 1)
        self.assertEqual(started["sweep"]["remaining"], 2)
        self.assertEqual(len(captured), 1)
        self.assertEqual(
            captured[0], [(guids[0], self._cover_url(guids[0]))]
        )

    def test_cover_sweep_pauses_after_repeated_unreachable_answers(self):
        scope = "newest|50||"
        guids = ["e" * 40, "f" * 40, "1" * 40]
        ds_browse.store_items(
            scope,
            _cards([_row(guid, f"Scene {index}") for index, guid in enumerate(guids)]),
            page=1,
        )
        with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}), \
                patch.object(ds_browse, "_cache_cover", return_value=""), \
                patch.object(ds_browse, "COVER_SWEEP_DELAY_SECONDS", 0), \
                patch.object(ds_browse, "COVER_SWEEP_MAX_FAILURES", 2):
            started = ds_browse.start_cover_sweep()
            self.assertEqual(started["total"], 3)
            deadline = time.time() + 5
            while ds_browse.cover_sweep_state()["running"] and time.time() < deadline:
                time.sleep(0.01)
        state = ds_browse.cover_sweep_state()
        self.assertFalse(state["running"])
        self.assertEqual(state["done"], 2)
        self.assertEqual(state["failed"], 2)
        self.assertEqual(
            state["error"],
            "DrunkenSlug stopped answering; the cover sweep paused.",
        )

    def test_cover_health_snapshot_includes_sweep_state(self):
        scope = "newest|50||"
        ds_browse.store_items(
            scope, _cards([_row(FNS_404_GUID, "FNS-288")]), page=1
        )
        snapshot = ds_browse.cover_health_snapshot()
        self.assertEqual(snapshot["rows"], 1)
        self.assertEqual(snapshot["cached"], 0)
        self.assertEqual(snapshot["missing"], 1)
        self.assertEqual(snapshot["unchecked"], 1)
        self.assertEqual(snapshot["not_found"], 0)
        self.assertEqual(snapshot["batch_size"], ds_browse.COVER_SWEEP_BATCH_SIZE)
        self.assertEqual(
            set(snapshot["sweep"]),
            {
                "running", "stop_requested", "total", "done", "cached",
                "missing", "failed", "batch", "remaining", "started_at",
                "finished_at", "error",
            },
        )
        self.assertFalse(snapshot["sweep"]["stop_requested"])

    def test_cover_sweep_stops_after_the_current_request(self):
        scope = "newest|50||"
        guids = ["e" * 40, "f" * 40, "1" * 40]
        ds_browse.store_items(
            scope,
            _cards([_row(guid, f"Scene {index}") for index, guid in enumerate(guids)]),
            page=1,
        )

        def fake_cache(url, **_kwargs):
            ds_browse.mark_cover_missing(str(url).split("/")[-1].split("_")[0])
            return ""

        with patch.dict(os.environ, {"TBH_DS_COVER_WARM": "1"}), \
                patch.object(ds_browse, "_cache_cover", side_effect=fake_cache), \
                patch.object(ds_browse, "COVER_SWEEP_DELAY_SECONDS", 30):
            started = ds_browse.start_cover_sweep()
            self.assertEqual(started["total"], 3)
            deadline = time.time() + 5
            while (
                int(ds_browse.cover_sweep_state()["done"]) < 1
                and time.time() < deadline
            ):
                time.sleep(0.01)
            stopped = ds_browse.stop_cover_sweep()
            self.assertTrue(stopped["stopped"])
            self.assertTrue(stopped["sweep"]["stop_requested"])
            deadline = time.time() + 5
            while ds_browse.cover_sweep_state()["running"] and time.time() < deadline:
                time.sleep(0.01)
        state = ds_browse.cover_sweep_state()
        self.assertFalse(state["running"])
        self.assertEqual(state["done"], 1)
        self.assertEqual(state["missing"], 1)
        self.assertEqual(state["error"], "The cover sweep was stopped.")
        self.assertFalse(state["stop_requested"])
        idle = ds_browse.stop_cover_sweep()
        self.assertFalse(idle["stopped"])

    def test_cover_retry_all_route_starts_a_sweep_and_honours_the_rate_guard(self):
        import app as app_module

        client = app_module.app.test_client()
        payload = {
            "ok": True,
            "started": True,
            "total": 2,
            "sweep": {"running": True, "total": 2},
        }
        with patch("routes_adult._ds_source_rate_allowed", return_value=True), \
                patch.object(
                    ds_browse, "start_cover_sweep", return_value=payload
                ) as start:
            res = client.post("/api/adult/drunkenslug/cover/retry-all", json={})
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), payload)
        start.assert_called_once_with()

        with patch("routes_adult._ds_source_rate_allowed", return_value=True), \
                patch.object(
                    ds_browse, "start_cover_sweep", return_value=payload
                ) as start:
            res = client.post(
                "/api/adult/drunkenslug/cover/retry-all", json={"limit": 25}
            )
        self.assertEqual(res.status_code, 200)
        start.assert_called_once_with(limit=25)

        with patch("routes_adult._ds_source_rate_allowed", return_value=True), \
                patch.object(ds_browse, "start_cover_sweep") as start:
            res = client.post(
                "/api/adult/drunkenslug/cover/retry-all", json={"limit": 0}
            )
        self.assertEqual(res.status_code, 400)
        self.assertFalse(res.get_json()["ok"])
        start.assert_not_called()

        with patch("routes_adult._ds_source_rate_allowed", return_value=True), \
                patch.object(
                    ds_browse, "start_cover_sweep",
                    return_value={
                        "ok": False,
                        "error": "Cover warming is off in this run.",
                    },
                ):
            res = client.post("/api/adult/drunkenslug/cover/retry-all", json={})
        self.assertEqual(res.status_code, 409)
        self.assertFalse(res.get_json()["ok"])

        with patch("routes_adult._ds_source_rate_allowed", return_value=False), \
                patch.object(
                    ds_browse, "start_cover_sweep",
                    side_effect=AssertionError("start"),
                ):
            res = client.post("/api/adult/drunkenslug/cover/retry-all", json={})
        self.assertEqual(res.status_code, 429)

    def test_cover_retry_all_stop_route_returns_the_stopping_snapshot(self):
        import app as app_module

        client = app_module.app.test_client()
        payload = {
            "ok": True,
            "stopped": True,
            "sweep": {"running": True, "stop_requested": True, "total": 2},
        }
        with patch.object(
                    ds_browse, "stop_cover_sweep", return_value=payload
                ) as stop, \
                patch("routes_adult._ds_source_rate_allowed",
                      side_effect=AssertionError("stop must not be rate limited")):
            res = client.post(
                "/api/adult/drunkenslug/cover/retry-all/stop", json={}
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), payload)
        stop.assert_called_once_with()


@unittest.skipUnless(shutil.which("node"), "Node.js is not installed")
class DsBrowseUiBehaviourTests(unittest.TestCase):
    def test_pure_helpers_in_node(self):
        result = subprocess.run(
            ["node", str(ROOT / "tests" / "ui" / "ds-browse.test.mjs")],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            result.returncode,
            0,
            msg=f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        self.assertIn("ds-browse behaviour tests passed", result.stdout)
