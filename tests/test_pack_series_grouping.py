"""Multi-file TorBox parents (site rips) become one Library series.

These tests pin the detection rules: three or more video files under one cloud
parent without SxxExx are grouped under the parent title, adult categories are
never rewritten, and manual titles are left alone.
"""

import sqlite3
import unittest
from pathlib import Path

import database_manager as db
import metadata_engine as meta_eng

ROOT = Path(__file__).resolve().parents[1]


SCHEMA = """
CREATE TABLE media_items (
    id INTEGER PRIMARY KEY,
    source_type TEXT,
    torbox_kind TEXT,
    torbox_item_id TEXT,
    parent_name TEXT,
    file_name TEXT,
    title TEXT,
    content_category TEXT,
    series_title TEXT,
    season_num INTEGER,
    episode_num INTEGER,
    title_is_manual INTEGER DEFAULT 0,
    tmdb_id INTEGER,
    anilist_id INTEGER,
    local_poster_path TEXT,
    poster_url TEXT
)
"""


class PackGroupingTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.execute(SCHEMA)

    def tearDown(self):
        self.conn.close()

    def _insert(self, rows):
        for row in rows:
            base = {
                "source_type": "cloud",
                "torbox_kind": "torrent",
                "torbox_item_id": "9001",
                "parent_name": "",
                "file_name": "",
                "title": "",
                "content_category": "english_adult",
                "series_title": None,
                "season_num": None,
                "episode_num": None,
                "title_is_manual": 0,
            }
            base.update(row)
            self.conn.execute(
                "INSERT INTO media_items ("
                "id, source_type, torbox_kind, torbox_item_id, parent_name, file_name,"
                " title, content_category, series_title, season_num, episode_num, title_is_manual"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    base["id"], base["source_type"], base["torbox_kind"],
                    base["torbox_item_id"], base["parent_name"], base["file_name"],
                    base["title"] or base["file_name"], base["content_category"],
                    base["series_title"], base["season_num"], base["episode_num"],
                    base["title_is_manual"],
                ),
            )
        self.conn.commit()

    def _rows(self):
        return {
            row["id"]: dict(row)
            for row in self.conn.execute("SELECT * FROM media_items")
        }

    def test_numeric_names_use_leading_number_as_episode(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4"},
            {"id": 3, "file_name": "003.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual({rows[i]["series_title"] for i in rows}, {"Massage Czech"})
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [1, 2, 3])
        self.assertEqual(rows[1]["season_num"], 1)
        self.assertEqual(rows[1]["content_category"], "english_adult")

    def test_non_numeric_names_fall_back_to_sorted_order(self):
        self._insert([
            {"id": 1, "file_name": "za20-b.mp4"},
            {"id": 2, "file_name": "za10-a.mp4"},
            {"id": 3, "file_name": "za30-c.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("HazeHer.Haze 720p Full Site Rip Hot Sexy College Sorority Hazing",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual(rows[1]["series_title"], "HazeHer Haze")
        self.assertEqual(rows[2]["series_title"], "HazeHer Haze")
        self.assertEqual(rows[2]["episode_num"], 1)  # za10-a
        self.assertEqual(rows[1]["episode_num"], 2)  # za20-b
        self.assertEqual(rows[3]["episode_num"], 3)  # za30-c

    def test_sxxe_pack_keeps_parsed_episode_numbers(self):
        self._insert([
            {"id": 1, "file_name": "Show.S01E05.mkv"},
            {"id": 2, "file_name": "Show.S01E06.mkv"},
            {"id": 3, "file_name": "Show.S01E07.mkv"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Show S01 COMPLETE 1080p",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [5, 6, 7])
        self.assertEqual(rows[1]["season_num"], 1)
        self.assertEqual(rows[1]["series_title"], "Show")

    def test_two_files_are_below_the_pack_threshold(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertIsNone(rows[1]["episode_num"])
        self.assertIsNone(rows[1]["season_num"])

    def test_hash_parent_is_not_used_as_a_series_title(self):
        self._insert([
            {"id": 1, "file_name": "a.mp4"},
            {"id": 2, "file_name": "b.mp4"},
            {"id": 3, "file_name": "c.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("d69d19ae6636a300c06aea8941d67a82db35d323",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertIsNone(rows[1]["episode_num"])
        self.assertNotEqual(rows[1]["series_title"], "d69d19ae6636a300c06aea8941d67a82db35d323")

    def test_manual_title_blocks_pack_renumbering(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4", "title_is_manual": 1},
            {"id": 2, "file_name": "002.mp4", "title_is_manual": 1},
            {"id": 3, "file_name": "003.mp4", "title_is_manual": 1},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertIsNone(rows[1]["episode_num"])

    def test_general_movie_pack_is_upgraded_to_tv_show(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4", "content_category": "general_movie"},
            {"id": 2, "file_name": "002.mp4", "content_category": "general_movie"},
            {"id": 3, "file_name": "003.mp4", "content_category": "general_movie"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Czech Wife Swapping 6 Movies",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual(rows[1]["content_category"], "tv_show")
        self.assertEqual(rows[1]["series_title"], "Czech Wife Swapping")
        # A second pass must not report or change anything: the whole point of
        # running this at every start is that it converges.
        self.assertEqual(db.consolidate_series_groups(self.conn), 0)

    def test_mainstream_tv_pack_is_left_to_sxxe_consolidation(self):
        self._insert([
            {
                "id": 1, "file_name": "The.Rings.of.Power.S02E01.mkv",
                "content_category": "tv_show",
                "series_title": "The Lord of the Rings: The Rings of Power",
                "season_num": 2, "episode_num": 1, "tmdb_id": 90802,
                "parent_name": "The Lord of the Rings The Rings of Power S02 UHD",
            },
            {
                "id": 2, "file_name": "The.Rings.of.Power.S02E02.mkv",
                "content_category": "tv_show",
                "series_title": "The Lord of the Rings: The Rings of Power",
                "season_num": 2, "episode_num": 2, "tmdb_id": 90802,
                "parent_name": "The Lord of the Rings The Rings of Power S02 UHD",
            },
            {
                "id": 3, "file_name": "The.Rings.of.Power.S02E03.mkv",
                "content_category": "tv_show",
                "series_title": "The Lord of the Rings: The Rings of Power",
                "season_num": 2, "episode_num": 3, "tmdb_id": 90802,
                "parent_name": "The Lord of the Rings The Rings of Power S02 UHD",
            },
        ])
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        for i in (1, 2, 3):
            self.assertEqual(rows[i]["content_category"], "tv_show")
            self.assertEqual(
                rows[i]["series_title"], "The Lord of the Rings: The Rings of Power"
            )
            self.assertEqual(rows[i]["season_num"], 2)
            self.assertEqual(rows[i]["episode_num"], i)
        self.assertEqual(db.consolidate_series_groups(self.conn), 0)

    def test_split_scenes_parent_is_not_turned_into_episodes(self):
        self._insert([
            {"id": 1, "file_name": "scene1.mp4"},
            {"id": 2, "file_name": "scene2.mp4"},
            {"id": 3, "file_name": "scene3.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("MILF Lessons From The Bedroom 8 MYLF 2026 XXX WEB DL 1080p SPLIT SCENES",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertIsNone(rows[1]["episode_num"])

    def test_plus_separated_split_scenes_is_not_grouped(self):
        # Parents pasted from a forum often use '+' instead of spaces. A split
        # film must stay a single title even when its parts are numbered.
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4"},
            {"id": 3, "file_name": "003.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("Luxure+Uninhibited+Wives+(DORCEL)+2026.1080p.split+scenes",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertIsNone(rows[1]["episode_num"])

    def test_unnumbered_unbranded_clip_parent_is_not_grouped(self):
        self._insert([
            {"id": 1, "file_name": "Adele stephens full nude workout video.wmv"},
            {"id": 2, "file_name": "Aerobic girls body paint 1-5.wmv"},
            {"id": 3, "file_name": "Aerobic girls car ride 2-6.wmv"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Sports",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertIsNone(rows[1]["episode_num"])

    def test_site_rip_parent_groups_without_numbers(self):
        self._insert([
            {"id": 1, "file_name": "Amelie Loren.avi"},
            {"id": 2, "file_name": "Angelina.avi"},
            {"id": 3, "file_name": "Anna Epper.avi"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("Defloration.com xXx Full Site Rip@Mastitorrents",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual(rows[1]["series_title"], "Defloration com xXx")
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [1, 2, 3])

    def test_jav_code_pack_is_not_grouped(self):
        self._insert([
            {"id": 1, "file_name": "SDJS-390.mp4", "content_category": "jav"},
            {"id": 2, "file_name": "SDJS-390-part2.mp4", "content_category": "jav"},
            {"id": 3, "file_name": "SDJS-390-part3.mp4", "content_category": "jav"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("SDJS-390",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertIsNone(rows[1]["episode_num"])
        self.assertIsNone(rows[1]["season_num"])


class PackTitleTests(unittest.TestCase):
    def test_site_rip_suffix_and_quality_tokens_are_removed(self):
        self.assertEqual(db._pack_series_title("Massage Czech site rip"), "Massage Czech")
        self.assertEqual(
            db._pack_series_title("HazeHer.Haze 720p Full Site Rip Hot Sexy"),
            "HazeHer Haze",
        )
        self.assertEqual(
            db._pack_series_title("College Rules Siterip 1080p"), "College Rules"
        )

    def test_hash_and_short_names_are_rejected(self):
        self.assertEqual(db._pack_series_title("a" * 40), "")
        self.assertEqual(db._pack_series_title(""), "")


class AdultSeriesLookupTests(unittest.TestCase):
    def test_adult_category_skips_external_season_lookup(self):
        for category in ("english_adult", "jav", "indo", "indo_movie"):
            with self.subTest(category=category):
                self.assertEqual(
                    meta_eng.fetch_official_series_seasons("Massage Czech", category=category),
                    (None, []),
                )


class SeriesSurfaceContractTests(unittest.TestCase):
    def test_series_view_includes_gated_adult_packs(self):
        series = (ROOT / "static" / "ui" / "views" / "series-entry.js").read_text(encoding="utf-8")
        self.assertIn('"english_adult", "jav", "indo"', series)
        self.assertIn("v6-card--hover-cover", series)
        self.assertIn("approveAdultSeriesGate", series)
        self.assertIn("18+", series)

    def test_controller_exposes_series_only_adult_gate(self):
        controller = (ROOT / "static" / "ui" / "gui-v6.js").read_text(encoding="utf-8")
        self.assertIn("function approveAdultSeriesGate()", controller)
        self.assertIn("approveAdultSeriesGate,", controller)
        self.assertIn("adultSeriesApproved: adultGateApproved(),", controller)


if __name__ == "__main__":
    unittest.main()
