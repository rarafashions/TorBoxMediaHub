"""Isolation tests for the Indonesian site plane in Smart Indo Finder."""

import unittest
from unittest.mock import patch

import adult_indo_finder as finder
import indo_sites


def site_item(site_id, provider_id, title, **overrides):
    item = {
        "provider": site_id,
        "provider_id": provider_id,
        "page_url": f"https://{site_id}.com/video-{provider_id}/",
        "title": title,
        "duration_sec": 100,
        "source_kind": "indo_site",
        "site_label": site_id.title(),
        "content": "indo",
    }
    item.update(overrides)
    return item


class FinderSitePlaneTests(unittest.TestCase):
    def setUp(self):
        indo_sites.reset_state_for_tests()

    def _site_payload(self, items, has_more=False):
        return {
            "ok": True,
            "items": list(items),
            "sites": [{"id": "pornone", "label": "PornOne", "status": "ok", "count": len(items), "ms": 1}],
            "warnings": [],
            "has_more": has_more,
        }

    def test_search_touches_only_the_site_plane(self):
        with patch.object(indo_sites, "search", return_value=self._site_payload([
            site_item("pornone", "279830569", "Indonesia Selingkuh", duration_sec=180),
        ])) as site_search, patch.object(
            finder.smart, "score_item", wraps=finder.smart.score_item
        ):
            payload = finder.find("selingkuh")
        self.assertTrue(payload["ok"])
        self.assertEqual([row["id"] for row in payload["sites"]], ["pornone"])
        self.assertTrue(site_search.called)
        self.assertIn("selingkuh", payload["queries"])
        for call in site_search.call_args_list:
            self.assertIn(call.args[0], payload["queries"])
            self.assertNotIn("eporner", str(call.args))

    def test_site_items_are_indo_without_the_classifier(self):
        plain = site_item("websitebokep", "x", "Brondong Selingkuh", duration_sec=10)
        verdict = finder._match(dict(plain), False)
        self.assertIsNotNone(verdict)
        self.assertTrue(verdict["is_indo"])
        self.assertEqual(verdict["category"], "indo")
        self.assertEqual(verdict["finder_reason"], "situs-indo")

    def test_site_filter_is_forwarded(self):
        with patch.object(indo_sites, "search", return_value=self._site_payload([])) as site_search:
            finder.find("bokep", site_filter="pornone")
        self.assertEqual(site_search.call_args.args[1], "pornone")

    def test_site_failure_never_breaks_the_finder(self):
        with patch.object(
            indo_sites,
            "search",
            return_value={
                "ok": False,
                "items": [],
                "sites": [{"id": "pornone", "label": "PornOne", "status": "error", "code": "timeout"}],
                "warnings": [{"provider": "pornone", "code": "timeout", "message": "PornOne timeout"}],
                "has_more": False,
            },
        ):
            payload = finder.find("selingkuh")
        self.assertTrue(payload["ok"])
        self.assertTrue(any(row.get("code") == "timeout" for row in payload["warnings"]))

    def test_feeders_payload_lists_indo_sites_only(self):
        payload = finder.feeders_payload()
        ids = {row["id"] for row in payload["sites"]}
        self.assertIn("pornone", ids)
        self.assertIn("bokepking", ids)
        self.assertEqual(payload["sites"][0]["status"], "live")
        self.assertNotIn("live", payload)
        self.assertNotIn("candidates", payload)


if __name__ == "__main__":
    unittest.main()