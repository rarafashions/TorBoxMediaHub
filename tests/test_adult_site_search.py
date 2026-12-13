"""Tests for the registry-site search plane used by Adults Media Finder.

Every fixture is synthetic HTML built from the markup the three verified sites
publish today.  The tests run offline: ``adult_site_search._fetch`` is patched,
and a guard proves the Finder endpoints never touch ThePornDB.
"""

import unittest
from unittest.mock import patch

import adult_availability
import adult_local_sources
import adult_site_search
import app as app_module
import routes_adult


class FakePage:
    """Minimal requests-like response for adult_site_search._read_body."""

    def __init__(self, text="", status_code=200, url="https://www.teamskeet.com/search"):
        self.status_code = status_code
        self.url = url
        self.encoding = "utf-8"
        self._text = str(text or "")

    def iter_content(self, chunk_size=65536):
        yield self._text.encode("utf-8")

    def close(self):
        pass


TEAMSKEEt_HTML = """
<html><body>
<a class="vcard" href="/movies/sample-massage-one/">
  <img src="https://cdn.teamskeet.com/thumb-one.jpg" alt="Sample Massage One">
  <span class="vcard-title">Sample Massage One</span>
  <span class="vcard-series">Massage</span>
  <span class="vcard-views">Sample Performer</span>
</a>
</body></html>
"""

PRIVATE_HTML = """
<html><body>
<ul id="search_results">
  <li class="card">
    <div class="scene">
      <a href="/scene/sample-massage-two" title="Private HD porn video: Sample Massage Two - Private">
        <img src="https://pcom77.st-content.com/thumb-two.jpg" alt="">
      </a>
      <div class="desc-scene">
        <h3><a href="/scene/sample-massage-two">Sample Massage Two</a></h3>
        <div class="scene-models"><a>Sample Model</a></div>
        <div class="description-result">Sample private description.</div>
      </div>
    </div>
  </li>
</ul>
</body></html>
"""

CHERRY_HTML = """
<html><body>
<div class="item-update item-video">
  <a href="/trailers/sample-massage-three" title="Sample Massage Three">
    <img class="video_placeholder" src="https://cdn.cherrypimps.com/thumb-three.jpg">
  </a>
  <span class="item-date">Sample Site - 12:34 - January 2, 2026</span>
  <span class="item-sitename">Sample Site</span>
  <span class="item-models"><a>Sample Model Two</a></span>
</div>
</body></html>
"""

RELEASE_HTML = """
<html><head>
<meta property="og:title" content="Sample Massage One">
<meta property="og:description" content="Official page synopsis.">
<meta property="og:image" content="https://cdn.teamskeet.com/poster-one.jpg">
<meta property="og:video:duration" content="1260">
</head><body></body></html>
"""

PAGES = {
    "teamskeet": TEAMSKEEt_HTML,
    "private": PRIVATE_HTML,
    "cherrypimps": CHERRY_HTML,
}


class SiteSearchTestBase(unittest.TestCase):
    def setUp(self):
        adult_site_search.reset_state_for_tests()
        self.client = app_module.app.test_client()

    def tearDown(self):
        adult_site_search.reset_state_for_tests()


class ParserTests(SiteSearchTestBase):
    def test_teamskeet_card_is_normalised(self):
        with patch.object(
            adult_site_search,
            "_fetch",
            return_value={"ok": True, "text": TEAMSKEEt_HTML},
        ):
            payload = adult_site_search.search(
                query="massage", site_id="teamskeet", per_page=24
            )
        self.assertTrue(payload["ok"])
        self.assertEqual(len(payload["items"]), 1)
        item = payload["items"][0]
        self.assertEqual(item["provider"], "teamskeet")
        self.assertEqual(item["provider_id"], "sample-massage-one")
        self.assertEqual(item["title"], "Sample Massage One")
        self.assertEqual(item["page_url"], "https://www.teamskeet.com/movies/sample-massage-one/")
        self.assertEqual(item["poster_url"], "https://cdn.teamskeet.com/thumb-one.jpg")
        self.assertEqual(item["site"], "Team Skeet")
        self.assertEqual(item["content"], "english_adult")
        self.assertEqual(item["source_kind"], "registry_site")
        self.assertIn("Sample Performer", item["performers"])
        self.assertTrue(item["webdl_note"])

    def test_private_card_uses_scene_page_and_models(self):
        with patch.object(
            adult_site_search, "_fetch", return_value={"ok": True, "text": PRIVATE_HTML}
        ):
            payload = adult_site_search.search(
                query="massage", site_id="private", per_page=24
            )
        self.assertEqual(len(payload["items"]), 1)
        item = payload["items"][0]
        self.assertEqual(item["provider"], "private")
        self.assertEqual(item["page_url"], "https://www.private.com/scene/sample-massage-two")
        self.assertEqual(item["title"], "Sample Massage Two")
        self.assertEqual(item["description"], "Sample private description.")
        self.assertEqual(item["performers"], ["Sample Model"])
        self.assertEqual(item["poster_url"], "https://pcom77.st-content.com/thumb-two.jpg")

    def test_cherrypimps_card_reads_date_duration_and_site(self):
        with patch.object(
            adult_site_search, "_fetch", return_value={"ok": True, "text": CHERRY_HTML}
        ):
            payload = adult_site_search.search(
                query="massage", site_id="cherrypimps", per_page=24
            )
        item = payload["items"][0]
        self.assertEqual(item["page_url"], "https://www.cherrypimps.com/trailers/sample-massage-three")
        self.assertEqual(item["duration_sec"], 754)
        self.assertEqual(item["date"], "January 2, 2026")
        self.assertEqual(item["tags"][0], "Sample Site")
        self.assertEqual(item["performers"], ["Sample Model Two"])


class SearchBehaviourTests(SiteSearchTestBase):
    def test_all_search_ready_sites_are_merged(self):
        urls = []

        def fake_fetch(url, site):
            urls.append(url)
            return {"ok": True, "text": PAGES[site["id"]]}

        with patch.object(adult_site_search, "_fetch", side_effect=fake_fetch):
            payload = adult_site_search.search(
                query="massage", content="english_adult", per_page=24
            )
        self.assertEqual(
            {item["provider"] for item in payload["items"]},
            {"teamskeet", "private", "cherrypimps"},
        )
        self.assertEqual(len(urls), 3)
        self.assertTrue(all("massage" in url for url in urls))
        self.assertEqual(payload["metadata_source"], "website")

    def test_selected_multiple_sites_are_merged(self):
        urls = []

        def fake_fetch(url, site):
            urls.append(site["id"])
            return {"ok": True, "text": PAGES[site["id"]]}

        with patch.object(adult_site_search, "_fetch", side_effect=fake_fetch):
            payload = adult_site_search.search(
                query="massage",
                site_ids=["teamskeet", "private"],
                content="english_adult",
                per_page=24,
            )
        self.assertEqual(set(urls), {"teamskeet", "private"})
        self.assertEqual(
            {item["provider"] for item in payload["items"]},
            {"teamskeet", "private"},
        )

    def test_multiple_sites_require_a_query(self):
        with self.assertRaises(adult_site_search.SiteSearchError):
            adult_site_search.search(site_ids=["teamskeet", "private"])

    def test_query_is_encoded_and_never_translated(self):
        urls = []

        def fake_fetch(url, site):
            urls.append(url)
            return {"ok": True, "text": ""}

        with patch.object(adult_site_search, "_fetch", side_effect=fake_fetch):
            adult_site_search.search(query="massage & oil", site_id="teamskeet")
        self.assertEqual(
            urls,
            ["https://www.teamskeet.com/search?filter=massage%20%26%20oil"],
        )

    def test_site_without_public_search_is_manual_only(self):
        payload = adult_site_search.search(query="massage", site_id="heyzo")
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["manual_sites"][0]["id"], "heyzo")
        self.assertTrue(payload["manual_sites"][0]["site_url"].startswith("https://"))
        self.assertIn("manual", payload["manual_sites"][0]["note"].lower())

    def test_jav_group_reports_manual_sites_instead_of_an_error(self):
        payload = adult_site_search.search(query="sample", content="jav")
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["items"], [])
        self.assertTrue(payload["manual_sites"])
        self.assertTrue(
            all(site["site_url"].startswith("https://") for site in payload["manual_sites"])
        )
        self.assertIn("manual", payload["message"].lower())

    def test_page_two_uses_registry_page_parameter(self):
        urls = []

        def fake_fetch(url, site):
            urls.append(url)
            return {"ok": True, "text": ""}

        with patch.object(adult_site_search, "_fetch", side_effect=fake_fetch):
            adult_site_search.search(query="massage", site_id="private", page=2)
        self.assertTrue(urls[0].endswith("&page=2"))

    def test_short_query_is_rejected(self):
        with self.assertRaises(adult_site_search.SiteSearchError):
            adult_site_search.search(query="a", site_id="teamskeet")

    def test_unknown_site_is_rejected(self):
        with self.assertRaises(adult_site_search.SiteSearchError):
            adult_site_search.search(query="massage", site_id="not-a-site")

    def test_fetch_rejects_redirect_outside_site(self):
        site = adult_site_search.adult_registry.get_site("teamskeet")
        page = FakePage(url="https://attacker.example/search?filter=x")
        with patch.object(adult_site_search.HTTP_SESSION, "get", return_value=page):
            result = adult_site_search._fetch(
                "https://www.teamskeet.com/search?filter=x", site
            )
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "redirect")

    def test_detail_reads_release_page_metadata(self):
        with patch.object(
            adult_site_search, "_fetch", return_value={"ok": True, "text": RELEASE_HTML}
        ):
            payload = adult_site_search.detail(
                "teamskeet", "https://www.teamskeet.com/movies/sample-massage-one/"
            )
        self.assertEqual(payload["title"], "Sample Massage One")
        self.assertEqual(payload["description"], "Official page synopsis.")
        self.assertEqual(payload["poster_url"], "https://cdn.teamskeet.com/poster-one.jpg")
        self.assertEqual(payload["duration_sec"], 1260)
        self.assertEqual(payload["metadata_source"], "website")

    def test_detail_rejects_foreign_url(self):
        with self.assertRaises(adult_site_search.SiteSearchError):
            adult_site_search.detail("teamskeet", "https://not-teamskeet.example/x")

    def test_private_thumbnail_is_rejected(self):
        self.assertEqual(adult_site_search._thumb("https://127.0.0.1/cover.jpg"), "")
        self.assertEqual(
            adult_site_search._thumb("https://cdn.example.com/cover.jpg"),
            "https://cdn.example.com/cover.jpg",
        )


class FinderEndpointTests(SiteSearchTestBase):
    def test_search_endpoint_never_calls_theporndb(self):
        def fake_fetch(url, site):
            return {"ok": True, "text": PAGES[site["id"]]}

        with patch.object(adult_site_search, "_fetch", side_effect=fake_fetch), patch.object(
            routes_adult.adult_catalog, "_request", side_effect=AssertionError("TPDB called")
        ), patch.object(
            app_module.meta_eng.HTTP_SESSION, "get", side_effect=AssertionError("TPDB HTTP")
        ):
            response = self.client.get(
                "/api/adult/finder/search",
                query_string={"q": "massage", "content": "english_adult"},
            )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["metadata_source"], "website")
        self.assertEqual(len(body["items"]), 3)

    def test_search_endpoint_accepts_multiple_sites(self):
        rows = {"items": [{"provider": "teamskeet"}, {"provider": "private"}], "ok": True}
        with patch.object(adult_site_search, "search", return_value=rows) as search:
            response = self.client.get(
                "/api/adult/finder/search",
                query_string={"q": "massage", "sites": "teamskeet,private"},
            )
        self.assertEqual(response.status_code, 200)
        items = response.get_json()["items"]
        # The endpoint keeps the provider rows and adds the canonical Discovery
        # keys (Fase 12.1), so compare the original fields, not the whole dict.
        self.assertEqual([row["provider"] for row in items], ["teamskeet", "private"])
        for row in items:
            self.assertIn("poster", row)
            self.assertIn("library_state", row)
            self.assertIn("capabilities", row)
        self.assertEqual(search.call_args.kwargs["site_ids"], "teamskeet,private")

    def test_release_endpoint_returns_cached_card_and_page_metadata(self):
        with patch.object(
            adult_site_search, "_fetch", return_value={"ok": True, "text": TEAMSKEEt_HTML}
        ):
            adult_site_search.search(query="massage", site_id="teamskeet")
        with patch.object(
            adult_site_search, "_fetch", return_value={"ok": True, "text": RELEASE_HTML}
        ):
            response = self.client.get(
                "/api/adult/finder/release",
                query_string={
                    "site": "teamskeet",
                    "url": "https://www.teamskeet.com/movies/sample-massage-one/",
                },
            )
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["ok"])
        self.assertEqual(body["title"], "Sample Massage One")
        self.assertEqual(body["item"]["provider_id"], "sample-massage-one")
        self.assertEqual(body["metadata_source"], "website")

    def test_related_endpoint_uses_session_cards_only(self):
        with patch.object(
            adult_site_search, "_fetch", return_value={"ok": True, "text": TEAMSKEEt_HTML}
        ):
            adult_site_search.search(query="massage", site_id="teamskeet")
        response = self.client.get(
            "/api/adult/finder/related",
            query_string={
                "site": "teamskeet",
                "url": "https://www.teamskeet.com/movies/sample-massage-one/",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["items"], [])

    def test_availability_endpoint_reuses_indexer_result_shape(self):
        with patch.object(
            adult_site_search, "_fetch", return_value={"ok": True, "text": TEAMSKEEt_HTML}
        ):
            adult_site_search.search(query="massage", site_id="teamskeet")
        fake = {
            "ok": True,
            "query": "Sample Massage One",
            "counts": {"cached": 1},
            "torrents": {"cached": [], "uncached": [], "unknown": []},
            "nzb": [],
        }
        with patch.object(
            routes_adult.db, "get_settings", return_value={"torbox_api_key": "tb-test"}
        ), patch.object(
            routes_adult.adult_availability, "resolve_cached", return_value=dict(fake)
        ) as mocked:
            response = self.client.get(
                "/api/adult/finder/availability",
                query_string={
                    "site": "teamskeet",
                    "url": "https://www.teamskeet.com/movies/sample-massage-one/",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["counts"]["cached"], 1)
        self.assertEqual(mocked.call_count, 1)

    def test_sources_endpoint_uses_registry_page_only(self):
        with patch.object(
            adult_site_search, "_fetch", return_value={"ok": True, "text": TEAMSKEEt_HTML}
        ):
            adult_site_search.search(query="massage", site_id="teamskeet")
        fake = {
            "ok": True,
            "streams": [],
            "warnings": [],
            "capability": "page",
            "page_allowed": True,
        }
        with patch.object(
            routes_adult.adult_local_sources, "sources_for", return_value=dict(fake)
        ) as mocked:
            response = self.client.get(
                "/api/adult/finder/sources",
                query_string={
                    "site": "teamskeet",
                    "url": "https://www.teamskeet.com/movies/sample-massage-one/",
                },
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["capability"], "page")
        self.assertEqual(mocked.call_count, 1)
        release = mocked.call_args[0][0]
        self.assertEqual(release["provider"], "teamskeet")
        self.assertEqual(release["url"], "https://www.teamskeet.com/movies/sample-massage-one/")

    def test_sources_endpoint_rejects_foreign_url(self):
        response = self.client.get(
            "/api/adult/finder/sources",
            query_string={"site": "teamskeet", "url": "https://attacker.example/x"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])


if __name__ == "__main__":
    unittest.main()
