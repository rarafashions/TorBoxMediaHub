"""Adults Media Finder and English Adult filter layout regressions.

Three defects are pinned here:

* the site picker passed its option nodes as a single array child, so the
  dropdown listed ``[object HTMLLabelElement]`` instead of website names;
* filtering by one site required a keyword even though the server can browse
  a site's public page without one;
* ``.v6-inline .v6-input`` applied a flex-basis to a select inside a column
  filter (240px tall), the search row had no width cap, and ten provider
  warnings rendered as a vertical wall above the grid.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
UI = ROOT / "static" / "ui"


class FinderPickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (UI / "gui-v6.js").read_text(encoding="utf-8")

    def test_picker_body_spreads_option_nodes(self):
        self.assertIn("v6-finder-site-picker__body", self.js)
        self.assertIn("...visibleSites.map((site) => {", self.js)
        # The picker is a `<details>`, so it must not sit inside a `<label>`.
        self.assertNotIn("filterField(`Situs", self.js)

    def test_one_site_browses_without_a_keyword(self):
        self.assertIn("if (f.q.trim() || f.siteIds.length === 1) loadFinderSearch(true);", self.js)
        self.assertIn("if (!f.q.trim() && (f.siteIds || []).length !== 1) {", self.js)
        self.assertIn("Pilih satu situs untuk melihat daftar videonya", self.js)
        self.assertIn("Pilih satu situs atau masukkan kata kunci untuk beberapa situs.", self.js)


class AdultFilterLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = (UI / "gui-v6.js").read_text(encoding="utf-8")
        cls.css = (UI / "gui-v6.css").read_text(encoding="utf-8")

    def test_flex_basis_only_targets_direct_children(self):
        self.assertIn(".v6-inline > .v6-input { flex: 1 1 240px; }", self.css)
        self.assertNotIn(".v6-inline .v6-input { flex: 1 1 240px; }", self.css)

    def test_search_row_is_bounded(self):
        # The adult search row now uses the shared compact capsule, which is
        # width-capped by CSS instead of a 560px inline flex-basis.
        self.assertIn("discoverySearchCapsule({", self.js)
        self.assertIn(".v6-discover-search {", self.css)
        self.assertNotIn('style: "flex:1 1 320px;max-width:560px;min-width:0"', self.js)

    def test_provider_warnings_collapse(self):
        self.assertIn('el("details", { class: "v6-warning-fold" }', self.js)
        self.assertIn(".v6-warning-fold > summary", self.css)
        self.assertNotIn('style: "display:grid;gap:6px;margin-bottom:14px"', self.js)


if __name__ == "__main__":
    unittest.main()
