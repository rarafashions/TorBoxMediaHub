"""GUI v6 is default; retired preview routes redirect to it."""

import unittest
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

    def test_default_v6_links_to_compatibility_surfaces(self):
        body = self.client.get("/").get_data(as_text=True)
        self.assertIn('href="/legacy"', body)

    def test_retired_ui_routes_redirect_to_v6(self):
        for path in ("/v2", "/gui-preview", "/gui-preview-2", "/gui-v5"):
            with self.subTest(path=path):
                response = self.client.get(path)
                self.assertEqual(response.status_code, 301)
                self.assertEqual(urlparse(response.headers["Location"]).path, "/")

    def test_legacy_route_serves_old_ui(self):
        response = self.client.get("/legacy")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn('id="view-library"', body)
        self.assertIn('id="tab-discover"', body)
        self.assertNotIn('data-view="discover"', body)

    def test_legacy_ui_links_back_to_v6(self):
        body = self.client.get("/legacy").get_data(as_text=True)
        self.assertIn('href="/" class="px-3 py-1.5 rounded-md text-xs font-semibold bg-emerald-700/90', body)
        self.assertIn("GUI v6", body)

    def test_discovery_deeplink_stays_on_v6(self):
        response = self.client.get("/?discover=1")
        self.assertEqual(response.status_code, 200)
        self.assertIn('class="v6-body"', response.get_data(as_text=True))

    def test_legacy_discovery_route_remains_available(self):
        response = self.client.get("/legacy?discover=1")
        self.assertEqual(response.status_code, 200)
        self.assertIn('id="view-library"', response.get_data(as_text=True))

    def test_gui_v6_route_serves_v6_shell(self):
        response = self.client.get("/gui-v6")
        self.assertEqual(response.status_code, 200)
        body = response.get_data(as_text=True)
        self.assertIn('class="v6-body"', body)
        self.assertIn('id="v6-main"', body)
        self.assertIn("gui-v6.css", body)
        self.assertIn("gui-v6-entry.js", body)


if __name__ == "__main__":
    unittest.main()
