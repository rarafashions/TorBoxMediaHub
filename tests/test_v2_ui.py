"""Static contract checks for the v2 Discovery view and curation tools.

The v2 UI ships without a build step, so these tests guard the wiring between
``static/ui/home.js``, ``templates/home_v2.html`` and the existing REST surface.
They only assert presence and endpoint reuse: behaviour is covered by the
browser checks and by the API tests for each endpoint.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "templates" / "home_v2.html"
UI_DIR = ROOT / "static" / "ui"
SCRIPT = UI_DIR / "home.js"
STYLES = UI_DIR / "app.css"


def read_ui_js():
    """Gabungkan entry + semua modul UI (kecuali gui-v6) untuk cek kontrak statis."""
    parts = [SCRIPT.read_text(encoding="utf-8")]
    for path in sorted(UI_DIR.rglob("*.js")):
        if path == SCRIPT or path.name == "gui-v6.js":
            continue
        parts.append(path.read_text(encoding="utf-8"))
    return "\n".join(parts)


class V2DiscoveryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = TEMPLATE.read_text(encoding="utf-8")
        cls.js = read_ui_js()
        cls.css = STYLES.read_text(encoding="utf-8")

    def test_entry_loads_as_native_module_and_imports_resolve(self):
        import re

        self.assertIn('type="module"', self.html)
        self.assertIn("ui/home.js", self.html)
        for path in sorted(UI_DIR.rglob("*.js")):
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r'from\s+"(\.\/[^"]+)"', text):
                target = (path.parent / match.group(1)).resolve()
                with self.subTest(module=path.name, imported=match.group(1)):
                    self.assertTrue(target.exists(), f"{path} -> {match.group(1)}")

    def test_discovery_view_is_registered_in_navigation_and_router(self):
        for marker in (
            'data-view="discover"',
            "discover: renderDiscover",
            'discover: "Discovery"',
            "function renderDiscover(",
            "function ensureDiscoveryView(",
            "state.view === \"discover\"",
        ):
            with self.subTest(marker=marker):
                haystack = self.html if 'data-view="discover"' in marker else self.js
                self.assertIn(marker, haystack)

    def test_mainstream_discovery_reuses_feed_and_import_endpoints(self):
        for marker in (
            "/api/discover?",
            "/api/discover/search-cache",
            "/api/torbox/add-cached",
            'general_movie',
            'tv_show',
            'donghua',
            "Auto-import ke Library berjalan",
            "delete_remote_on_replace: true",
            "TMDb API Key",
            "Buka Pengaturan",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.js)

    def test_adult_tab_keeps_gate_and_uses_the_adult_surface(self):
        for marker in (
            "tbh_adult_v2_gate",
            "adultGateApproved",
            "approveAdultGate",
            "/api/adult/providers",
            "/api/adult/feed",
            "/api/adult/search",
            "/api/adult/detail",
            "/api/adult/streams",
            "/api/adult/webdl",
            "/api/roxxy/analyze",
            "/api/roxxy/local/start",
            "analysis.nzb_url",
            "Sumber unduhan",
            '_roxxySource: "english_adult"',
            "100 GB per tautan",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.js)

    def test_detail_sheet_offers_manual_curation_actions(self):
        for marker in (
            "Edit metadata",
            "Klasifikasi",
            "Hapus fisik",
            "/manual",
            "/classification/preview",
            "/classification/apply",
            "/poster/manual",
            "/poster/automatic",
            "/delete-physical",
            "Tindakan ini tidak bisa dibatalkan",
            "delete_local: true",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.js)

    def test_discovery_styles_exist_and_stay_scoped(self):
        for marker in (
            ".discover-tabs",
            ".discover-tab.is-active",
            ".discover-toolbar",
            ".chips--inline",
            ".discover-status",
            ".disc-detail__head",
            ".disc-video-card .card__frame",
            ".disc-stream",
            ".disc-stream__actions",
            ".curate-grid",
            ".detail__extra--curation",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.css)

    def test_discovery_cards_mark_items_already_in_library(self):
        for marker in (
            "discoverLibraryMatch",
            "discoveryLibraryIndex",
            "normalizeMatchText",
            "libraryBadgeNode",
            "IN LIBRARY",
            'category: "english_adult"',
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.js)
        for marker in (".card__lib-badge", ".tag--lib"):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.css)

    def test_library_scope_quality_and_item_actions(self):
        for marker in (
            'scope: "all"',
            'quality: "all"',
            "scopeCounts",
            "Belum di playlist",
            "Sudah di playlist",
            "Semua kualitas",
            "qualityBucket",
            "qualityLabel",
            "/api/subtitle-quality/audit",
            "Audit subtitle",
            "remote-m3u",
            "M3U LAN",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.js)
        for marker in (".chips--scope", ".detail__audit", ".detail__audit-line"):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.css)

    def test_secondary_and_tertiary_text_stay_readable_on_dark_surface(self):
        import re

        tokens = (ROOT / "static" / "ui" / "tokens.css").read_text(encoding="utf-8")

        def hex_value(name):
            match = re.search(rf"{re.escape(name)}:\s*(#[0-9a-fA-F]{{6}})", tokens)
            self.assertIsNotNone(match, name)
            return match.group(1)

        def luminance(value):
            channels = [int(value[i : i + 2], 16) / 255 for i in (1, 3, 5)]
            linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
            return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]

        background = luminance(hex_value("--surface-0"))
        for name in ("--text-2", "--text-3"):
            with self.subTest(token=name):
                ratio = (luminance(hex_value(name)) + 0.05) / (background + 0.05)
                self.assertGreaterEqual(ratio, 4.5, f"{name} contrast {ratio:.2f}:1")


if __name__ == "__main__":
    unittest.main()