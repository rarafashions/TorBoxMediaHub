"""Tests for the Selected Adults Media keyword cards."""

import unittest

import adult_selected
import app as tbh


class SelectedKeywordCardTests(unittest.TestCase):
    def test_exactly_fifty_nine_cards_in_the_requested_order(self):
        items = adult_selected.payload()["items"]
        self.assertEqual(len(items), 59)
        self.assertEqual(adult_selected.payload()["total"], 59)
        ids = [item["id"] for item in items]
        self.assertEqual(len(ids), len(set(ids)))
        labels = [item["label"] for item in items]
        # First and last cards anchor the order; the middle stays free to grow.
        self.assertEqual(labels[0], "adulttime")
        self.assertEqual(labels[-1], "wifey")
        self.assertEqual(labels[1], "Art nude photography")
        self.assertEqual(labels[-2], "Wife Swap parody")

    def test_requested_duplicates_are_preserved_as_separate_cards(self):
        labels = [item["label"] for item in adult_selected.payload()["items"]]
        for repeated in (
            "Asian Sex Diary",
            "Public Agent",
            "SDJS",
            "Swingers Wife Swap",
        ):
            with self.subTest(label=repeated):
                self.assertEqual(labels.count(repeated), 2)

    def test_every_card_carries_a_usable_drunken_slug_keyword(self):
        for item in adult_selected.payload()["items"]:
            with self.subTest(card=item["id"]):
                self.assertTrue(item["keyword"].strip())
                self.assertLessEqual(len(item["keyword"]), 160)
                self.assertTrue(item["nzb_ready"])
        cards = {item["id"]: item for item in adult_selected.payload()["items"]}
        # The "exact" qualifier is not indexer syntax; only the creator name
        # travels to DrunkenSlug.
        self.assertEqual(cards["creator-exact-apollo-flux"]["keyword"], "Apollo Flux")

    def test_covers_are_https_only_and_registry_brands_are_mapped(self):
        cards = {item["id"]: item for item in adult_selected.payload()["items"]}
        for item in cards.values():
            with self.subTest(card=item["id"]):
                if item["cover_url"]:
                    self.assertTrue(item["cover_url"].startswith("https://"))
        for card_id in (
            "adulttime", "kawaii", "moodyz",
            "naughty-america", "new-sensations", "onlyfans",
        ):
            with self.subTest(card=card_id):
                self.assertTrue(cards[card_id]["cover_url"].startswith("https://"))

    def test_every_card_has_a_cover(self):
        missing = [
            item["id"]
            for item in adult_selected.payload()["items"]
            if not item["cover_url"]
        ]
        self.assertEqual(missing, [], "every Selected Adults Media card needs a cover")

    def test_get_card_is_case_insensitive_and_rejects_unknown(self):
        self.assertEqual(adult_selected.get_card("SDJS")["id"], "sdjs")
        self.assertIsNone(adult_selected.get_card("tidak-ada"))
        self.assertIsNone(adult_selected.get_card(""))


class SelectedEndpointTests(unittest.TestCase):
    def test_selected_endpoint_returns_the_static_cards(self):
        client = tbh.app.test_client()
        response = client.get("/api/adult/selected")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total"], 59)
        self.assertEqual(len(payload["items"]), 59)
        self.assertEqual(payload["title"], "Selected Adults Media")
        self.assertIn("59 keyword cards", payload["note"])
        self.assertNotIn("api_key", str(payload).lower())

    def test_cards_never_point_at_a_site_domain(self):
        # The tab searches DrunkenSlug only; cards carry a keyword and an
        # optional cover, never a site search or release URL.
        for item in adult_selected.payload()["items"]:
            with self.subTest(card=item["id"]):
                self.assertNotIn("site_url", item)
                self.assertNotIn("page_url", item)
                self.assertNotIn("search_url", item)


if __name__ == "__main__":
    unittest.main()
