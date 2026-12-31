import os
import tempfile
import unittest
from unittest.mock import patch

import database_manager as db
import javword_catalog_service as jw_cat
import metadata_engine as meta_eng


class JavWordCatalogTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_db_path = db.DB_PATH
        db.DB_PATH = os.path.join(self._tmp.name, "test_jav_cat.db")
        db.init_db()
        jw_cat.ensure_jav_catalog_schema()

    def tearDown(self):
        db.DB_PATH = self._old_db_path
        self._tmp.cleanup()

    def test_parses_and_caches_javword_movie_page(self):
        html = """
        <html>
          <head><meta property="og:image" content="https://img.javword.com/works/SNOS-535/cover.webp" /></head>
          <body>
            <h1>Beautiful, Long-Legged, and Capable</h1>
            <div>Release Date 2026-12-21 Runtime 164 min Director TestDir</div>
            <div>Label S1 NO.1 STYLE</div>
            <a href="/en/a/1044864">Kawakitasaika</a>
            <a href="/en/g/ol">OL</a>
            <a href="/en/g/4k">4K</a>
            <img src="https://img.javword.com/works/SNOS-535/sample_1.webp" />
            <table>
              <tr>
                <td>FHD +++ SNOS-535 Test Release BTIH: fa04ce08d96722ec54195daf6352a050952904f1</td>
                <td>2.60 GB ≈ 7.4 Mbps</td>
                <td>▲ 297 seeds Sukebei</td>
                <td>Wed, 25 No</td>
                <td><a href="magnet:?xt=urn:btih:fa04ce08d96722ec54195daf6352a050952904f1&dn=SNOS-535">Open</a></td>
              </tr>
              <tr>
                <td>SD [HD 720p] SNOS-535 Test Release BTIH: 7f3236e6f2c6bddfb88a46051e833e6aaa6d840d</td>
                <td>676 MB ≈ 1.9 Mbps</td>
                <td>▲ 9 seeds Sukebei</td>
                <td>Wed, 25 No</td>
                <td><a href="magnet:?xt=urn:btih:7f3236e6f2c6bddfb88a46051e833e6aaa6d840d&dn=SNOS-535">Open</a></td>
              </tr>
            </table>
          </body>
        </html>
        """

        class FakeResp:
            status_code = 200
            text = html

        with patch.object(jw_cat.requests, "get", return_value=FakeResp()):
            res = jw_cat.fetch_and_cache_javword_movie("SNOS-535")
            self.assertIsNotNone(res)
            self.assertEqual(res["code_id"], "SNOS-535")
            self.assertEqual(res["poster_url"], "https://img.javword.com/works/SNOS-535/cover.webp")
            self.assertEqual(res["year"], 2026)
            self.assertEqual(res["runtime"], 164)
            self.assertEqual(res["actresses"], ["Kawakitasaika"])
            self.assertIn("OL", res["genres"])
            self.assertEqual(len(res["magnets"]), 2)
            self.assertEqual(res["magnets"][0]["quality"], "FHD")
            self.assertEqual(res["magnets"][0]["seeds"], 297)
            self.assertEqual(res["magnets"][0]["btih"], "fa04ce08d96722ec54195daf6352a050952904f1")
            self.assertTrue(res["magnets"][0]["magnet"].startswith("magnet:?xt=urn:btih:"))

        # Second lookup via metadata_engine should hit javword_local with zero network calls
        with patch.object(jw_cat.requests, "get", side_effect=AssertionError("Should not call network")), \
             patch.object(meta_eng.HTTP_SESSION, "get", side_effect=AssertionError("Should not call JavDatabase/TPDB")):
            diag = []
            meta = meta_eng._fetch_jav_metadata("SNOS-535", diagnostics=diag)
            self.assertEqual(meta["metadata_source"], "javword_local")
            self.assertEqual(meta["poster_url"], "https://img.javword.com/works/SNOS-535/cover.webp")
            self.assertEqual(diag[0]["provider"], "javword_local")

    def test_existing_local_magnets_are_returned_without_network_fetch(self):
        magnet = {
            "quality": "FHD",
            "release_name": "SNOS-535 Test Release",
            "btih": "fa04ce08d96722ec54195daf6352a050952904f1",
            "magnet": "magnet:?xt=urn:btih:fa04ce08d96722ec54195daf6352a050952904f1",
            "has_sub": True,
        }
        jw_cat.upsert_jav_catalog_entry({
            "code_id": "SNOS-535",
            "title": "SNOS-535 Test Release",
            "magnets": [magnet],
        })

        with patch.object(jw_cat.requests, "get", side_effect=AssertionError("local magnet should avoid network")):
            result = jw_cat.fetch_and_cache_javword_movie("snos-535")

        self.assertIsNotNone(result)
        self.assertEqual(result["magnets"], [magnet])

    def test_skips_unreleased_future_movie_without_magnets(self):
        html = """
        <html>
          <body>
            <h1>Future 2027 Preorder</h1>
            <div>Release Date 2027-02-15 Runtime 120 min</div>
          </body>
        </html>
        """

        class FakeResp:
            status_code = 200
            text = html

        with patch.object(jw_cat.requests, "get", return_value=FakeResp()):
            res = jw_cat.fetch_and_cache_javword_movie("SNOS-999")
            self.assertIsNone(res)
