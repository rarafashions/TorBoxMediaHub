"""Unit tests for Smart Finder query intelligence and release identity."""

import unittest
from unittest.mock import patch

import adult_smart_finder as smart


def release(provider, title, **overrides):
    item = {
        "provider": provider,
        "provider_id": f"{provider}-1",
        "page_url": f"https://www.{provider}.com/video-1/sample/",
        "title": title,
        "thumb": "",
        "duration_sec": 600,
        "tags": [],
        "webdl": "",
        "quality": "",
    }
    item.update(overrides)
    return item


class QueryExpansionTests(unittest.TestCase):
    def test_typo_is_corrected_and_a_synonym_variant_is_added(self):
        result = smart.expand_queries("jilbabx")
        self.assertEqual(result["queries"], ["jilbab", "hijab"])
        self.assertTrue(result["typo_fixed"])
        self.assertEqual(result["corrections"], [{"from": "jilbabx", "to": "jilbab"}])
        self.assertEqual(result["variant"], "hijab")
        self.assertIn("jilbab", result["summary"])

    def test_unknown_token_is_left_alone(self):
        result = smart.expand_queries("zzzz")
        self.assertEqual(result["queries"], ["zzzz"])
        self.assertFalse(result["typo_fixed"])
        self.assertEqual(result["corrections"], [])

    def test_empty_query_returns_an_empty_plan(self):
        result = smart.expand_queries("")
        self.assertEqual(result["queries"], [])
        self.assertEqual(result["summary"], "")


class IntentParsingTests(unittest.TestCase):
    def test_full_intent_is_parsed_and_removed_from_the_provider_query(self):
        intent = smart.parse_intent(
            "Aktris: Siska 2021 1080p durasi 20 menit hijab"
        )
        self.assertEqual(intent["year"], 2021)
        self.assertEqual(intent["quality"]["label"], "1080p")
        self.assertEqual(intent["duration"]["target_sec"], 1200)
        self.assertEqual(intent["genres"][0]["label"], "Hijab")
        self.assertEqual(intent["actress"]["name"], "Siska")
        self.assertEqual(intent["search_query"], "siska hijab")
        self.assertTrue(intent["has_intent"])

    def test_plain_query_keeps_its_search_text(self):
        intent = smart.parse_intent("Bokep Janda")
        self.assertFalse(intent["has_intent"])
        self.assertEqual(intent["search_query"], "bokep janda")
        self.assertIsNone(intent["quality"])

    def test_profile_performer_is_recognised_with_confidence(self):
        intent = smart.parse_intent("Siska 2024", ("Siska",))
        self.assertEqual(intent["actress"]["name"], "Siska")
        self.assertEqual(intent["actress"]["source"], "profile")
        self.assertEqual(intent["actress"]["confidence"], 0.9)


class ReleaseIdentityTests(unittest.TestCase):
    def test_quality_words_and_clock_are_removed_from_the_identity(self):
        self.assertEqual(
            smart.canonical_title("Bokep Viral 1080p 12:34"),
            "bokep viral",
        )

    def test_same_duration_merges_a_fuzzy_title(self):
        left = release("eporner", "Bokep Indo Viral", duration_sec=600)
        right = release("beeg", "Bokep Indo Viral Full", duration_sec=605)
        self.assertTrue(smart.same_release(left, right))

    def test_unknown_durations_need_a_matching_thumbnail(self):
        left = release("eporner", "Bokep Indo Viral", duration_sec=0)
        right = release("beeg", "Bokep Indo Viral", duration_sec=0)
        self.assertFalse(smart.same_release(left, right))
        right["thumb"] = "https://cdn.example/a/cover.jpg"
        left["thumb"] = "https://cdn.example/a/cover.jpg"
        self.assertTrue(smart.same_release(left, right))

    def test_different_durations_do_not_merge(self):
        left = release("eporner", "Bokep Indo Viral", duration_sec=600)
        right = release("beeg", "Bokep Indo Viral", duration_sec=900)
        self.assertFalse(smart.same_release(left, right))


class ScoreAndLinkTests(unittest.TestCase):
    def test_quality_is_read_from_tags_and_title(self):
        self.assertEqual(
            smart.quality_of({"title": "Bokep 4K", "tags": []}),
            ("4K", 4),
        )
        self.assertEqual(
            smart.quality_of({"title": "Bokep", "tags": ["1080p"]}),
            ("1080p", 3),
        )
        self.assertEqual(smart.quality_of({"title": "Bokep", "tags": []}), ("", -1))

    def test_link_probe_is_cached_and_only_touches_allowed_hosts(self):
        smart._reset_link_cache()
        self.addCleanup(smart._reset_link_cache)
        first = release("eporner", "Bokep Indo", finder_score=0.5, finder_reasons=[])
        second = release("eporner", "Bokep Indo", finder_score=0.5, finder_reasons=[])
        blocked = release(
            "eporner", "Bokep Indo", page_url="https://evil.example/video-1"
        )
        with patch.object(smart, "_probe_one", return_value="dead") as probe:
            smart.probe_links([first], limit=1)
            smart.probe_links([second], limit=1)
            smart.probe_links([blocked], limit=1)
        self.assertEqual(probe.call_count, 1)
        self.assertTrue(first["dead_link"])
        self.assertTrue(second["dead_link"])
        self.assertNotIn("link_status", blocked)
        self.assertLess(first["finder_score"], 0.5)


if __name__ == "__main__":
    unittest.main()