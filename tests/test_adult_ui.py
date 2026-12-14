"""Static checks for the adult discovery surface in GUI v6.

The legacy ``templates/index.html`` adult tab was removed in Fase 9; GUI v6
(``static/ui/gui-v6.js``) is the only adult surface now. These checks guard
its REST wiring: every endpoint it calls must be the dedicated
``/api/adult/*`` surface, the local engines reuse the Roxxy pipeline, and
mainstream Discovery stays unpolluted. The v6 card/modal structure itself is
covered by ``tests/test_gui_v6_contract.py``.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JS = ROOT / "static" / "ui" / "gui-v6.js"
DOWNLOAD_JS = ROOT / "static" / "ui" / "core" / "discovery" / "download.js"


class AdultDiscoveryUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = JS.read_text(encoding="utf-8")
        cls.download_js = DOWNLOAD_JS.read_text(encoding="utf-8")

    def test_adult_views_call_only_the_adult_surface(self):
        surface = self.js + "\n" + self.download_js
        for endpoint in (
            "/api/adult/providers",
            "/api/adult/feed",
            "/api/adult/search",
            "/api/adult/link",
            "/api/adult/detail",
            "/api/adult/streams",
            "/api/adult/download-status",
            "/api/adult/local-status",
        ):
            with self.subTest(endpoint=endpoint):
                self.assertIn(endpoint, surface)

    def test_local_engines_reuse_the_roxxy_pipeline(self):
        # Fase 13 E3: submissions go through the dispatcher, so the client names
        # `kind` instead of the old `/api/roxxy/local/start` route (kept as a
        # server shim). The local engine itself is still the Roxxy pipeline.
        self.assertIn("/api/roxxy/analyze", self.js)
        self.assertIn('downloadRequest("local"', self.js)
        self.assertIn('kind: "local"', self.download_js)
        self.assertIn('_roxxySource: "english_adult"', self.js)

    def test_mainstream_discovery_route_is_unchanged(self):
        self.assertIn("/api/discover?", self.js)
        self.assertNotIn("category=english_adult", self.js)


if __name__ == "__main__":
    unittest.main()