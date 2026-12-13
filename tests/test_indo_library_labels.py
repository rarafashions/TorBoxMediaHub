"""IN / WAS IN LIBRARY badges on the Smart Indo Finder.

Indo cards are matched against the Roxxy library index like the English Adult
Finder, but only Indonesian shelves (``indo`` / ``indo_movie``) may light a
card up, so an unrelated movie sharing the title stays dark. These tests cover
the three states, the category guard, the degraded path, and the route + GUI
v6 contract.
"""

import unittest
from pathlib import Path
from unittest.mock import patch

import adult_service
import app as tbh
import roxxy_module as rm
import routes_adult

ROOT = Path(__file__).resolve().parent.parent
GUI_JS = (ROOT / "static" / "ui" / "gui-v6.js").read_text(encoding="utf-8")


def _media_row(**overrides):
    base = {
        "id": 1,
        "title": "",
        "file_name": "",
        "parent_name": "",
        "source_type": "cloud",
        "content_category": "indo",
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
        "content_category": "indo",
        "delete_reason": "physical_delete",
        "deleted_at": "2026-12-01T09:00:00",
    }
    base.update(overrides)
    return base


def _index():
    live = rm._build_library_index(
        [
            _media_row(id=21, title="Cewek Jilbab Ngentot Di Kost", file_name="Cewek Jilbab Ngentot Di Kost.mp4"),
            # Same title, but on the movie shelf: it must NOT light an Indo card.
            _media_row(
                id=22,
                title="Deleted Indo Scene",
                file_name="Deleted Indo Scene.mp4",
                content_category="general_movie",
            ),
        ]
    )
    live["tombstones"] = rm._build_library_index(
        [
            _tombstone_row(title="Anak SMA Colmek Live", file_name="Anak SMA Colmek Live.mp4"),
        ]
    )
    return live


def _finder_items():
    return [
        {"id": "bokepking-1", "title": "Cewek Jilbab Ngentot Di Kost", "page_url": "https://x.example/1/"},
        {"id": "bokepking-2", "title": "Anak SMA Colmek Live", "page_url": "https://x.example/2/"},
        {"id": "bokepking-3", "title": "Deleted Indo Scene", "page_url": "https://x.example/3/"},
        {"id": "bokepking-4", "title": "Random New Upload", "page_url": "https://x.example/4/"},
    ]


class AnnotateIndoLibraryTests(unittest.TestCase):
    def test_all_three_states_are_attached(self):
        items = _finder_items()
        with patch.object(rm, "_load_library_index", return_value=_index()):
            rows = adult_service.annotate_indo_library(items)
        by_id = {row["id"]: row for row in rows}

        self.assertEqual(by_id["bokepking-1"]["library_state"], "in_library")
        self.assertTrue(by_id["bokepking-1"]["in_library"])
        self.assertFalse(by_id["bokepking-1"]["was_in_library"])
        self.assertEqual(
            by_id["bokepking-1"]["library_match"]["title"],
            "Cewek Jilbab Ngentot Di Kost",
        )

        self.assertEqual(by_id["bokepking-2"]["library_state"], "was_in_library")
        self.assertTrue(by_id["bokepking-2"]["was_in_library"])
        self.assertEqual(
            by_id["bokepking-2"]["was_library_match"]["delete_reason"], "physical_delete"
        )

        self.assertEqual(by_id["bokepking-4"]["library_state"], "not_in_library")
        self.assertFalse(by_id["bokepking-4"]["in_library"])
        self.assertIsNone(by_id["bokepking-4"]["library_match"])

    def test_non_indo_shelf_never_lights_a_card(self):
        items = _finder_items()
        with patch.object(rm, "_load_library_index", return_value=_index()):
            rows = adult_service.annotate_indo_library(items)
        # "Deleted Indo Scene" exists as a general_movie row only, so the card
        # must stay dark instead of claiming the title is in the Library.
        movie_title_card = rows[2]
        self.assertEqual(movie_title_card["library_state"], "not_in_library")
        self.assertFalse(movie_title_card["in_library"])
        self.assertFalse(movie_title_card["was_in_library"])

    def test_unreadable_index_degrades_to_not_in_library(self):
        items = _finder_items()
        with patch.object(rm, "_load_library_index", side_effect=RuntimeError("busy")):
            rows = adult_service.annotate_indo_library(items)
        self.assertTrue(all(row["library_state"] == "not_in_library" for row in rows))

    def test_non_list_payload_is_safe(self):
        self.assertEqual(adult_service.annotate_indo_library(None), [])
        self.assertEqual(adult_service.annotate_indo_library({"id": "x"}), [])


class IndoRouteLabelTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def test_finder_search_labels_every_item(self):
        def fake_find(**kwargs):
            return {
                "ok": True,
                "items": _finder_items(),
                "has_more": False,
                "page": 1,
                "warnings": [],
            }

        with patch("routes_adult.adult_indo.find", side_effect=fake_find), \
                patch.object(rm, "_load_library_index", return_value=_index()):
            response = self.client.get("/api/adult/indo-finder?sort=relevance")
        self.assertEqual(response.status_code, 200)
        items = response.get_json()["items"]
        self.assertEqual(items[0]["library_state"], "in_library")
        self.assertEqual(items[1]["library_state"], "was_in_library")
        self.assertEqual(items[3]["library_state"], "not_in_library")

    def test_site_category_labels_every_item(self):
        def fake_browse(site_id, category_id, page):
            return {
                "ok": True,
                "items": _finder_items(),
                "page": 1,
                "has_more": False,
            }

        with patch("routes_adult.indo_sites.browse_category", side_effect=fake_browse), \
                patch.object(rm, "_load_library_index", return_value=_index()):
            response = self.client.get(
                "/api/adult/indo-site/category?site=bokepking&category=terbaru"
            )
        self.assertEqual(response.status_code, 200)
        items = response.get_json()["items"]
        self.assertEqual(items[0]["library_state"], "in_library")
        self.assertEqual(items[2]["library_state"], "not_in_library")

    def test_site_detail_labels_the_card(self):
        def fake_detail(site_id, url):
            return {
                "ok": True,
                "site": {"id": site_id, "label": "BokepKing"},
                "url": url,
                "title": "Cewek Jilbab Ngentot Di Kost",
                "poster_url": "",
                "description": "",
                "duration_sec": 0,
            }

        with patch("routes_adult.indo_sites.detail", side_effect=fake_detail), \
                patch.object(rm, "_load_library_index", return_value=_index()):
            response = self.client.get(
                "/api/adult/indo-site/detail?site=bokepking&url=https://x.example/1/"
            )
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["in_library"])
        self.assertEqual(payload["library_state"], "in_library")


class IndoGuiContractTests(unittest.TestCase):
    def test_indo_card_uses_the_shared_library_badge_once(self):
        # One badge, in the media row, with all three states - the same rule as
        # adultCard, finderCard, and feedCard.
        card = GUI_JS.split("function indoCard(item)", 1)[1].split("\n  function openAdultManualLink", 1)[0]
        self.assertIn('libraryStatusNode(item, { baseClass: "v6-badge" })', card)
        self.assertNotIn("finderLibraryBadge(", card)
        self.assertNotIn("v6-tagrow", card)

    def test_indo_detail_modal_keeps_the_badge(self):
        # The modal merges the server-side state so the badge survives the
        # refresh that replaces the placeholder card body.
        self.assertIn("library_state: (detail && detail.library_state) || item.library_state,", GUI_JS)
        self.assertIn("finderLibraryBadge(item),", GUI_JS)

    def test_adult_finder_card_uses_the_shared_library_badge(self):
        # The English Adult Finder shows all three states in the same media row
        # as every other Discovery card.
        card = GUI_JS.split("function finderCard(item)", 1)[1].split("\n  function finderManualContext", 1)[0]
        self.assertIn('libraryStatusNode(item, { baseClass: "v6-badge" })', card)
        self.assertNotIn("finderLibraryBadge(", card)


if __name__ == "__main__":
    unittest.main()
