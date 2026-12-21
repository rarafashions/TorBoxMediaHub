"""Fase 12.5 (D4b): one source table and one submit dispatcher.

The Library category, the 18+ gate, the import metadata, and the download
capabilities of a Discovery surface now live in ``discovery_sources``. The old
endpoints stay alive as shims; ``POST /api/download/submit`` is the shared
dispatcher new surfaces use.
"""

import unittest
from unittest.mock import patch

import app as tbh
import discovery_catalog as catalog
import discovery_sources as sources
import routes_adult
import routes_discovery
import webdl_service


class SourceTableTests(unittest.TestCase):
    def test_every_source_has_a_category_and_capabilities(self):
        for entry in sources.iter_sources():
            with self.subTest(source=entry["key"]):
                self.assertIn(entry["category"], sources.CATEGORIES)
                self.assertEqual(set(entry["capabilities"]), set(sources.CAPABILITY_KEYS))

    def test_aliases_resolve_to_the_canonical_addon(self):
        self.assertEqual(sources.category_for("main"), "english_adult")
        self.assertEqual(sources.category_for("extra"), "donghua")
        self.assertEqual(sources.category_for("onlyfans"), "english_adult")

    def test_unknown_source_has_no_category_and_no_gate(self):
        self.assertEqual(sources.category_for("tidak-ada", default="uncategorized"), "uncategorized")
        self.assertFalse(sources.gate_for("tidak-ada"))
        self.assertEqual(
            sources.capabilities_for_source("tidak-ada"),
            {"torbox": False, "webdl": False, "stream": False, "nzb": False, "local": False},
        )

    def test_gate_and_metadata(self):
        self.assertTrue(sources.gate_for("adult_feed"))
        self.assertFalse(sources.gate_for("mainstream"))
        self.assertEqual(sources.metadata_for("english_adult"), {"_roxxySource": "english_adult"})
        self.assertEqual(sources.metadata_for("mainstream"), {})

    def test_prepare_fills_only_what_is_missing(self):
        filled = sources.prepare({"source_key": "adult_feed", "title": "A"})
        self.assertEqual(filled["category"], "english_adult")
        kept = sources.prepare({"source_key": "adult_feed", "category": "jav"})
        self.assertEqual(kept["category"], "jav")
        roxxy = sources.prepare({"source_key": "jav", "metadata": {"name": "A"}})
        self.assertEqual(roxxy["metadata"], {"_roxxySource": "jav", "name": "A"})
        untouched = sources.prepare({"title": "A"})
        self.assertEqual(untouched, {"title": "A"})


class CapabilityTests(unittest.TestCase):
    def test_indo_site_never_offers_torbox(self):
        caps = sources.capabilities_for_item(
            {"source_kind": "indo_site", "page_url": "https://site/x", "webdl": "ok"}
        )
        self.assertEqual(
            caps, {"torbox": False, "webdl": False, "stream": True, "nzb": False, "local": True}
        )

    def test_source_table_can_only_take_a_channel_away(self):
        # A JAV row that publishes WebDL keeps it (table allows WebDL).
        self.assertTrue(
            sources.capabilities_for_item(
                {"source_kind": "jav", "page_url": "https://p/x", "webdl": "ok"}
            )["webdl"]
        )
        # A row with no page URL cannot stream or download locally.
        caps = sources.capabilities_for_item({"source_kind": "jav", "webdl": "ok"})
        self.assertFalse(caps["stream"])
        self.assertFalse(caps["local"])

    def test_catalog_uses_the_same_function(self):
        item = {"source_kind": "api", "webdl": "conditional", "page_url": "https://p/x"}
        self.assertEqual(catalog.capabilities_for(item), sources.capabilities_for_item(item))

    def test_adult_finder_allows_usenet_rows(self):
        # Adults Media Finder sends DrunkenSlug NZBs, so its usenet rows keep
        # the nzb capability instead of the table taking it away.
        caps = sources.capabilities_for_item(
            {"source_kind": "adult_finder", "kind": "usenet", "page_url": "https://p/x"}
        )
        self.assertTrue(caps["nzb"])
        torrent = sources.capabilities_for_item(
            {"source_kind": "adult_finder", "kind": "torrent", "page_url": "https://p/x"}
        )
        self.assertFalse(torrent["nzb"])


class DispatcherTests(unittest.TestCase):
    def setUp(self):
        self.client = tbh.app.test_client()

    def _post(self, body):
        return self.client.post("/api/download/submit", json=body)

    def test_route_is_registered(self):
        rules = {rule.rule: rule for rule in tbh.app.url_map.iter_rules()}
        self.assertIn("/api/download/submit", rules)
        self.assertIn("POST", rules["/api/download/submit"].methods)

    def test_invalid_body_is_rejected(self):
        response = self.client.post("/api/download/submit", data="not json", content_type="text/plain")
        self.assertEqual(response.status_code, 400)

    def test_unknown_kind_is_rejected(self):
        response = self._post({"kind": "teleport"})
        self.assertEqual(response.status_code, 400)
        self.assertFalse(response.get_json()["ok"])

    def test_torrent_and_usenet_go_to_the_torbox_core(self):
        with patch("routes_discovery._add_cached_payload", return_value=({"ok": True}, 200)) as core:
            self._post({"kind": "torrent", "title": "A", "magnet": "magnet:?xt=urn:btih:x"})
            self.assertEqual(core.call_args.args[0]["kind"], "torrent")
            self._post({"kind": "usenet", "title": "A", "nzb_url": "https://nzb/x"})
            self.assertEqual(core.call_args.args[0]["kind"], "usenet")

    def test_webdl_kinds_go_to_the_adult_core(self):
        with patch("routes_adult._adult_webdl_payload", return_value=({"ok": True}, 200)) as page, \
                patch("routes_adult._link_webdl_payload", return_value=({"ok": True}, 200)) as link:
            self._post({"kind": "webdl", "title": "A", "url": "https://p/x", "source_key": "adult_feed"})
            self.assertEqual(page.call_args.args[0]["category"], "english_adult")
            self._post({"kind": "webdl_link", "title": "A", "url": "https://indo/x", "source_key": "indo"})
            self.assertEqual(link.call_args.args[0]["category"], "indo")

    def test_hoster_and_local_go_to_their_cores(self):
        with patch("webdl_service._webdl_submit", return_value=({"ok": True}, 200)) as hoster:
            self._post({"kind": "webdl_hoster", "url": "https://h/x", "source_key": "adult_feed"})
            self.assertEqual(hoster.call_args.args[0]["source_key"], "adult_feed")
        with patch("roxxy_download_engine._local_start_payload", return_value=({"ok": True}, 200)) as local:
            self._post({"kind": "local", "stream": {"url": "https://m/x"}, "source_key": "indo"})
            self.assertEqual(local.call_args.args[0]["stream"]["url"], "https://m/x")

    def test_default_kind_follows_the_source_table(self):
        with patch("routes_adult._adult_webdl_payload", return_value=({"ok": True}, 200)) as page:
            response = self._post({"url": "https://p/x", "title": "A", "source_key": "adult_feed"})
            self.assertEqual(response.status_code, 200)
            self.assertTrue(page.called)
        with patch("routes_discovery._add_cached_payload", return_value=({"ok": True}, 200)) as torrent:
            self._post({"title": "A", "source_key": "mainstream"})
            self.assertTrue(torrent.called)


class ShimTests(unittest.TestCase):
    def test_add_cached_applies_the_source_table_before_the_ledger(self):
        captured = {}

        def fake_envelope(payload, **kwargs):
            captured.update(payload)
            return payload

        with patch("routes_discovery.attach_request_envelope", side_effect=fake_envelope), \
                patch("routes_discovery.db.get_settings", return_value={}):
            response = tbh.app.test_client().post(
                "/api/torbox/add-cached",
                json={"kind": "torrent", "title": "A", "magnet": "magnet:?xt=urn:btih:x", "source_key": "jav"},
            )
        # No TorBox key, so the request stops early — but only after the table
        # filled the category and the addon metadata.
        self.assertEqual(response.status_code, 400)
        self.assertEqual(captured["category"], "jav")
        self.assertEqual(captured["metadata"]["_roxxySource"], "jav")

    def test_adult_webdl_endpoint_still_exists(self):
        rules = {rule.rule for rule in tbh.app.url_map.iter_rules()}
        for path in ("/api/torbox/add-cached", "/api/adult/webdl", "/api/adult/link/webdl",
                     "/api/torbox/webdl/add", "/api/roxxy/local/start"):
            with self.subTest(path=path):
                self.assertIn(path, rules)


if __name__ == "__main__":
    unittest.main()
