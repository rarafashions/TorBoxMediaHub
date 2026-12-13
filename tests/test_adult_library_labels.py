"""IN / WAS / NOT IN LIBRARY labels on the Adults Media Finder.

The catalog is metadata-only, so the badge is attached server-side by reusing
the Roxxy library index. These tests cover the three states, the degraded path
when the index cannot be read, and the card/detail contract in GUI v6.
"""

import unittest
from pathlib import Path
from unittest.mock import patch

import adult_service
import app as tbh
import roxxy_module as rm

ROOT = Path(__file__).resolve().parent.parent
GUI_JS = (ROOT / "static" / "ui" / "gui-v6.js").read_text(encoding="utf-8")
STATUS_JS = (ROOT / "static" / "ui" / "core" / "status.js").read_text(encoding="utf-8")
GUI_CSS = (ROOT / "static" / "ui" / "gui-v6.css").read_text(encoding="utf-8")


def _media_row(**overrides):
    base = {
        "id": 1,
        "title": "",
        "file_name": "",
        "parent_name": "",
        "source_type": "cloud",
        "content_category": "english_adult",
        "has_metadata": 1,
        "has_subtitle": 0,
        "season_num": None,
        "episode_num": None,
        "code_id": None,
    }
    base.update(overrides)
    return base


def _tombstone_row(**overrides):
    base = {
        "title": "",
        "file_name": "",
        "code_id": None,
        "series_title": "",
        "season_num": None,
        "episode_num": None,
        "year": 0,
        "content_category": "english_adult",
        "delete_reason": "physical_delete",
        "deleted_at": "2026-11-01T10:00:00",
    }
    base.update(overrides)
    return base


def _index():
    live = rm._build_library_index(
        [
            _media_row(id=7, title="Massage Gone Squirt", file_name="Massage Gone Squirt.mp4"),
            _media_row(
                id=9,
                title="NGHJ-084 - Platonic friends",
                file_name="NGHJ-084.mp4",
                code_id="NGHJ-084",
                content_category="jav",
            ),
        ]
    )
    live["tombstones"] = rm._build_library_index(
        [
            _tombstone_row(title="Deleted Scene", file_name="Deleted Scene.mp4"),
        ]
    )
    return live


class AnnotateLibraryTests(unittest.TestCase):
    def test_all_three_states_are_attached(self):
        items = [
            {"id": "uuid-1", "title": "Massage Gone Squirt", "metadata_endpoint": "scenes"},
            {
                "id": "uuid-2",
                "title": "Some JAV scene",
                "external_id": "NGHJ-084",
                "metadata_endpoint": "jav",
            },
            {"id": "uuid-3", "title": "Deleted Scene", "metadata_endpoint": "scenes"},
            {"id": "uuid-4", "title": "Never Seen Release", "metadata_endpoint": "scenes"},
        ]
        with patch.object(rm, "_load_library_index", return_value=_index()):
            rows = adult_service.annotate_adult_library(items)
        by_id = {row["id"]: row for row in rows}

        self.assertEqual(by_id["uuid-1"]["library_state"], "in_library")
        self.assertTrue(by_id["uuid-1"]["in_library"])
        self.assertFalse(by_id["uuid-1"]["was_in_library"])
        self.assertEqual(by_id["uuid-1"]["library_match"]["title"], "Massage Gone Squirt")

        self.assertEqual(by_id["uuid-2"]["library_state"], "in_library")

        self.assertEqual(by_id["uuid-3"]["library_state"], "was_in_library")
        self.assertTrue(by_id["uuid-3"]["was_in_library"])
        self.assertEqual(
            by_id["uuid-3"]["was_library_match"]["delete_reason"], "physical_delete"
        )
        self.assertEqual(
            by_id["uuid-3"]["was_library_match"]["deleted_at"], "2026-11-01T10:00:00"
        )

        self.assertEqual(by_id["uuid-4"]["library_state"], "not_in_library")
        self.assertFalse(by_id["uuid-4"]["in_library"])
        self.assertFalse(by_id["uuid-4"]["was_in_library"])
        self.assertIsNone(by_id["uuid-4"]["library_match"])

    def test_unreadable_index_degrades_to_not_in_library(self):
        items = [{"id": "uuid-1", "title": "Massage Gone Squirt"}]
        with patch.object(rm, "_load_library_index", side_effect=RuntimeError("locked")):
            rows = adult_service.annotate_adult_library(items)
        self.assertEqual(rows[0]["library_state"], "not_in_library")
        self.assertFalse(rows[0]["in_library"])

    def test_non_list_payload_is_safe(self):
        self.assertEqual(adult_service.annotate_adult_library(None), [])
        self.assertEqual(adult_service.annotate_adult_library({"id": "x"}), [])


class CatalogApiTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_catalog_search_labels_every_item(self):
        def fake_search(**kwargs):
            return {
                "ok": True,
                "configured": True,
                "items": [
                    {"id": "uuid-1", "title": "Massage Gone Squirt", "metadata_endpoint": "scenes"},
                    {"id": "uuid-2", "title": "Never Seen Release", "metadata_endpoint": "scenes"},
                ],
                "has_more": False,
                "total": 2,
            }

        with patch("routes_adult.adult_catalog.search", side_effect=fake_search), \
                patch.object(rm, "_load_library_index", return_value=_index()):
            response = self.client.get("/api/adult/catalog/search?q=massage")
        self.assertEqual(response.status_code, 200)
        items = response.get_json()["items"]
        self.assertEqual(items[0]["library_state"], "in_library")
        self.assertEqual(items[1]["library_state"], "not_in_library")

    def test_catalog_detail_labels_the_item(self):
        payload = {
            "ok": True,
            "configured": True,
            "item": {
                "id": "uuid-3",
                "title": "Deleted Scene",
                "metadata_endpoint": "scenes",
            },
        }
        with patch("routes_adult.adult_catalog.detail", return_value=payload), \
                patch.object(rm, "_load_library_index", return_value=_index()):
            response = self.client.get("/api/adult/catalog/release/uuid-3")
        item = response.get_json()["item"]
        self.assertEqual(item["library_state"], "was_in_library")
        self.assertTrue(item["was_in_library"])

    def test_catalog_related_labels_items(self):
        payload = {
            "ok": True,
            "configured": True,
            "seed": {"id": "seed"},
            "items": [
                {"id": "uuid-1", "title": "Massage Gone Squirt", "metadata_endpoint": "scenes"},
                {"id": "uuid-4", "title": "Never Seen Release", "metadata_endpoint": "scenes"},
            ],
        }
        with patch("routes_adult.adult_catalog.related", return_value=payload), \
                patch.object(rm, "_load_library_index", return_value=_index()):
            response = self.client.get("/api/adult/catalog/release/seed/related")
        items = response.get_json()["items"]
        self.assertEqual(items[0]["library_state"], "in_library")
        self.assertEqual(items[1]["library_state"], "not_in_library")


class FinderBadgeContractTests(unittest.TestCase):
    def test_cards_and_detail_render_the_three_labels(self):
        # Fase 11.3 moved the label strings into the shared status module; the
        # Finder badge only wires item data into that vocabulary.
        for marker in (
            "function finderLibraryBadge(item, showMissing)",
            "item.library_match",
            "item.was_library_match",
            "libraryStatusNode({",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, GUI_JS)
        for label in ("IN LIBRARY", "WAS IN LIBRARY", "NOT IN LIBRARY"):
            with self.subTest(label=label):
                self.assertIn(label, STATUS_JS)

    def test_finder_card_and_detail_use_the_badge(self):
        card = GUI_JS.split("function finderCard(item)")[1].split("function finderAvailabilityMeta")[0]
        detail = GUI_JS.split("function paintFinderDetail(")[1].split("function openFinderDetail(")[0]
        self.assertIn("finderLibraryBadge(item)", card)
        self.assertIn("finderLibraryBadge(merged)", detail)

    def test_existing_tag_styles_cover_the_new_labels(self):
        self.assertIn(".v6-tag--ok", GUI_CSS)
        self.assertIn(".v6-tag--warn", GUI_CSS)

    def test_labels_do_not_require_extra_api_calls(self):
        self.assertNotIn("/api/adult/library", GUI_JS)


if __name__ == "__main__":
    unittest.main()