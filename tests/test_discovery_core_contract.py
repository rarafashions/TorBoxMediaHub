"""Fase 12.2 contract: one cover resolver and one video card builder.

Static checks (the suite has no browser harness) that every video card surface
renders through `core/video-card.js`, that no surface re-implements the media
markup, and that `core/cover.js` owns the proxy/fallback policy.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "static" / "ui"

CARD_SURFACES = (
    UI / "gui-v6.js",
    UI / "views" / "library-grid.js",
    UI / "views" / "home-rails.js",
    UI / "views" / "trakt-entry.js",
    UI / "views" / "series-entry.js",
)


class VideoCardContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.card = (UI / "core" / "video-card.js").read_text(encoding="utf-8")
        cls.cover = (UI / "core" / "cover.js").read_text(encoding="utf-8")
        cls.app = (UI / "gui-v6.js").read_text(encoding="utf-8")

    def test_builder_exports_one_entry_point(self):
        for needle in (
            "export function videoCard(",
            "export function fallbackNode(",
            "export function badgeRow(",
            "export function coverImage(",
            "export function subLine(",
            "export function subRow(",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.card)

    def test_builder_owns_slot_order_and_accessibility(self):
        # media (fallback -> cover -> badges -> extras) then title then body.
        order = [
            "media.append(fallbackNode(",
            "const img = coverImage(",
            "for (const node of s.mediaPre || []) {",
            "if (badges) media.append(badges);",
            "s.titleNode || el(\"h3\"",
        ]
        positions = [self.card.index(needle) for needle in order]
        self.assertEqual(positions, sorted(positions), "card slot order must stay fixed")
        for needle in (
            'role: s.role === undefined ? "button" : s.role',
            "if (s.guardTarget && event.target !== event.currentTarget) return;",
            'event.key !== "Enter" && event.key !== " "',
            "img.remove();",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.card)

    def test_every_video_surface_uses_the_builder(self):
        for path in CARD_SURFACES:
            text = path.read_text(encoding="utf-8")
            with self.subTest(surface=path.name):
                self.assertIn("videoCard(", text)
                self.assertNotIn('class: "v6-card__media"', text)

    def test_discovery_cards_carry_the_library_badge(self):
        for name in ("function adultCard(", "function feedCard(", "function finderCard(", "function indoCard("):
            block = self.app.split(name, 1)[1].split("\n  function ", 1)[0]
            with self.subTest(card=name):
                self.assertTrue(
                    "libraryStatusNode(" in block or "finderLibraryBadge(" in block,
                    f"{name} must render a library-state badge",
                )

    def test_library_card_keeps_selection_and_poster_report(self):
        library = (UI / "views" / "library-grid.js").read_text(encoding="utf-8")
        block = library.split("export function renderLibraryCard(", 1)[1]
        for needle in (
            'mediaClass: "v6-card__media" + (selectable ? " is-selectable" : "")',
            "poster/load-error",
            "toggleSelection()",
            "role: selectable ? null : \"button\"",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, block)


class CoverResolverContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cover = (UI / "core" / "cover.js").read_text(encoding="utf-8")
        cls.posters = (UI / "core" / "posters.js").read_text(encoding="utf-8")

    def test_cover_module_owns_proxy_and_variants(self):
        for needle in (
            'import { posterAttributes, CARD_SIZES } from "./posters.js";',
            "export function coverUrlFrom(",
            "export function coverAttrs(",
            "export function coverSrc(",
            "export function resolveCover(",
            'return `${PROXY_PATH}?url=${encodeURIComponent(raw)}`;',
            "if (attrs.srcset) return attrs;",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.cover)

    def test_documented_fallback_order(self):
        for needle in (
            '"poster.url"',
            '"poster_source"',
            '"thumb"',
            '"poster_url"',
            '"background_url"',
            '"page_meta.poster"',
            '"tpdb.poster_url"',
        ):
            with self.subTest(key=needle):
                self.assertIn(needle, self.cover)
        order = [
            self.cover.index('"poster.url"'),
            self.cover.index('"poster_source"'),
            self.cover.index('"thumb"'),
            self.cover.index('"background_url"'),
            self.cover.index('"page_meta.poster"'),
            self.cover.index('"tpdb.poster_url"'),
        ]
        self.assertEqual(order, sorted(order))

    def test_status_three_states(self):
        self.assertIn('return { url: value, source: ctx.source || sourceLabel(key), status: "found" };', self.cover)
        self.assertIn('return { url: "", source: "none", status: "pending" };', self.cover)
        self.assertIn('return { url: "", source: "none", status: "missing" };', self.cover)


if __name__ == "__main__":
    unittest.main()
