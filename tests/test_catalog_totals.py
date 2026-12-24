"""Catalog display totals must come from server aggregates, not the loaded page.

`/api/bootstrap` is paginated, so the GUI only holds the first page(s) in
`state.items`. Every headline number (total, cloud/local, metadata, subtitle,
poster, watched, category chips) has to reflect the whole catalog; otherwise the
Library reports "250" for a 700-item library.
"""

import os
import re
import tempfile
import unittest

import database_manager as db


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUI_JS = os.path.join(ROOT, "static", "ui", "gui-v6.js")
STATS_ENTRY = os.path.join(ROOT, "static", "ui", "views", "stats-entry.js")


class TelemetryCatalogAggregateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self._old = (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR)
        for name, value in (
            ("DB_DIR", self.temp_dir.name),
            ("DB_PATH", os.path.join(self.temp_dir.name, "torbox_media_hub.db")),
            ("CACHE_DIR", os.path.join(self.temp_dir.name, "cache")),
            ("BACKUP_DIR", os.path.join(self.temp_dir.name, "backups")),
            ("PLAYLIST_DIR", os.path.join(self.temp_dir.name, "playlists")),
        ):
            setattr(db, name, value)
        db.init_db()

    def tearDown(self):
        (db.DB_DIR, db.DB_PATH, db.CACHE_DIR, db.BACKUP_DIR, db.PLAYLIST_DIR) = self._old
        self.temp_dir.cleanup()

    def _insert_many(self, rows):
        stamp = "2026-01-01"
        payload = [
            (
                f"cloud:{index}", f"Item {index}.mkv", f"Item {index}", category,
                "cloud" if index % 3 else "local",
                1 if index % 2 == 0 else 0,
                1 if index % 5 == 0 else 0,
                1 if index % 7 == 0 else 0,
                stamp, stamp,
            )
            for index, category in rows
        ]
        with db.get_connection() as conn:
            conn.executemany(
                "INSERT INTO media_items"
                " (unique_key, file_name, title, content_category, source_type,"
                "  has_metadata, has_subtitle, is_watched, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                payload,
            )

    def _insert(self, index, category):
        self._insert_many([(index, category)])

    def test_aggregates_cover_the_whole_catalog_not_one_page(self):
        categories = ["general_movie", "tv_show", "anime", "jav", "indo", "uncategorized"]
        self._insert_many([(index, categories[index % len(categories)]) for index in range(700)])
        stats = db.get_telemetry_stats()
        self.assertEqual(stats["total"], 700)
        self.assertEqual(stats["cloud_count"] + stats["local_count"], 700)
        self.assertEqual(stats["general_count"], 117)  # ceil(700/6)
        self.assertEqual(
            stats["general_count"] + stats["series_count"] + stats["anime_count"]
            + stats["jav_count"] + stats["indo_count"] + stats["uncategorized_count"],
            700,
        )

    def test_poster_and_category_aggregates_exist(self):
        self._insert(0, "indo_movie")
        self._insert(1, "jav")
        stats = db.get_telemetry_stats()
        self.assertIn("has_poster_count", stats)
        self.assertIn("indo_count", stats)
        self.assertIn("english_adult_count", stats)
        self.assertEqual(stats["indo_movie_count"], 1)
        self.assertEqual(stats["jav_count"], 1)
        self.assertEqual(stats["total"], 2)


class GuiCatalogTotalsContractTests(unittest.TestCase):
    def setUp(self):
        with open(GUI_JS, encoding="utf-8") as fh:
            self.js = fh.read()
        with open(STATS_ENTRY, encoding="utf-8") as fh:
            self.stats_entry = fh.read()

    def test_controller_tracks_server_catalog_total(self):
        for needle in (
            "state.catalogTotal",
            "state.catalogHasMore",
            "function catalogTotals()",
            "function catalogCategoryCounts()",
            "function loadMoreCatalog()",
            "function ensureFullCatalog()",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, self.js)

    def test_bootstrap_stores_total_and_has_more(self):
        block = self.js.split("async function refreshBootstrap", 1)[1].split(
            "function startTaskWatch", 1
        )[0]
        self.assertIn("data.total", block)
        self.assertIn("data.has_more", block)
        self.assertIn("state.catalogTotal", block)

    def test_library_grid_does_not_use_page_length_as_catalog_size(self):
        with open(
            os.path.join(ROOT, "static", "ui", "views", "library-grid.js"),
            encoding="utf-8",
        ) as handle:
            library = handle.read()
        self.assertIn("catalogTotals()", library)
        # The old bug: the whole stat grid derived from the loaded page.
        self.assertNotIn("const total = state.items.length;", library)
        self.assertNotIn("const movieCount = state.items.filter", library)
        self.assertIn("renderLibraryContent(host, libraryContext())", self.js)
        ctx = self.js.split("function libraryContext()", 1)[1].split("}", 1)[0]
        self.assertIn("catalogTotals", ctx)

    def test_home_explore_hub_uses_aggregates(self):
        with open(
            os.path.join(ROOT, "static", "ui", "views", "home-library-components.js"),
            encoding="utf-8",
        ) as handle:
            hub = handle.read()
        self.assertIn("catalogTotals()", hub)
        self.assertIn("catalogCategoryCounts()", hub)
        self.assertNotIn("const total = state.items.length;", hub)

    def test_hero_slides_use_aggregates(self):
        with open(
            os.path.join(ROOT, "static", "ui", "views", "home-hero.js"),
            encoding="utf-8",
        ) as handle:
            hero = handle.read()
        self.assertIn("function heroSlides()", hero)
        self.assertIn("export function renderHomeHero(host, ctx)", hero)
        self.assertNotIn("const total = state.items.length;", hero)

    def test_stats_view_uses_aggregates(self):
        self.assertIn("catalogTotals()", self.stats_entry)
        self.assertIn("catalogCategoryCounts()", self.stats_entry)
        self.assertNotIn("const total = items.length;", self.stats_entry)
        # Context builder must expose the helpers the module consumes.
        ctx = self.js.split("function statsContext()", 1)[1].split("}", 1)[0]
        self.assertIn("catalogTotals", ctx)
        self.assertIn("catalogCategoryCounts", ctx)


if __name__ == "__main__":
    unittest.main()
