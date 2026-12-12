"""Static contract checks for the "WAS IN LIBRARY" badge.

The badge must appear on every live v6 surface: Discovery/Home cards
(``static/ui/gui-v6.js`` + ``static/ui/core/discovery-index.js``) and the Roxxy
detail/catalog views (``static/ui/views/roxxy-entry.js``). The retired v2 shell
and the standalone legacy templates are gone. These checks only assert wiring;
server behaviour lives in ``tests/test_media_tombstones.py``.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI_DIR = ROOT / "static" / "ui"
CORE = UI_DIR / "core"
VIEWS = UI_DIR / "views"


def read_live_ui_js():
    """Controller plus the shared discovery helpers that render the badge."""
    return "\n".join(
        (
            (UI_DIR / "gui-v6.js").read_text(encoding="utf-8"),
            (CORE / "discovery-index.js").read_text(encoding="utf-8"),
        )
    )


class WasInLibraryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = read_live_ui_js()
        cls.css = (UI_DIR / "gui-v6.css").read_text(encoding="utf-8")
        cls.roxxy = (VIEWS / "roxxy-entry.js").read_text(encoding="utf-8")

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

    def test_roxxy_surfaces_show_the_removed_state(self):
        for marker in (
            "was_in_library",
            "was_library_match",
            "WAS IN LIBRARY",
            "pernah ada di Library, sudah dihapus",
        ):
            with self.subTest(marker=marker):
                self.assertIn(marker, self.roxxy)


if __name__ == "__main__":
    unittest.main()