"""Offline tests for the cached DrunkenSlug catalogue used by the Finder.

The catalogue is the whole point of not spending an API call per page view:
these tests pin the public cover/release URL pattern, the sync/replace rules,
the database-only read path, the detail-sheet fallback, and the HTTP routes.
No test touches the network.
"""

import tempfile
import unittest
from unittest.mock import patch

import adult_ds_catalog as ds_catalog
import adult_nzb_discovery as adult_nzb
import adult_registry
import database_manager as db

# The test package bootstrap points every run at a throwaway data directory;
# initialise the schema once here instead of overriding module globals during
# collection (which would leak into the modules collected after this one).
db.init_db()

GUID = "a8bec31d4049513b6d3acf7f23a972c7e125ab11"


def _row(guid, title="Pornhub scene 1080p", size=2048, published="2023-01-01T00:00:00+00:00"):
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
        "grabs": 12,
    }


class CatalogUrlTests(unittest.TestCase):
    def test_cover_and_release_urls_follow_the_public_pattern(self):
        self.assertEqual(
            ds_catalog.cover_url_for_guid(GUID),
            f"https://drunkenslug.com/covers/sample/{GUID}_thumb.jpg",
        )
        self.assertEqual(
            ds_catalog.release_url_for_guid(GUID),
            f"https://drunkenslug.com/details/{GUID}",
        )

    def test_unsafe_guids_never_become_urls(self):
        for value in ("", "../etc/passwd", "a b", "x" * 201, "abc/def"):
            self.assertEqual(ds_catalog.cover_url_for_guid(value), "")
            self.assertEqual(ds_catalog.release_url_for_guid(value), "")
            self.assertFalse(ds_catalog.is_safe_guid(value))


class CatalogSyncTests(unittest.TestCase):
    def setUp(self):
        with db.get_connection() as conn:
            conn.execute("DELETE FROM ds_catalog_items")
            conn.execute("DELETE FROM ds_catalog_state")
        adult_nzb.reset_drunkenslug_item_cache(disk=True)

    def test_sync_site_stores_real_covers_and_appends_new_rows(self):
        first = [
            _row("a" * 40, title="Pornhub one", size=100),
            _row("b" * 40, title="Pornhub two", size=200),
        ]
        with patch("discovery_indexers.search_drunkenslug", return_value=first) as spy:
            result = ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        self.assertTrue(result["ok"])
        self.assertEqual(result["stored"], 2)
        self.assertEqual(result["added"], 2)
        self.assertEqual(spy.call_args.args[0], "Pornhub")
        self.assertEqual(spy.call_args.kwargs["limit"], 100)
        self.assertEqual(spy.call_args.kwargs["offset"], 0)
        state = ds_catalog.catalog_state("pornhub")
        self.assertTrue(state["synced"])
        self.assertEqual(state["item_count"], 2)
        self.assertTrue(state["created_at"])
        self.assertEqual(state["created_at"][:10], state["last_sync_at"][:10])
        item = next(
            row for row in ds_catalog.catalog_payload(site_id="pornhub")["items"]
            if row["nzb_item_id"] == "b" * 40
        )
        self.assertEqual(item["cover_url"], f"https://drunkenslug.com/covers/sample/{'b' * 40}_thumb.jpg")
        self.assertEqual(item["release_url"], f"https://drunkenslug.com/details/{'b' * 40}")
        self.assertEqual(item["poster"]["source"], "drunkenslug")

        second = [
            _row("b" * 40, title="Pornhub two"),
            _row("c" * 40, title="Pornhub three"),
        ]
        with patch("discovery_indexers.search_drunkenslug", return_value=second):
            added = ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        self.assertEqual(added["stored"], 3)
        self.assertEqual(added["added"], 1)  # only the new guid is appended
        payload = ds_catalog.catalog_payload(site_id="pornhub")
        self.assertEqual(
            sorted(row["nzb_item_id"] for row in payload["items"]),
            ["a" * 40, "b" * 40, "c" * 40],
        )
        self.assertEqual(payload["total"], 3)
        self.assertEqual(payload["state"]["created_at"], state["created_at"])

    def test_sync_without_a_key_keeps_the_previous_rows(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("d" * 40)]):
            ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        with patch("adult_ds_catalog._settings_key", return_value=""):
            result = ds_catalog.sync_site("pornhub", pages=1)
        self.assertFalse(result["ok"])
        self.assertFalse(result["configured"])
        self.assertEqual(ds_catalog.catalog_payload(site_id="pornhub")["total"], 1)

    def test_sync_failure_keeps_the_last_successful_catalogue(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("e" * 40)]):
            ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        with patch(
            "discovery_indexers.search_drunkenslug",
            side_effect=RuntimeError("upstream down"),
        ):
            result = ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        self.assertFalse(result["ok"])
        self.assertIn("upstream down", result["error"])
        payload = ds_catalog.catalog_payload(site_id="pornhub")
        self.assertEqual(payload["total"], 1)
        self.assertIn("upstream down", ds_catalog.catalog_state("pornhub")["last_error"])

    def test_sync_reads_further_pages_until_short(self):
        pages = [
            [_row(f"{i:040x}") for i in range(100)],
            [_row(f"{i:040x}") for i in range(100, 140)],
        ]

        def fake(keyword, **kwargs):
            return pages[kwargs["offset"] // 100]

        with patch("discovery_indexers.search_drunkenslug", side_effect=fake) as spy:
            result = ds_catalog.sync_site("pornhub", pages=3, api_key="k" * 32)
        self.assertEqual(result["stored"], 140)
        self.assertEqual(result["added"], 140)
        self.assertEqual(spy.call_count, 2)

    def test_cached_page_view_never_calls_the_api(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("f" * 40)]):
            ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        with patch(
            "discovery_indexers.search_drunkenslug",
            side_effect=AssertionError("cache hit must not call DrunkenSlug"),
        ), patch("adult_ds_catalog._settings_key", return_value="k" * 32):
            payload = ds_catalog.catalog_payload(site_id="pornhub", sync=True)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total"], 1)
        self.assertFalse(payload["needs_sync"])

    def test_explicit_refresh_spends_a_new_call_for_a_fresh_cache(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("g" * 40)]):
            ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        with patch(
            "discovery_indexers.search_drunkenslug",
            return_value=[_row("h" * 40)],
        ) as spy, patch("adult_ds_catalog._settings_key", return_value="k" * 32):
            payload = ds_catalog.catalog_payload(
                site_id="pornhub", sync=True, refresh=True
            )
        self.assertEqual(spy.call_count, 1)  # refresh always spends a new call
        ids = [row["nzb_item_id"] for row in payload["items"]]
        self.assertIn("h" * 40, ids)
        self.assertEqual(payload["total"], 2)  # older rows are never deleted

    def test_query_and_order_run_on_the_local_rows(self):
        rows = [
            _row("1" * 40, title="Brazzers anal", size=10, published="2023-01-01T00:00:00+00:00"),
            _row("2" * 40, title="Brazzers office", size=99, published="2024-01-01T00:00:00+00:00"),
        ]
        with patch("discovery_indexers.search_drunkenslug", return_value=rows):
            ds_catalog.sync_site("brazzers", pages=1, api_key="k" * 32)
        payload = ds_catalog.catalog_payload(site_id="brazzers", query="office")
        self.assertEqual([row["nzb_item_id"] for row in payload["items"]], ["2" * 40])
        payload = ds_catalog.catalog_payload(site_id="brazzers", order="size")
        self.assertEqual(
            [row["nzb_item_id"] for row in payload["items"]],
            ["2" * 40, "1" * 40],
        )

    def test_detail_sheet_finds_a_catalogue_row_after_a_restart(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("i" * 40)]):
            ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        adult_nzb.reset_drunkenslug_item_cache(disk=True)
        item = adult_nzb.drunkenslug_item("i" * 40)
        self.assertIsNotNone(item)
        self.assertEqual(item["title"], "Pornhub scene 1080p")
        self.assertEqual(item["cover_url"], f"https://drunkenslug.com/covers/sample/{'i' * 40}_thumb.jpg")

    def test_live_browse_cards_use_the_release_thumbnail(self):
        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "k" * 32},
        ), patch("discovery_indexers.search_drunkenslug", return_value=[_row("j" * 40)]):
            payload = adult_nzb.browse_drunkenslug(site_id="pornhub")
        item = payload["items"][0]
        self.assertEqual(
            item["cover_url"],
            f"https://drunkenslug.com/covers/sample/{'j' * 40}_thumb.jpg",
        )
        self.assertEqual(item["poster"]["source"], "drunkenslug")
        self.assertTrue(payload["auto_add"]["enabled"])
        self.assertEqual(payload["auto_add"]["category"], "english_adult")
        self.assertIn("Library", payload["auto_add"]["note"])


class CatalogRouteTests(unittest.TestCase):
    def setUp(self):
        with db.get_connection() as conn:
            conn.execute("DELETE FROM ds_catalog_items")
            conn.execute("DELETE FROM ds_catalog_state")

    def test_catalog_route_returns_the_cached_envelope_without_the_key(self):
        import app as app_module

        client = app_module.app.test_client()
        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "z9" * 16},
        ), patch("discovery_indexers.search_drunkenslug", return_value=[_row("k" * 40)]):
            res = client.get(
                "/api/discovery/drunkenslug/catalog?site=pornhub&sync=1&per_page=40"
            )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["site_label"], "Pornhub")
        self.assertEqual(data["items"][0]["nzb_item_id"], "k" * 40)
        self.assertEqual(
            data["items"][0]["cover_url"],
            f"https://drunkenslug.com/covers/sample/{'k' * 40}_thumb.jpg",
        )
        self.assertNotIn("z9" * 16, res.get_data(as_text=True))
        self.assertTrue(data["created_at"])
        self.assertEqual(data["last_sync_at"], data["state"]["last_sync_at"])
        self.assertTrue(data["auto_add"]["enabled"])
        self.assertEqual(data["auto_add"]["category"], "english_adult")

    def test_registry_route_reports_catalogue_counts(self):
        import app as app_module

        client = app_module.app.test_client()
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("l" * 40)]):
            ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        res = client.get("/api/adult/registry")
        self.assertEqual(res.status_code, 200)
        payload = res.get_json()
        row = next(
            item for item in payload["items"] if item["id"] == "pornhub"
        )
        self.assertEqual(row["catalog_count"], 1)
        self.assertTrue(row["catalog_cover"].startswith("https://drunkenslug.com/covers/"))
        self.assertTrue(row["catalog_created_at"])
        overview = payload["catalog"]
        self.assertEqual(overview["total_items"], 1)
        self.assertEqual(overview["sites_with_items"], 1)
        self.assertEqual(overview["sites_total"], len(adult_registry.SITES))
        self.assertTrue(overview["created_at"])
        self.assertTrue(overview["last_sync_at"])

    def test_page_view_never_syncs_a_fresh_cache(self):
        import app as app_module

        client = app_module.app.test_client()
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("m" * 40)]):
            ds_catalog.sync_site("pornhub", pages=1, api_key="k" * 32)
        with patch(
            "discovery_indexers.search_drunkenslug",
            side_effect=AssertionError("fresh catalogue must not call the API"),
        ):
            res = client.get(
                "/api/discovery/drunkenslug/catalog?site=pornhub&sync=1"
            )
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json()["total"], 1)


class CatalogMigrationTests(unittest.TestCase):
    def test_migration_is_idempotent(self):
        db.migrate_ds_catalog_schema()
        db.migrate_ds_catalog_schema()
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?",
                (db.DS_CATALOG_MIGRATION_ID,),
            ).fetchone()[0]
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name IN ('ds_catalog_items','ds_catalog_state')"
                )
            }
        self.assertEqual(rows, 1)
        self.assertEqual(tables, {"ds_catalog_items", "ds_catalog_state"})
