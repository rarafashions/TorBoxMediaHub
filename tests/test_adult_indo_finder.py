"""Contract tests for the isolated Smart Indo Finder backend and route."""

import unittest
from unittest.mock import patch

import adult_indo_finder as finder
import app as tbh
import indo_sites
import routes_adult
from indo_keyword_engine import DEFAULT_KEYWORDS


def site_item(site_id, provider_id, title, **overrides):
    item = {
        "provider": site_id,
        "provider_id": provider_id,
        "page_url": f"https://{site_id}.com/video-{provider_id}/",
        "title": title,
        "thumb": "",
        "duration_sec": 0,
        "views": 10,
        "rating": 0.0,
        "date": "",
        "tags": [],
        "site_label": site_id.title(),
        "source_kind": "indo_site",
        "webdl": "ok",
    }
    item.update(overrides)
    return item


def site_payload(items, has_more=False):
    return {
        "ok": True,
        "items": list(items),
        "page": 1,
        "has_more": has_more,
        "sites": [
            {
                "id": "pornone",
                "label": "PornOne",
                "status": "ok",
                "count": len(items),
                "ms": 10,
            }
        ],
        "warnings": [],
    }


class SmartIndoFinderTests(unittest.TestCase):
    def find_with(self, items, profile=None, site_filter="", **kwargs):
        with patch.object(finder, "_profile", return_value=profile), patch.object(
            indo_sites, "search", return_value=site_payload(items)
        ) as site_search:
            payload = finder.find(site_filter=site_filter, **kwargs)
        self.site_search = site_search
        return payload

    def test_default_queries_come_from_the_keyword_engine(self):
        phrases = {
            phrase
            for group in DEFAULT_KEYWORDS.values()
            for phrase in group
        }
        for query in finder.DEFAULT_QUERIES:
            with self.subTest(query=query):
                self.assertIn(query, phrases)

    def test_finder_never_imports_english_adult_providers(self):
        with open("adult_indo_finder.py", encoding="utf-8") as handle:
            source = handle.read()
        self.assertNotIn("import adult_discovery", source)
        self.assertNotIn("import adult_providers", source)

    def test_site_cards_never_advertise_webdl(self):
        """A site page is not a TorBox download, even when a raw row says ok."""
        payload = self.find_with([site_item("websitebokep", "a1", "Judul Indo Uji")])
        item = payload["items"][0]
        self.assertEqual(item["source_kind"], "indo_site")
        self.assertEqual(item["webdl"], "unsupported")
        self.assertFalse(item["webdl_supported"])
        summary = finder._source_summary(item)
        self.assertEqual(summary["source_kind"], "indo_site")
        self.assertEqual(summary["webdl"], "unsupported")

    def test_site_cards_are_kept_by_provenance(self):
        payload = self.find_with([
            site_item("pornone", "a", "Brondong Selingkuh", duration_sec=600),
            site_item("bokepking", "b", "Random Scene", duration_sec=999),
        ])
        titles = [item["title"] for item in payload["items"]]
        self.assertEqual(sorted(titles), ["Brondong Selingkuh", "Random Scene"])
        for item in payload["items"]:
            self.assertEqual(item["category"], "indo")
            self.assertEqual(item["source_kind"], "indo_site")

    def test_search_is_forwarded_to_the_site_plane_only(self):
        payload = self.find_with([site_item("pornone", "a", "Bokep Indo")], site_filter="pornone")
        self.assertTrue(payload["ok"])
        self.assertTrue(self.site_search.called)
        for call in self.site_search.call_args_list:
            self.assertEqual(call.args[1], "pornone")

    def test_duplicate_pages_are_collapsed(self):
        shared = site_item("pornone", "same", "Bokep Indo Sama", duration_sec=120)
        payload = self.find_with([shared, shared])
        self.assertEqual(len(payload["items"]), 1)

    def test_sort_duration_size_and_quality(self):
        items = [
            site_item("pornone", "a", "Bokep Cepat", duration_sec=60),
            site_item("pornone", "b", "Bokep Panjang 1080p", duration_sec=1800, tags=["1080p"]),
            site_item("pornone", "c", "Bokep 4K", duration_sec=300, tags=["4k"]),
        ]
        self.assertEqual(
            [item["provider_id"] for item in self.find_with(items, sort="duration")["items"]],
            ["b", "c", "a"],
        )
        ordered = self.find_with(items, sort="quality")["items"]
        self.assertEqual([item["provider_id"] for item in ordered], ["c", "b", "a"])
        self.assertEqual(ordered[0]["quality"], "4K")
        self.assertEqual(ordered[1]["quality"], "1080p")

    def test_typo_correction_and_synonym_expansion_are_exposed(self):
        payload = self.find_with(
            [site_item("pornone", "a", "Bokep Jilbab Cantik")],
            query="jilbabx",
        )
        self.assertEqual(payload["queries"], ["jilbab", "hijab"])
        self.assertTrue(payload["expansion"]["typo_fixed"])

    def test_intent_year_quality_and_duration_filter(self):
        items = [
            site_item(
                "pornone", "a", "Bokep Janda 2021 1080p", duration_sec=1200,
                tags=["1080p"], date="2021-05-01",
            ),
            site_item(
                "pornone", "b", "Bokep Janda 2019 720p", duration_sec=1200,
                tags=["720p"], date="2019-05-01",
            ),
        ]
        payload = self.find_with(items, query="bokep janda 2021 1080p durasi 20 menit")
        intent = payload["intent"]
        self.assertEqual(intent["year"], 2021)
        self.assertEqual(intent["quality"]["label"], "1080p")
        self.assertEqual([item["provider_id"] for item in payload["items"]], ["a"])

    def test_duplicate_releases_across_sites_are_merged(self):
        items = [
            site_item("pornone", "a", "Bokep Indo Viral", duration_sec=600),
            site_item(
                "bokepking", "b", "Bokep Indo Viral", duration_sec=605,
                site_label="KingBokep",
            ),
        ]
        payload = self.find_with(items)
        self.assertEqual(len(payload["items"]), 1)
        self.assertEqual(payload["duplicates_merged"], 1)
        self.assertEqual(payload["items"][0]["also_on"][0]["provider"], "bokepking")

    def test_dead_link_probe_is_cached_and_lowers_the_score(self):
        self.addCleanup(finder.smart._reset_link_cache)
        finder.smart._reset_link_cache()
        with patch.object(finder.smart, "_probe_one", return_value="dead"):
            payload = self.find_with(
                [site_item("pornone", "a", "Bokep Indo Panas", duration_sec=600)],
                check_links=True,
            )
        item = payload["items"][0]
        self.assertTrue(item["dead_link"])

    def test_invalid_sort_and_query_are_rejected(self):
        with self.assertRaises(finder.IndoFinderError):
            finder.find(sort="views")
        with self.assertRaises(finder.IndoFinderError):
            finder.find(query="a")

    def test_feeder_snapshot_lists_only_indo_sites(self):
        payload = finder.feeders_payload()
        ids = {row["id"] for row in payload["sites"]}
        self.assertEqual(ids, {site["id"] for site in indo_sites.enabled_sites()})
        self.assertEqual(payload["count"], len(ids))
        self.assertNotIn("live", payload)
        self.assertNotIn("reference", payload)
        self.assertIn("English Adult", payload["note"])

    def test_payload_declares_the_indo_auto_add_category(self):
        payload = self.find_with([site_item("pornone", "a", "Bokep Indo")])
        self.assertEqual(payload["auto_add"]["category"], "indo")
        self.assertTrue(payload["auto_add"]["enabled"])
        self.assertEqual(payload["source"], "indo_site")


class SmartIndoFinderRouteTests(unittest.TestCase):
    def test_route_returns_the_finder_payload(self):
        payload = {"ok": True, "items": [], "queries": ["bokep", "indonesian"]}
        with patch.object(routes_adult.adult_indo, "find", return_value=payload) as find:
            response = tbh.app.test_client().get(
                "/api/adult/indo-finder?sort=quality&page=2&q=indonesian"
            )
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertEqual(response.get_json()["queries"], ["bokep", "indonesian"])
        find.assert_called_once_with(
            query="indonesian",
            page="2",
            sort="quality",
            check_links=True,
            site_filter="",
        )

    def test_route_allows_disabling_the_link_probe(self):
        payload = {"ok": True, "items": [], "queries": []}
        with patch.object(routes_adult.adult_indo, "find", return_value=payload) as find:
            response = tbh.app.test_client().get("/api/adult/indo-finder?links=0")
        self.assertEqual(response.status_code, 200, response.get_data(as_text=True))
        self.assertFalse(find.call_args.kwargs["check_links"])

    def test_route_ignores_provider_filter(self):
        payload = {"ok": True, "items": [], "queries": []}
        with patch.object(routes_adult.adult_indo, "find", return_value=payload) as find:
            tbh.app.test_client().get("/api/adult/indo-finder?providers=eporner")
        self.assertNotIn("provider_filter", find.call_args.kwargs)
        self.assertNotIn("with_sites", find.call_args.kwargs)

    def test_invalid_sort_returns_400_without_searching(self):
        response = tbh.app.test_client().get("/api/adult/indo-finder?sort=views")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])
        self.assertIn("Urutan tidak dikenal", response.get_json()["error"])


if __name__ == "__main__":
    unittest.main()
