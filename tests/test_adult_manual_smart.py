"""Offline unit tests for smart natural-language queries in Manual Finder."""

import unittest
from unittest.mock import patch

import adult_manual_smart


class SmartManualIntentTests(unittest.TestCase):
    def test_regular_title_and_jav_code_bypass_smart_intent(self):
        self.assertIsNone(adult_manual_smart.detect_smart_intent("Wife Swap", "all"))
        self.assertIsNone(adult_manual_smart.detect_smart_intent("MIDV-123", "jav"))

    def test_list_up_cast_and_best_videos_prompt_detected(self):
        intent = adult_manual_smart.detect_smart_intent(
            "list up the most beautiful porn cast and display thier best videos", "all"
        )
        self.assertIsNotNone(intent)
        self.assertEqual(intent["focus"], "cast")

    def test_softcore_cast_prompt_detected(self):
        intent = adult_manual_smart.detect_smart_intent(
            "Pick for me the most beautiful cast in the softcore porn movies", "all"
        )
        self.assertIsNotNone(intent)
        self.assertEqual(intent["style"], "softcore")
        self.assertEqual(intent["focus"], "cast")
        self.assertIn("rt_sexiest_all_time", intent["feed_ids"])

    def test_best_ever_made_prompt_detected(self):
        intent = adult_manual_smart.detect_smart_intent(
            "pick for me the best ever made porn movies", "all"
        )
        self.assertIsNotNone(intent)
        self.assertEqual(intent["style"], "adult_feature")
        self.assertEqual(intent["focus"], "rating")
        self.assertIn("best_all_time", intent["feed_ids"])

    def test_resolve_smart_manual_returns_picks_and_sources(self):
        fake_feed = {
            "items": [
                {"title": "Emmanuelle", "year": 1974, "rating": 7.4, "poster_url": "https://example.com/p.jpg", "category": "general_movie"},
            ]
        }
        fake_availability = {
            "ok": True,
            "query": "Emmanuelle",
            "matched_query": "Emmanuelle",
            "torrents": {"cached": [], "uncached": [], "unknown": []},
            "nzb": [],
            "nzb_groups": {"drunkenslug": [], "prowlarr": [], "nzb_other": []},
            "counts": {"cached": 0, "uncached": 0, "unknown": 0, "nzb": 0, "drunkenslug": 0, "nzb_other": 0},
        }
        with patch("adult_feeds.feed_public_payload", return_value=fake_feed), \
             patch("adult_availability.resolve_cached", return_value=fake_availability):
            payload = adult_manual_smart.resolve_smart_manual(
                "Pick for me the most beautiful cast in the softcore porn movies",
                "all",
                api_key="test-key",
            )
        self.assertIsNotNone(payload)
        self.assertTrue(payload["smart_intent"]["is_smart"])
        self.assertGreaterEqual(len(payload["smart_picks"]), 1)
        self.assertIn("Emmanuelle", [p["title"] for p in payload["smart_picks"]])


if __name__ == "__main__":
    unittest.main()
