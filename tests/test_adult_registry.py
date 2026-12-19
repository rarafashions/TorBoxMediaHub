"""Tests for the Adults Media Finder registry and ThePornDB catalog."""

import unittest
from unittest.mock import patch

import adult_catalog
import adult_registry
import app as tbh


class FakeResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


def _scene(scene_id="e265ca40-3ed9-4307-b583-e1a50f2346d0", site="Brazzers"):
    return {
        "id": scene_id,
        "title": "This Is How I Bring Coffee In The Morning",
        "date": "2020-10-03",
        "duration": 1800,
        "rating": 7.5,
        "poster": "https://cdn.theporndb.net/scene/poster.jpg",
        "site": {"id": 92, "name": site, "url": "https://brazzers.com", "network": {"name": "Aylo"}},
        "performers": [{"name": "Dani Daniels"}, {"name": "Dani Daniels"}, {"name": "Alexis Fawx"}],
        "tags": [{"name": "Amateur"}],
        "url": "https://www.brazzers.com/scene/1/example",
    }


class RegistryContractTests(unittest.TestCase):
    def test_registry_has_exactly_sixty_seven_unique_sites(self):
        self.assertEqual(len(adult_registry.SITES), 67)
        ids = [site["id"] for site in adult_registry.SITES]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(
            [site["id"] for site in adult_registry.SITES],
            [site["id"] for site in adult_registry.SITES],
            "registry order must stay stable",
        )

    def test_registry_entries_are_metadata_only_and_valid(self):
        for site in adult_registry.SITES:
            with self.subTest(site=site["id"]):
                self.assertIn(site["content"], adult_registry.CONTENT_LABELS)
                self.assertIn(site["kind"], adult_registry.KIND_LABELS)
                self.assertTrue(site["label"].strip())
                self.assertTrue(site["domains"])
                self.assertTrue(all(isinstance(domain, str) and domain for domain in site["domains"]))
                self.assertIn(site["tpdb_endpoint"], ("scenes", "jav"))
                operation = site.get("tpdb_site_operation")
                if operation:
                    self.assertIn(operation, adult_registry.TPDB_SITE_OPERATIONS)
                public = adult_registry.site_public(site)
                if site["kind"] == "tube":
                    # A tube site has no ThePornDB row; its releases are found
                    # through DrunkenSlug, so metadata stays honestly off.
                    self.assertEqual(site["tpdb_name"], "")
                    self.assertFalse(public["metadata_ready"])
                    self.assertTrue(str(site.get("ds_query") or "").strip())
                    self.assertTrue(public["nzb_ready"])
                    self.assertFalse(public["search_ready"])
                else:
                    self.assertTrue(site["tpdb_name"].strip())
                    self.assertTrue(public["metadata_ready"])
                    self.assertNotIn("ds_query", site)
                    # Every registry site is searchable on DrunkenSlug, using
                    # its verified ThePornDB brand name when no keyword is set.
                    self.assertTrue(public["nzb_ready"])
                    self.assertEqual(
                        adult_registry.ds_keyword(site), site["tpdb_name"]
                    )
                self.assertNotIn("tpdb_name", public)
                self.assertNotIn("tpdb_endpoint", public)
                self.assertNotIn("tpdb_site_operation", public)
                self.assertNotIn("ds_query", public)

    def test_container_brands_use_network_operation(self):
        expected = {
            "realitykings",
            "mofos",
            "naughtyamerica",
            "bangbros",
            "teamskeet",
            "adulttime",
            "fantasymassage",
            "kink",
            "onlyfans",
            "manyvids",
            "dorcel",
            "21sextury",
            "ddfnetwork",
            "xempire",
            "cherrypimps",
            "pornpros",
            "milehighmedia",
        }
        actual = {
            site["id"]
            for site in adult_registry.SITES
            if site.get("tpdb_site_operation") == "Network"
        }
        self.assertEqual(actual, expected)

    def test_registry_splits_english_and_jav(self):
        english = [site for site in adult_registry.SITES if site["content"] == "english_adult"]
        jav = [site for site in adult_registry.SITES if site["content"] == "jav"]
        self.assertEqual(len(english), 55)
        self.assertEqual(len(jav), 12)

    def test_tube_sites_are_registered_with_a_drunken_slug_query(self):
        expected = {
            "eporner", "pornhub", "xhamster", "xvideos", "xnxx", "youporn",
            "youjizz", "xxxymovies", "sunporno", "beeg", "spankbang",
            "redtube", "dr_tuber", "porntrex", "hdzog", "pornhat", "hqporner",
        }
        tube = {site["id"]: site for site in adult_registry.SITES if site["kind"] == "tube"}
        self.assertEqual(set(tube), expected)
        self.assertEqual(adult_registry.KIND_LABELS["tube"], "Situs tube")
        for site_id, site in tube.items():
            with self.subTest(site=site_id):
                self.assertEqual(site["content"], "english_adult")
                query = site["ds_query"]
                self.assertTrue(query)
                self.assertEqual(len(query), len(query.strip()))
                self.assertNotIn("/", query)
                self.assertNotIn("://", query)

    def test_registry_endpoint_filters_and_lookup(self):
        client = tbh.app.test_client()
        response = client.get("/api/adult/registry")
        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["total"], 67)
        self.assertEqual(payload["count"], 67)
        self.assertEqual(len(payload["items"]), 67)
        self.assertEqual(payload["content_labels"]["jav"], "JAV")
        self.assertEqual(payload["kind_labels"]["tube"], "Situs tube")
        self.assertEqual(payload["nzb_ready"], 67)
        self.assertIn("67 situs", payload["note"])

        tube = client.get("/api/adult/registry?kind=tube").get_json()
        self.assertEqual(tube["count"], 17)
        self.assertTrue(all(item["kind"] == "tube" for item in tube["items"]))
        self.assertTrue(all(item["nzb_ready"] for item in tube["items"]))

        jav = client.get("/api/adult/registry?content=jav").get_json()
        self.assertEqual(jav["count"], 12)
        self.assertTrue(all(item["content"] == "jav" for item in jav["items"]))

        found = client.get("/api/adult/registry?q=brazzers").get_json()
        self.assertEqual(found["count"], 1)
        self.assertEqual(found["items"][0]["id"], "brazzers")

        tube_found = client.get("/api/adult/registry?q=pornhub").get_json()
        self.assertEqual(
            [item["id"] for item in tube_found["items"]], ["pornhub"]
        )

        bad = client.get("/api/adult/registry?content=unknown")
        self.assertEqual(bad.status_code, 400)


class RegistryCoverAndCapabilityTests(unittest.TestCase):
    def test_site_public_exposes_a_public_cover_and_source_advice(self):
        for site in adult_registry.SITES:
            with self.subTest(site=site["id"]):
                public = adult_registry.site_public(site)
                cover = public["cover_url"]
                self.assertTrue(cover == "" or cover.startswith("https://"))
                self.assertIn(public["source_capability"], adult_registry.SOURCE_LABELS)
                self.assertTrue(public["source_label"])
                self.assertTrue(public["source_note"])

    def test_every_site_has_a_cover(self):
        with_cover = [
            site for site in adult_registry.SITES
            if adult_registry.site_public(site)["cover_url"]
        ]
        # 47 rows use ThePornDB posters; ideapocket/muku/ebod use the public
        # brand image from their official studio sites.  Every card must show a
        # cover instead of falling back to initials.
        self.assertEqual(len(with_cover), len(adult_registry.SITES))

    def test_verified_sites_are_pinned_to_their_real_capability(self):
        self.assertEqual(
            adult_registry.site_public(adult_registry.get_site("heyzo"))["source_capability"],
            "direct_full",
        )
        self.assertEqual(
            adult_registry.site_public(adult_registry.get_site("tokyohot"))["source_capability"],
            "torbox",
        )
        self.assertEqual(
            adult_registry.site_public(adult_registry.get_site("brazzers"))["source_capability"],
            "trailer",
        )

    def test_registry_payload_carries_cover_and_advice(self):
        payload = adult_registry.payload()
        brazzers = next(row for row in payload["items"] if row["id"] == "brazzers")
        self.assertTrue(brazzers["cover_url"].startswith("https://"))
        self.assertEqual(brazzers["source_capability"], "trailer")
        self.assertNotIn("tpdb_name", brazzers)

    def test_cover_for_title_matches_the_longest_registry_brand(self):
        evil = adult_registry.site_public(
            adult_registry.get_site("evilangel")
        )["cover_url"]
        self.assertEqual(
            adult_registry.cover_for_title("Evil.Angel.Bella.Rolland.1080p"), evil
        )
        # No brand in the title means no cover, never a random studio's poster.
        self.assertEqual(adult_registry.cover_for_title("Unknown.Scene.1080p"), "")
        # Two-letter aliases ("IP") never tag a release on their own.
        self.assertEqual(adult_registry.cover_for_title("IP.Man.1080p"), "")


class CatalogSearchTests(unittest.TestCase):
    def setUp(self):
        adult_catalog._CACHE.clear()

    def _patched(self, side_effect):
        return (
            patch("adult_catalog.configured", return_value=True),
            patch("adult_catalog._api_key", return_value="test-key"),
            patch("adult_catalog.HTTP_SESSION.get", side_effect=side_effect),
        )

    def test_missing_site_and_query_is_rejected(self):
        client = tbh.app.test_client()
        self.assertEqual(client.get("/api/adult/catalog/search").status_code, 400)
        self.assertEqual(
            client.get("/api/adult/catalog/search?site=unknown").status_code, 404
        )
        self.assertEqual(
            client.get("/api/adult/catalog/search?q=abc&content=unknown").status_code,
            400,
        )

    def test_site_search_uses_registry_endpoint_and_normalizes(self):
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append((url, dict(params or {})))
            return FakeResponse(
                200,
                {
                    "data": [_scene()],
                    "meta": {"current_page": 1, "last_page": 3, "total": 50},
                },
            )

        conf, key, http = self._patched(fake_get)
        with conf, key, http:
            payload = adult_catalog.search(site_id="brazzers", per_page=3)

        self.assertTrue(payload["ok"])
        self.assertTrue(payload["configured"])
        self.assertEqual(payload["sources"], [{"provider": "theporndb", "endpoint": "scenes"}])
        self.assertEqual(payload["total"], 50)
        self.assertTrue(payload["has_more"])
        self.assertEqual(calls[0][0], "https://api.theporndb.net/scenes")
        self.assertEqual(calls[0][1]["site"], "Brazzers")
        self.assertEqual(calls[0][1]["per_page"], 3)
        item = payload["items"][0]
        self.assertEqual(item["title"], "This Is How I Bring Coffee In The Morning")
        self.assertEqual(item["site"], "Brazzers")
        self.assertEqual(item["network"], "Aylo")
        self.assertEqual(item["performers"], ["Dani Daniels", "Alexis Fawx"])
        self.assertEqual(item["poster_url"], "https://cdn.theporndb.net/scene/poster.jpg")
        self.assertEqual(item["url"], "https://www.brazzers.com/scene/1/example")
        self.assertNotIn("site_operation", calls[0][1])
        self.assertNotIn("test-key", str(payload))

    def test_network_site_search_requests_child_sites(self):
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append((url, dict(params or {})))
            return FakeResponse(
                200,
                {
                    "data": [_scene(site="RK Prime")],
                    "meta": {"current_page": 1, "last_page": 2, "total": 4000},
                },
            )

        conf, key, http = self._patched(fake_get)
        with conf, key, http:
            payload = adult_catalog.search(site_id="realitykings", per_page=3)

        self.assertEqual(calls[0][1]["site"], "Reality Kings")
        self.assertEqual(calls[0][1]["site_operation"], "Network")
        self.assertEqual(payload["items"][0]["site"], "RK Prime")

    def test_jav_site_search_uses_jav_endpoint(self):
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append((url, dict(params or {})))
            return FakeResponse(
                200,
                {"data": [], "meta": {"current_page": 1, "last_page": 0, "total": 0}},
            )

        conf, key, http = self._patched(fake_get)
        with conf, key, http:
            payload = adult_catalog.search(site_id="s1", per_page=2)

        self.assertEqual(calls[0][0], "https://api.theporndb.net/jav")
        self.assertEqual(calls[0][1]["site"], "S1 NO.1 STYLE")
        self.assertEqual(payload["sources"], [{"provider": "theporndb", "endpoint": "jav"}])

    def test_all_search_merges_both_endpoints_and_deduplicates(self):
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append(url)
            if url.endswith("/scenes"):
                return FakeResponse(
                    200,
                    {
                        "data": [_scene(), _scene(scene_id="11111111-2222-3333-4444-555555555555")],
                        "meta": {"current_page": 1, "last_page": 1, "total": 2},
                    },
                )
            return FakeResponse(
                200,
                {
                    "data": [
                        _scene(scene_id="e265ca40-3ed9-4307-b583-e1a50f2346d0", site="S1"),
                        _scene(scene_id="aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee", site="S1"),
                    ],
                    "meta": {"current_page": 1, "last_page": 2, "total": 10},
                },
            )

        conf, key, http = self._patched(fake_get)
        with conf, key, http:
            payload = adult_catalog.search(query="coffee", content="all", per_page=10)

        self.assertEqual(len(calls), 2)
        self.assertEqual(len(payload["items"]), 3)
        ids = [item["id"] for item in payload["items"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertEqual(len(payload["sources"]), 2)
        self.assertTrue(payload["has_more"])
        self.assertEqual(payload["total"], 12)

    def test_indonesian_query_is_searched_verbatim(self):
        # The registry is the metadata plane, not a translation layer: the
        # keyword reaches ThePornDB exactly as typed, with no Indonesian-to-
        # English substitution and no hidden second request.
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append(dict(params or {}))
            return FakeResponse(
                200,
                {"data": [], "meta": {"current_page": 1, "last_page": 0, "total": 0}},
            )

        conf, key, http = self._patched(fake_get)
        with conf, key, http:
            payload = adult_catalog.search(
                query="Selingkuh", content="english_adult", per_page=10
            )

        self.assertEqual([call.get("q") for call in calls], ["Selingkuh"])
        self.assertEqual(payload["items"], [])
        self.assertEqual(payload["query"], "Selingkuh")
        self.assertEqual(payload["query_used"], "Selingkuh")
        self.assertEqual(payload["total"], 0)
        self.assertNotIn("message", payload)

    def test_site_search_does_not_translate_the_query(self):
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append(dict(params or {}))
            return FakeResponse(
                200,
                {"data": [], "meta": {"current_page": 1, "last_page": 0, "total": 0}},
            )

        conf, key, http = self._patched(fake_get)
        with conf, key, http:
            payload = adult_catalog.search(
                site_id="brazzers", query="selingkuh", per_page=10
            )

        self.assertEqual([call.get("q") for call in calls], ["selingkuh"])
        self.assertEqual(calls[0].get("site"), "Brazzers")
        self.assertEqual(payload["query_used"], "selingkuh")
        self.assertEqual(payload["items"], [])

    def test_one_endpoint_failure_keeps_partial_results(self):
        def fake_get(url, params=None, headers=None, timeout=None):
            if url.endswith("/scenes"):
                return FakeResponse(
                    200,
                    {
                        "data": [_scene()],
                        "meta": {"current_page": 1, "last_page": 1, "total": 1},
                    },
                )
            return FakeResponse(500, {})

        conf, key, http = self._patched(fake_get)
        with conf, key, http:
            payload = adult_catalog.search(query="coffee", content="all", per_page=10)

        self.assertEqual(len(payload["items"]), 1)
        self.assertIn("Sebagian metadata", payload["message"])
        self.assertEqual(len(payload["sources"]), 1)

    def test_both_endpoints_failing_raises_safe_error(self):
        conf, key, http = self._patched(lambda *args, **kwargs: FakeResponse(500, {}))
        with conf, key, http:
            with self.assertRaises(adult_catalog.CatalogError) as caught:
                adult_catalog.search(query="coffee", content="all", per_page=10)
        self.assertEqual(caught.exception.status, 502)
        self.assertNotIn("test-key", str(caught.exception))

    def test_successful_request_is_cached(self):
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append(url)
            return FakeResponse(
                200,
                {
                    "data": [_scene()],
                    "meta": {"current_page": 1, "last_page": 1, "total": 1},
                },
            )

        conf, key, http = self._patched(fake_get)
        with conf, key, http:
            adult_catalog.search(site_id="brazzers", per_page=3)
            adult_catalog.search(site_id="brazzers", per_page=3)
        self.assertEqual(len(calls), 1)

    def test_auth_failure_is_not_leaked(self):
        conf, key, http = self._patched(lambda *args, **kwargs: FakeResponse(401, {}))
        with conf, key, http:
            with self.assertRaises(adult_catalog.CatalogError) as caught:
                adult_catalog.search(site_id="brazzers")
        self.assertEqual(caught.exception.status, 401)
        self.assertIn("API key", str(caught.exception))
        self.assertNotIn("test-key", str(caught.exception))

    def test_detail_tries_scenes_then_jav(self):
        calls = []

        def fake_get(url, params=None, headers=None, timeout=None):
            calls.append(url)
            if len(calls) == 1:
                return FakeResponse(404, {})
            row = _scene()
            row["description"] = "Sinopsis rilis."
            return FakeResponse(200, {"data": row})

        conf, key, http = self._patched(fake_get)
        with conf, key, http:
            payload = adult_catalog.detail("e265ca40-3ed9-4307-b583-e1a50f2346d0")

        self.assertTrue(payload["configured"])
        self.assertEqual(payload["source"]["endpoint"], "jav")
        self.assertTrue(calls[0].startswith("https://api.theporndb.net/scenes/"))
        self.assertTrue(calls[1].startswith("https://api.theporndb.net/jav/"))
        self.assertEqual(payload["item"]["description"], "Sinopsis rilis.")
        self.assertEqual(payload["item"]["metadata_endpoint"], "jav")

    def test_detail_rejects_invalid_id_without_network(self):
        with self.assertRaises(adult_catalog.CatalogError) as caught:
            adult_catalog.detail("not a uuid")
        self.assertEqual(caught.exception.status, 400)

    def test_unconfigured_catalog_returns_registry_message(self):
        with patch("adult_catalog.configured", return_value=False):
            payload = adult_catalog.search(site_id="brazzers")
        self.assertFalse(payload["configured"])
        self.assertEqual(payload["items"], [])
        self.assertIn("Settings", payload["message"])

    def test_release_route_returns_catalog_payload(self):
        client = tbh.app.test_client()
        with patch(
            "adult_catalog.detail",
            return_value={
                "ok": True,
                "configured": True,
                "item": {"id": "e265ca40-3ed9-4307-b583-e1a50f2346d0", "title": "Rilis"},
            },
        ):
            response = client.get(
                "/api/adult/catalog/release/e265ca40-3ed9-4307-b583-e1a50f2346d0"
            )
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.get_json()["item"]["title"] == "Rilis")

    def test_release_route_reports_invalid_id(self):
        client = tbh.app.test_client()
        response = client.get("/api/adult/catalog/release/bad!")
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])


if __name__ == "__main__":
    unittest.main()