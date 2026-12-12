"""GUI v6 is default; retired preview routes redirect to it."""

import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import app as tbh


class UiRouteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = tbh.app.test_client()

    def test_root_serves_v6(self):
        response = self.client.get("/")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn('class="v6-body"', body)
        self.assertIn('id="v6-main"', body)
        self.assertIn("gui-v6.css", body)
        self.assertIn("gui-v6-entry.js", body)
        self.assertNotIn('id="v2-main"', body)

    def test_default_v6_has_no_legacy_navigation(self):
        body = self.client.get("/").get_data(as_text=True)
        for href in ('href="/v2"', 'href="/gui-preview"', 'href="/gui-preview-2"',
                     'href="/gui-v5"', 'href="/legacy"'):
            self.assertNotIn(href, body)

    def test_retired_ui_routes_redirect_to_v6(self):
        for path in ("/v2", "/gui-preview", "/gui-preview-2", "/gui-v5"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(urlparse(response.headers["Location"]).path, "/")

    def test_legacy_route_redirects_to_v6(self):
        response = self.client.get("/legacy")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(urlparse(response.headers["Location"]).path, "/")

    def test_discovery_deeplink_stays_on_v6(self):
        response = self.client.get("/?discover=1")
        self.assertEqual(response.status_code, 200)
        self.assertIn('class="v6-body"', response.get_data(as_text=True))

    def test_legacy_discovery_route_redirects_to_v6(self):
        response = self.client.get("/legacy?discover=1")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(urlparse(response.headers["Location"]).path, "/")

    def test_gui_v6_route_serves_v6_shell(self):
        response = self.client.get("/gui-v6")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn('class="v6-body"', body)
        self.assertIn('id="v6-main"', body)
        self.assertIn("gui-v6.css", body)
        self.assertIn("gui-v6-entry.js", body)

    def test_standalone_roxxy_route_redirects_to_v6(self):
        response = self.client.get("/roxxy?embed=1")
        self.assertEqual(response.status_code, 301)
        self.assertEqual(urlparse(response.headers["Location"]).path, "/")

    def test_retired_intermediate_templates_are_gone(self):
        # Fase 9: home_v2/v3/v4/v5 and the legacy index.html shell were
        # removed after their test coverage was migrated to v6. Prove the
        # files no longer exist so a stray reference fails.
        templates = Path(__file__).resolve().parent.parent / "templates"
        for name in ("home_v2.html", "home_v3.html", "home_v4.html", "home_v5.html", "index.html"):
            with self.subTest(name=name):
                self.assertFalse((templates / name).exists())

    def test_retired_v2_shell_assets_are_gone(self):
        # Fase 9: the v2 shell entry, its selection layer, the dead core/views
        # modules, and the v2 stylesheets were removed together with
        # templates/home_v2.html.
        ui = Path(__file__).resolve().parent.parent / "static" / "ui"
        for rel in (
            "home.js", "selection.js", "app.css", "components.css", "tokens.css",
            "components/card.js", "components/controls.js",
            "core/api.js", "core/catalog.js", "core/modal.js", "core/playback.js",
            "core/registry.js", "core/router.js", "core/store.js", "core/tasks.js",
            "views/detail.js", "views/discover.js", "views/downloads.js",
            "views/home.js", "views/intelligence.js", "views/library.js",
            "views/playlists.js", "views/series.js", "views/settings.js",
            "views/stats.js",
        ):
            with self.subTest(asset=rel):
                self.assertFalse((ui / rel).exists(), f"retired v2 asset still present: {rel}")


if __name__ == "__main__":
    unittest.main()
