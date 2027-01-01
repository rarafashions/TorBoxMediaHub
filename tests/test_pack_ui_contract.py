"""Static contract for the Intelligence pack-review UI and lock override."""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PackReviewUiContractTests(unittest.TestCase):
    def setUp(self):
        self.settings = (ROOT / "static" / "ui" / "views" / "settings-entry.js").read_text(encoding="utf-8")
        self.intelligence = (ROOT / "static" / "ui" / "views" / "intelligence-entry.js").read_text(encoding="utf-8")
        self.series = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")

    def test_pack_panel_is_removed_from_settings_maintenance(self):
        self.assertNotIn("packPanel(ctx)", self.settings)
        self.assertNotIn("Series packs (site rip)", self.settings)
        self.assertNotIn('api("/api/packs/update"', self.settings)

    def test_intelligence_pack_review_shows_lock_state_and_override(self):
        self.assertIn("function packReviewPanel(ctx)", self.intelligence)
        self.assertIn('api("/api/packs/update"', self.intelligence)
        self.assertIn('api("/api/packs/reset"', self.intelligence)
        self.assertIn("packReviewPanel(ctx)", self.intelligence)
        self.assertIn('panel("Series packs"', self.intelligence)
        self.assertIn("classification_locked_files", self.intelligence)
        self.assertIn("manual_title_files", self.intelligence)
        self.assertIn("Override lock", self.intelligence)
        self.assertIn("force: Boolean(override.checked)", self.intelligence)
        self.assertIn("pack_key: pack.pack_key", self.intelligence)

    def test_series_manage_pack_editor_has_the_same_lock_override_contract(self):
        self.assertIn("classification_locked_files", self.series)
        self.assertIn("manual_title_files", self.series)
        self.assertIn("Override lock", self.series)
        self.assertIn("force: Boolean(overrideLockInput.checked)", self.series)
        self.assertIn("pack_key: pack.pack_key", self.series)


if __name__ == "__main__":
    unittest.main()
