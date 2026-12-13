"""Static contract checks for the "WAS IN LIBRARY" badge.

The badge belongs on discovery candidates, including the Home Top 10 discovery
rail and native v6 Roxxy/Finder surfaces. It must not be added to Katalog or
Your Videos, because those views already contain Library rows. These checks
only assert wiring; server behaviour lives in ``tests/test_media_tombstones.py``.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "static" / "ui"
CORE = UI_DIR / "core"
VIEWS = UI_DIR / "views"


def read_live_ui_js():
    """Controller plus the shared status/discovery modules that render the badge."""
    return "\n".join(
        (
            (UI_DIR / "gui-v6.js").read_text(encoding="utf-8"),
            (CORE / "discovery-index.js").read_text(encoding="utf-8"),
            (CORE / "status.js").read_text(encoding="utf-8"),
        )
    )


class WasInLibraryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read_live_ui_js()
        cls.css = (UI_DIR / "gui-v6.css").read_text(encoding="utf-8")
        # The native v6 Roxxy detail view is rendered inline in the controller;
        # the standalone compatibility module was removed in Fase 9 Slice F.
        cls.roxxy = (UI_DIR / "gui-v6.js").read_text(encoding="utf-8")

    def test_v6_shell_reads_marks_from_bootstrap(self):
        for marker in (
            "marks: []",
            "state.marks = Array.isArray(data.marks) ? data.marks : []",
            "discoveryTombstoneIndex",
            "discoverTombstoneMatch",
            "discoveryBadgeNode",
            "wasLibraryBadgeNode",
            "WAS IN LIBRARY",
            "Pernah ada di Library",
            "Unduh lagi untuk memasukkannya kembali.",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.js)

    def test_was_badge_styles_exist(self):
        self.assertIn(".v6-badge--was", self.css)

    def test_tombstone_match_is_strict_and_live_wins_globally(self):
        # A short removed title must not mark a still-present title as "WAS"
        # through substring containment, and a live row in any category must
        # beat the tombstone. Both matchers (controller + shared module) share
        # the rule so Home, Discover, and Trakt agree.
        self.assertIn("discoverGlobalLibraryMatch", self.js)
        self.assertIn("if (!allowContainment) return { count: 0 };", self.js)
        self.assertIn("{ allowContainment: false }", self.js)

    def test_trakt_uses_the_controller_status_matcher(self):
        # trakt-entry used the shared core matcher, whose `core/state.js` is not
        # populated by the v6 controller, so every Trakt card said NOT IN
        # LIBRARY. The controller now supplies its own status node.
        trakt = (ROOT / "static" / "ui" / "views" / "trakt-entry.js").read_text(encoding="utf-8")
        controller = (ROOT / "static" / "ui" / "gui-v6.js").read_text(encoding="utf-8")
        self.assertIn("ctx.discoveryStatusNode", trakt)
        self.assertIn("discoveryStatusNode,", controller)
        self.assertIn("function discoveryStatusNode(item, opts) {", controller)

    def test_roxxy_surfaces_show_the_removed_state(self):
        for marker in (
            "was_in_library",
            "was_library_match",
            "WAS IN LIBRARY",
            "pernah ada di Library",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.roxxy)


if __name__ == "__main__":
    unittest.main()
