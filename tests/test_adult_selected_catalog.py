"""Offline tests for the Selected Adults Media keyword catalogue.

The keyword list is static, but its releases are cached per card in SQLite so
the grid can show real counts and append new releases without spending an API
call on every page view. No test touches the network.
"""

import unittest
from unittest.mock import patch

import adult_nzb_discovery as adult_nzb
import adult_selected_catalog as sel_catalog
import database_manager as db

db.init_db()

GUID = "s8bec31d4049513b6d3acf7f23a972c7e125ab11"


def _row(guid, title="Selected scene 1080p", size=2048, published="2023-01-01T00:00:00+00:00"):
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


class SelectedCatalogMigrationTests(unittest.TestCase):
    def test_migration_is_idempotent(self):
        db.migrate_selected_catalog_schema()
        db.migrate_selected_catalog_schema()
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT COUNT(*) FROM schema_migrations WHERE migration_id = ?",
                (db.SELECTED_CATALOG_MIGRATION_ID,),
            ).fetchone()[0]
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name IN ('ds_selected_items','ds_selected_state')"
                )
            }
        self.assertEqual(rows, 1)
        self.assertEqual(tables, {"ds_selected_items", "ds_selected_state"})


class SelectedCatalogSyncTests(unittest.TestCase):
    def setUp(self):
        with db.get_connection() as conn:
            conn.execute("DELETE FROM ds_selected_items")
            conn.execute("DELETE FROM ds_selected_state")
        adult_nzb.reset_drunkenslug_item_cache(disk=True)

    def test_sync_card_uses_the_card_keyword_and_appends_new_rows(self):
        first = [
            _row("a" * 40, title="adulttime one", size=100),
            _row("b" * 40, title="adulttime two", size=200),
        ]
        with patch("discovery_indexers.search_drunkenslug", return_value=first) as spy:
            result = sel_catalog.sync_card("adulttime", pages=1, api_key="k" * 32)
        self.assertTrue(result["ok"])
        self.assertEqual(result["stored"], 2)
        self.assertEqual(result["added"], 2)
        self.assertEqual(spy.call_args.args[0], "adulttime")
        self.assertEqual(spy.call_args.kwargs["limit"], 100)
        self.assertEqual(spy.call_args.kwargs["offset"], 0)
        state = sel_catalog.catalog_state("adulttime")
        self.assertTrue(state["synced"])
        self.assertEqual(state["item_count"], 2)
        payload = sel_catalog.card_payload(card_id="adulttime")
        item = next(row for row in payload["items"] if row["nzb_item_id"] == "b" * 40)
        self.assertEqual(
            item["cover_url"],
            f"https://drunkenslug.com/covers/sample/{'b' * 40}_thumb.jpg",
        )
        self.assertEqual(item["site_id"], "adulttime")
        self.assertEqual(item["source_kind"], "drunkenslug")

        second = [
            _row("b" * 40, title="adulttime two"),
            _row("c" * 40, title="adulttime three"),
        ]
        with patch("discovery_indexers.search_drunkenslug", return_value=second):
            added = sel_catalog.sync_card("adulttime", pages=1, api_key="k" * 32)
        self.assertEqual(added["stored"], 3)
        self.assertEqual(added["added"], 1)  # only the new guid is appended
        payload = sel_catalog.card_payload(card_id="adulttime")
        self.assertEqual(payload["total"], 3)
        self.assertEqual(
            sorted(row["nzb_item_id"] for row in payload["items"]),
            ["a" * 40, "b" * 40, "c" * 40],
        )

    def test_duplicate_cards_keep_independent_rows_and_keywords(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("d" * 40)]):
            sel_catalog.sync_card("asian-sex-diary", pages=1, api_key="k" * 32)
        self.assertEqual(sel_catalog.card_payload(card_id="asian-sex-diary")["total"], 1)
        self.assertEqual(sel_catalog.card_payload(card_id="asian-sex-diary-2")["total"], 0)
        self.assertEqual(
            sel_catalog.card_payload(card_id="asian-sex-diary-2")["query"],
            "Asian Sex Diary",
        )

    def test_relaxed_queries_drop_filler_words_and_cap_variants(self):
        self.assertEqual(
            sel_catalog._relaxed_queries("Bikini lingerie try-on"),
            ["Bikini lingerie", "lingerie", "Bikini"],
        )
        self.assertEqual(
            sel_catalog._relaxed_queries("Apollo Flux"),
            ["Apollo", "Flux"],
        )
        self.assertEqual(
            sel_catalog._relaxed_queries("Intimacy coaching"),
            ["Intimacy"],
        )
        # A single-word keyword is already as loose as the indexer allows.
        self.assertEqual(sel_catalog._relaxed_queries("MOODYZ"), [])

    def test_sparse_keyword_loosens_the_query_and_appends_extra_rows(self):
        calls = []

        def fake(keyword, **kwargs):
            calls.append((keyword, kwargs["limit"]))
            if keyword == "Czech Game":
                return [_row("1" * 40, title="czech game one")]
            if keyword.lower() == "czech":
                return [
                    _row("1" * 40, title="czech game one"),
                    _row("2" * 40, title="czech extra"),
                ]
            return []

        with patch("discovery_indexers.search_drunkenslug", side_effect=fake):
            result = sel_catalog.sync_card("czech-game", pages=1, api_key="k" * 32)
        self.assertTrue(result["ok"])
        self.assertEqual(
            [call[0] for call in calls],
            ["Czech Game", "Czech", "Game"],
        )
        # Each variant only asks for the rows still missing from 100.
        self.assertEqual(calls[1][1], 99)
        self.assertEqual(calls[2][1], 98)
        self.assertEqual(result["stored"], 2)
        self.assertEqual(result["relaxed"], 2)
        self.assertIn("Czech", result["queries"])

    def test_keyword_with_hundred_results_is_not_loosened(self):
        rows = [_row(f"{i:040x}") for i in range(100)]
        with patch("discovery_indexers.search_drunkenslug", return_value=rows) as spy:
            result = sel_catalog.sync_card("czech-game", pages=1, api_key="k" * 32)
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(result["queries"], ["Czech Game"])
        self.assertEqual(result["relaxed"], 0)
        self.assertEqual(result["stored"], 100)

    def test_single_word_keyword_below_hundred_is_not_loosened(self):
        with patch(
            "discovery_indexers.search_drunkenslug", return_value=[_row("3" * 40)]
        ) as spy:
            result = sel_catalog.sync_card("moodyz", pages=1, api_key="k" * 32)
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(result["relaxed"], 0)

    def test_unknown_card_is_rejected(self):
        result = sel_catalog.sync_card("tidak-ada", pages=1, api_key="k" * 32)
        self.assertFalse(result["ok"])
        payload = sel_catalog.card_payload(card_id="tidak-ada")
        self.assertFalse(payload["ok"])
        self.assertIn("not found", payload["error"].lower())

    def test_cached_page_view_never_calls_the_api(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("e" * 40)]):
            sel_catalog.sync_card("adulttime", pages=1, api_key="k" * 32)
        with patch(
            "discovery_indexers.search_drunkenslug",
            side_effect=AssertionError("cache hit must not call DrunkenSlug"),
        ), patch("adult_selected_catalog._settings_key", return_value="k" * 32):
            payload = sel_catalog.card_payload(card_id="adulttime", sync=True)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total"], 1)
        self.assertFalse(payload["needs_sync"])

    def test_explicit_refresh_spends_a_new_call_and_keeps_old_rows(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("f" * 40)]):
            sel_catalog.sync_card("adulttime", pages=1, api_key="k" * 32)
        with patch(
            "discovery_indexers.search_drunkenslug",
            return_value=[_row("0" * 40)],
        ) as spy, patch("adult_selected_catalog._settings_key", return_value="k" * 32):
            payload = sel_catalog.card_payload(
                card_id="adulttime", sync=True, refresh=True
            )
        self.assertEqual(spy.call_count, 1)
        self.assertEqual(payload["total"], 2)  # older rows are never deleted

    def test_detail_sheet_finds_a_selected_catalogue_row_after_a_restart(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("g" * 40)]):
            sel_catalog.sync_card("adulttime", pages=1, api_key="k" * 32)
        adult_nzb.reset_drunkenslug_item_cache(disk=True)
        item = adult_nzb.drunkenslug_item("g" * 40)
        self.assertIsNotNone(item)
        self.assertEqual(item["title"], "Selected scene 1080p")
        self.assertEqual(item["site_id"], "adulttime")

    def test_sync_without_a_key_keeps_previous_rows(self):
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("h" * 40)]):
            sel_catalog.sync_card("adulttime", pages=1, api_key="k" * 32)
        with patch("adult_selected_catalog._settings_key", return_value=""):
            result = sel_catalog.sync_card("adulttime", pages=1)
        self.assertFalse(result["ok"])
        self.assertFalse(result["configured"])
        self.assertEqual(sel_catalog.card_payload(card_id="adulttime")["total"], 1)


class SelectedCatalogRouteTests(unittest.TestCase):
    def setUp(self):
        with db.get_connection() as conn:
            conn.execute("DELETE FROM ds_selected_items")
            conn.execute("DELETE FROM ds_selected_state")

    def test_selected_route_reports_catalogue_counts_per_card(self):
        import app as app_module

        client = app_module.app.test_client()
        with patch("discovery_indexers.search_drunkenslug", return_value=[_row("i" * 40)]):
            sel_catalog.sync_card("adulttime", pages=1, api_key="k" * 32)
        res = client.get("/api/adult/selected")
        self.assertEqual(res.status_code, 200)
        payload = res.get_json()
        row = next(item for item in payload["items"] if item["id"] == "adulttime")
        self.assertEqual(row["catalog_count"], 1)
        self.assertTrue(row["catalog_synced_at"])
        self.assertEqual(payload["catalog"]["total_items"], 1)
        self.assertEqual(payload["catalog"]["cards_with_items"], 1)
        self.assertEqual(payload["catalog"]["cards_total"], 59)

    def test_catalog_route_returns_the_cached_envelope_without_the_key(self):
        import app as app_module

        client = app_module.app.test_client()
        with patch(
            "database_manager.get_settings",
            return_value={"drunkenslug_api_key": "z9" * 16},
        ), patch("discovery_indexers.search_drunkenslug", return_value=[_row("j" * 40)]):
            res = client.get(
                "/api/adult/selected/catalog?card=adulttime&sync=1&per_page=40"
            )
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["card_id"], "adulttime")
        self.assertEqual(data["card_label"], "adulttime")
        self.assertEqual(data["items"][0]["nzb_item_id"], "j" * 40)
        self.assertNotIn("z9" * 16, res.get_data(as_text=True))
        self.assertTrue(data["created_at"])
        self.assertEqual(data["last_sync_at"], data["state"]["last_sync_at"])
        self.assertTrue(data["auto_add"]["enabled"])

    def test_task_route_starts_the_keyword_sync(self):
        import app as app_module

        client = app_module.app.test_client()
        task = {"running": True, "task_type": "sync_selected_keywords"}
        with patch("routes_tasks.TASK_MGR.start", return_value=True), patch(
            "routes_tasks.TASK_MGR.status", return_value=task
        ), patch("routes_tasks.job_registry.spawn") as spawn:
            res = client.post("/api/tasks/sync-selected-keywords", json={})
        self.assertEqual(res.status_code, 200)
        data = res.get_json()
        self.assertTrue(data["ok"])
        self.assertEqual(data["task"]["task_type"], "sync_selected_keywords")
        self.assertEqual(spawn.call_args.args[0], "sync_selected_keywords")
