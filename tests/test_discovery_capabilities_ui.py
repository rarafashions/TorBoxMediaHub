"""Fase 13 E1: the client reads `item.capabilities` instead of provider strings.

The suite has no browser harness, so the JS side is checked at its contract
points: the shared helper exists, it prefers the server object, and the four
card/detail surfaces call it instead of comparing `webdl` themselves. The rows
that helper has to judge are real server rows, so they are built through
`discovery_catalog.normalize_item`.
"""

import re
import unittest
from pathlib import Path

import discovery_catalog
import discovery_sources

UI = Path(__file__).resolve().parent.parent / "static" / "ui"
CONTRACT = UI / "core" / "media-contract.js"
APP = UI / "gui-v6.js"

SENDABLE_WEBDL = {"ok", "conditional"}


def legacy_capabilities(row):
    """Mirror of `legacyCapabilities()` in media-contract.js.

    Only used to document the expected answers for rows that come from an
    endpoint without `capabilities`; the JS body itself is asserted below.
    """
    kind = str(row.get("source_kind") or "").strip().lower()
    page_url = str(row.get("page_url") or row.get("url") or "").strip()
    webdl = str(row.get("webdl") or ("ok" if row.get("webdl_supported") else "")).strip().lower()
    row_kind = str(row.get("kind") or "").strip().lower()
    sendable = kind != "indo_site" and page_url != "" and webdl in SENDABLE_WEBDL
    return {
        "torbox": sendable or row_kind in {"torrent", "usenet"},
        "webdl": sendable,
        "stream": page_url != "",
        "nzb": row_kind == "usenet",
        "local": page_url != "",
    }


def block(text, name, end="\n  function "):
    return text.split(name, 1)[1].split(end, 1)[0]


class CapabilityHelperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.contract = CONTRACT.read_text(encoding="utf-8")
        cls.app = APP.read_text(encoding="utf-8")

    def test_helper_exports_one_entry_point(self):
        for needle in (
            "export const CAPABILITY_CHANNELS",
            "export const WEBDL_SENDABLE",
            "export function legacyCapabilities(",
            "export function capabilitiesOf(",
            "export function canSendTorbox(",
            "export function canSendWebdl(",
            "export function canStream(",
            "export function canDownloadLocal(",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.contract)

    def test_client_and_server_share_the_capability_vocabulary(self):
        tail = self.contract.split("CAPABILITY_CHANNELS = Object.freeze([", 1)[1].split("]", 1)[0]
        channels = tuple(re.findall(r'"([a-z]+)"', tail))
        self.assertEqual(channels, tuple(discovery_sources.CAPABILITY_KEYS))

    def test_client_and_server_share_the_sendable_webdl_states(self):
        tail = self.contract.split("WEBDL_SENDABLE = Object.freeze([", 1)[1].split("]", 1)[0]
        states = set(re.findall(r'"([a-z]+)"', tail))
        self.assertEqual(states, set(discovery_sources._WEBDL_SENDABLE))

    def test_capabilities_prefer_the_server_object(self):
        body = self.contract.split("export function capabilitiesOf(", 1)[1].split(
            "export function canSendTorbox(", 1
        )[0]
        self.assertIn("row.capabilities", body)
        self.assertIn("CAPABILITY_CHANNELS.some(", body)
        self.assertIn("legacyCapabilities(row)", body)

    def test_fallback_keeps_the_legacy_permission(self):
        body = self.contract.split("export function legacyCapabilities(", 1)[1].split(
            "export function capabilitiesOf(", 1
        )[0]
        for needle in (
            'kind !== "indo_site"',
            'pageUrl !== ""',
            "WEBDL_SENDABLE.includes(webdl)",
            'rowKind === "torrent"',
            'rowKind === "usenet"',
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, body)


class LegacyFallbackRowTests(unittest.TestCase):
    """The three rows the plan names, answered by the fallback rule."""

    def test_indo_site_row_never_sends_webdl(self):
        caps = legacy_capabilities({
            "source_kind": "indo_site",
            "page_url": "https://situs.example/x",
            "webdl": "ok",
        })
        self.assertFalse(caps["webdl"])
        self.assertFalse(caps["torbox"])

    def test_feed_row_with_webdl_ok_is_sendable(self):
        caps = legacy_capabilities({
            "source_kind": "api",
            "page_url": "https://provider.example/x",
            "webdl": "ok",
        })
        self.assertTrue(caps["webdl"])
        self.assertTrue(caps["torbox"])
        self.assertTrue(caps["stream"])

    def test_row_without_webdl_or_capabilities_offers_nothing(self):
        caps = legacy_capabilities({"page_url": "https://provider.example/x"})
        self.assertFalse(caps["webdl"])
        self.assertFalse(caps["torbox"])
        self.assertTrue(caps["stream"])
        self.assertFalse(caps["nzb"])


class ServerCapabilityRowsTests(unittest.TestCase):
    """Rows the client now trusts carry the same booleans."""

    def test_indo_site_row_sends_webdl_false(self):
        row = discovery_catalog.normalize_item(
            {"id": "situs:1", "source_kind": "indo_site", "page_url": "https://situs.example/x", "webdl": "ok"},
            source_key="indo",
        )
        self.assertFalse(row["capabilities"]["webdl"])
        self.assertFalse(row["capabilities"]["torbox"])

    def test_adult_feed_row_with_webdl_ok_sends_true(self):
        row = discovery_catalog.normalize_item(
            {
                "id": "eporner:1",
                "provider": "eporner",
                "source_kind": "api",
                "page_url": "https://www.eporner.com/video-abc123/",
                "webdl": "ok",
            },
            source_key="eporner",
        )
        self.assertTrue(row["capabilities"]["webdl"])
        self.assertTrue(row["capabilities"]["torbox"])


class ClientPermissionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = APP.read_text(encoding="utf-8")

    def test_app_imports_the_shared_helper(self):
        self.assertIn('from "./core/media-contract.js"', self.app)
        self.assertIn("canSendWebdl", self.app.split('from "./core/media-contract.js"', 1)[0].rsplit("import", 1)[1])

    def test_cards_leave_webdl_permission_to_the_detail_sheet(self):
        """D-21: a card carries no send action, so it must not read webdl at all.

        Capability is decided in the detail sheet through `canSendWebdl` (see
        below); a card that reintroduced a WebDL pill or a send button would
        break the two-badge standard and the one-line fact budget.
        """
        for name in ("function adultCard(", "function finderCard(", "function indoCard(", "function feedCard("):
            body = block(self.app, name)
            with self.subTest(card=name):
                self.assertNotIn("canSendWebdl(", body)
                self.assertNotIn("webdl ===", body)
                self.assertNotIn("Send to TorBox", body)

    def test_adult_detail_and_feed_sheet_ask_the_helper(self):
        adult = block(self.app, "function paintAdultDetail(")
        self.assertIn("canSendWebdl(merged)", adult)
        # The tag text may still read `webdl`; only the permission moved.
        self.assertIn('const webdlState = String(merged.webdl || "").toLowerCase();', adult)

        feed = block(self.app, "function paintFeedItem(")
        self.assertIn("canSendWebdl(data)", feed)

    def test_no_surface_keeps_the_old_sendable_comparison(self):
        self.assertNotIn('(webdl === "ok" || webdl === "conditional")', self.app)
        self.assertNotIn('(webdlState === "ok" || webdlState === "conditional")', self.app)

    def test_adult_detail_reads_the_provider_webdl_state(self):
        # The card no longer advertises WebDL; the detail sheet names the
        # provider state and picks its action from the shared helper.
        detail = block(self.app, "function paintAdultDetail(")
        self.assertIn('const webdlState = String(merged.webdl || "").toLowerCase();', detail)
        self.assertIn('text: "WebDL supported"', detail)
        self.assertIn('text: "WebDL uncertain"', detail)


class WebdlMessagePlacementTests(unittest.TestCase):
    """Positive WebDL labels on cards; the "not supported" fact on source cards."""

    @classmethod
    def setUpClass(cls):
        cls.app = APP.read_text(encoding="utf-8")
        cls.source_display = (UI / "components" / "source-display.js").read_text(encoding="utf-8")

    def test_catalogue_cards_never_mention_webdl(self):
        """D-21: only the detail sheet names WebDL, and never negatively."""
        self.assertNotIn("Tanpa WebDL", self.app)
        self.assertNotIn("adultWebdlBadge", self.app)
        for name in ("function adultCard(", "function finderCard(", "function indoCard(", "function feedCard("):
            with self.subTest(card=name):
                self.assertNotIn("WebDL", block(self.app, name))

    def test_adult_detail_hides_the_button_for_an_unsupported_host(self):
        detail = block(self.app, "function paintAdultDetail(")
        self.assertIn("const webdlButton = canWebdl ? el(", detail)
        self.assertNotIn("WebDL tidak tersedia", detail)
        self.assertNotIn("belum terdaftar sebagai hoster", detail)

    def test_source_card_owns_the_unsupported_message(self):
        note = self.source_display.split("export function capabilityNote(", 1)[1].split(
            "\nfunction groupKey(", 1
        )[0]
        self.assertIn("This website is not supported by TorBox WebDL.", note)
        self.assertIn("This website is supported by TorBox WebDL.", note)
        self.assertNotIn("Website ini", note)
        self.assertNotIn("Dukungan TorBox WebDL belum diverifikasi", note)
        # The one message is reachable from the download surfaces.
        for needle in ("capabilityNote(analysis.source_card || analysis)", "capabilityNote(stream)"):
            with self.subTest(surface=needle):
                self.assertIn(needle, self.app)


if __name__ == "__main__":
    unittest.main()
