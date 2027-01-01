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
    classification_locked INTEGER DEFAULT 0,
    tmdb_id INTEGER,
    anilist_id INTEGER,
    local_poster_path TEXT,
    poster_url TEXT
);
CREATE TABLE pack_settings (
    pack_key TEXT PRIMARY KEY,
    numbering_mode TEXT NOT NULL DEFAULT 'auto',
    series_title TEXT,
    episode_start INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL
);
CREATE TABLE pack_audit (
    pack_key TEXT PRIMARY KEY,
    torbox_kind TEXT,
    torbox_item_id TEXT,
    parent_name TEXT,
    series_title TEXT,
    video_files INTEGER NOT NULL DEFAULT 0,
    decision TEXT NOT NULL DEFAULT 'skipped',
    reason TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
"""


class PackGroupingTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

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
                "classification_locked": 0,
                "local_poster_path": None,
                "poster_url": None,
            }
            base.update(row)
            self.conn.execute(
                "INSERT INTO media_items ("
                "id, source_type, torbox_kind, torbox_item_id, parent_name, file_name,"
                " title, content_category, series_title, season_num, episode_num, title_is_manual,"
                " classification_locked, local_poster_path, poster_url"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    base["id"], base["source_type"], base["torbox_kind"],
                    base["torbox_item_id"], base["parent_name"], base["file_name"],
                    base["title"] or base["file_name"], base["content_category"],
                    base["series_title"], base["season_num"], base["episode_num"],
                    base["title_is_manual"], base["classification_locked"],
                    base["local_poster_path"], base["poster_url"],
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

    def test_episode_word_pack_gets_episode_numbers(self):
        # An adult reality show spells its numbering out instead of using
        # SxxExx. The explicit word is the same evidence, and without it the
        # five files stay unnumbered and never reach the Series view.
        self._insert([
            {
                "id": 1,
                "file_name": "Jenna Jameson's American Sex Star - 1x03 Special Edition.avi",
                "content_category": "jav",
            },
            {
                "id": 2,
                "file_name": "Jenna Jameson's American Sex Star - Episode 1.avi",
                "content_category": "jav",
            },
            {
                "id": 3,
                "file_name": "Jenna Jameson's American Sex Star - Episode 2.avi",
                "content_category": "jav",
            },
            {
                "id": 4,
                "file_name": "Jenna Jameson's American Sex Star - Episode 3.avi",
                "content_category": "jav",
            },
            {
                "id": 5,
                "file_name": "Jenna Jameson's American Sex Star - Episode 4.avi",
                "content_category": "jav",
            },
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("Jennas American Sex Star (Playboy TV) Adult Reality Show (DVDRip)",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3, 4, 5)], [3, 1, 2, 3, 4])
        self.assertEqual({rows[i]["season_num"] for i in rows}, {1})
        self.assertEqual(
            {rows[i]["series_title"] for i in rows},
            {"Jenna Jameson's American Sex Star"},
        )
        # The stored adult category must survive the numbering pass.
        self.assertEqual({rows[i]["content_category"] for i in rows}, {"jav"})
        self.assertEqual(db.consolidate_series_groups(self.conn), 0)

    def test_episode_abbreviations_are_parsed(self):
        self._insert([
            {"id": 1, "file_name": "Show - Ep 2.mkv", "content_category": "tv_show"},
            {"id": 2, "file_name": "Show - E03.mkv", "content_category": "tv_show"},
            {"id": 3, "file_name": "Show - Episode 4.mkv", "content_category": "tv_show"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Show Season 1 DVD",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [2, 3, 4])
        self.assertEqual({rows[i]["season_num"] for i in rows}, {1})

    def test_scene_word_is_not_an_episode_number(self):
        # A split-scene film is not a series; "Scene 3" must not be read as an
        # episode even though it is numbered.
        self._insert([
            {"id": 1, "file_name": "Team Skeet - Daughter Swap 19 Scene 1 1080p.mp4"},
            {"id": 2, "file_name": "Team Skeet - Daughter Swap 19 Scene 2 1080p.mp4"},
            {"id": 3, "file_name": "Team Skeet - Daughter Swap 19 Scene 3 1080p.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("Daughter+Swap+19+[Team+Skeet+2026]+XXX+WEB-DL+1080p+SPLIT+SCENES+MP4-P2P+[XC]",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        for i in (1, 2, 3):
            self.assertIsNone(rows[i]["episode_num"])
            self.assertIsNone(rows[i]["season_num"])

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

    def test_czech_harem_multi_movies_pack_with_part_suffixes_is_grouped(self):
        self._insert([
            {"id": 1, "file_name": "czech-harem-7-part-1-1280x720-2000kbps.wmv", "content_category": "english_adult"},
            {"id": 2, "file_name": "czech-harem-5-part-2-1280x720-2000kbps.wmv", "content_category": "english_adult"},
            {"id": 3, "file_name": "czech-harem-6-part-1-1280x720-2000kbps.wmv", "content_category": "english_adult"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Czech-Harem 12 Movies 2",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual(rows[2]["series_title"], "Czech-Harem 2")
        self.assertEqual(rows[2]["season_num"], 1)
        self.assertEqual(rows[2]["episode_num"], 1)
        self.assertEqual(rows[3]["episode_num"], 2)
        self.assertEqual(rows[1]["episode_num"], 3)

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

    def test_site_rip_spec_example_groups_and_titles_each_file(self):
        self._insert([
            {"id": 1, "file_name": "01.mp4"},
            {"id": 2, "file_name": "02.mp4"},
            {"id": 3, "file_name": "03.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("[StudioX] Brand Name - Site Rip - 12 Videos 2024 1080p",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual({rows[i]["series_title"] for i in rows}, {"Brand Name"})
        self.assertEqual({rows[i]["title"] for i in rows}, {"Brand Name"})
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [1, 2, 3])
        self.assertEqual({rows[i]["season_num"] for i in rows}, {1})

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

    def test_general_movie_pack_keeps_its_category_instead_of_becoming_tv_show(self):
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
        # Pack episode numbers are curation evidence, not a TV-show verdict.
        # Only an explicit classifier/manual decision may change the category.
        self.assertEqual(rows[1]["content_category"], "general_movie")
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

    def test_split_scenes_pack_is_not_turned_into_episodes(self):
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

    def test_split_scenes_pack_groups_when_user_forces_a_mode(self):
        # Ten scenes catch the lexical trap: "Scene 10" sorts before "Scene 2",
        # so the explicit mark has to drive the numbering.
        self._insert([
            {"id": i, "file_name": f"Show - Scene {i} 1080p.mp4"}
            for i in range(1, 11)
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("Show+2026+XXX+WEB-DL+1080p+SPLIT+SCENES+MP4-P2P",),
        )
        self._pack_setting("sequential")
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual([rows[i]["episode_num"] for i in range(1, 11)], list(range(1, 11)))
        self.assertEqual({rows[i]["series_title"] for i in rows}, {"Show"})
        self.assertEqual({rows[i]["content_category"] for i in rows}, {"english_adult"})
        audit = {
            row["pack_key"]: dict(row)
            for row in self.conn.execute("SELECT * FROM pack_audit")
        }
        self.assertEqual(audit["torrent:9001"]["decision"], "grouped")
        self.assertEqual(audit["torrent:9001"]["reason"], "sequential")

    def test_split_scenes_manual_mode_offsets_scene_numbers(self):
        self._insert([
            {"id": 1, "file_name": "Film - Scene 1.mp4"},
            {"id": 2, "file_name": "Film - Scene 2.mp4"},
            {"id": 3, "file_name": "Film - Scene 3.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Film XXX SPLIT SCENES",)
        )
        self._pack_setting("manual", start=101)
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [101, 102, 103])
        self.assertEqual(rows[1]["series_title"], "Film")

    def test_split_scenes_group_is_undone_when_override_is_reset(self):
        self._insert([
            {"id": 1, "file_name": "Show - Scene 1.mp4"},
            {"id": 2, "file_name": "Show - Scene 2.mp4"},
            {"id": 3, "file_name": "Show - Scene 3.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Show XXX SPLIT SCENES",)
        )
        self._pack_setting("sequential")
        db.consolidate_series_groups(self.conn)
        self.assertIsNotNone(self._rows()[1]["episode_num"])

        self.conn.execute("DELETE FROM pack_settings")
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        for i in (1, 2, 3):
            self.assertIsNone(rows[i]["episode_num"])
            self.assertIsNone(rows[i]["season_num"])
            self.assertTrue(rows[i]["series_title"].endswith(f"Scene {i}"))
        # A third pass must not keep clearing anything.
        self.assertEqual(db.consolidate_series_groups(self.conn), 0)

    def test_plus_separated_numbered_split_scenes_is_grouped(self):
        # Parents pasted from a forum often use '+' instead of spaces. A split
        # film with numbered files (001, 002, 003...) has collection order, so
        # 3+ files become episodes and the release year before the quality
        # token is dropped from the series title.
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4"},
            {"id": 3, "file_name": "003.mp4"},
            {"id": 4, "file_name": "004.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("Fucking+The+Boss+3+(Digital+Sin)+2026.1080p.split+scenes",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual(
            [rows[i]["episode_num"] for i in (1, 2, 3, 4)], [1, 2, 3, 4]
        )
        self.assertEqual(
            {rows[i]["series_title"] for i in rows}, {"Fucking The Boss 3"}
        )
        self.assertEqual({rows[i]["content_category"] for i in rows}, {"english_adult"})
        audit = {
            row["pack_key"]: dict(row)
            for row in self.conn.execute("SELECT * FROM pack_audit")
        }
        self.assertEqual(audit["torrent:9001"]["decision"], "grouped")
        self.assertEqual(audit["torrent:9001"]["reason"], "auto")

    def test_split_scenes_with_two_numbered_files_stays_ungrouped(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?",
            ("Some+Film+2026.1080p.split+scenes",),
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertIsNone(rows[1]["episode_num"])
        self.assertIsNone(rows[2]["episode_num"])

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
        self.assertEqual(rows[1]["series_title"], "Defloration com")
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [1, 2, 3])

    def test_scene_marker_drives_auto_numbering(self):
        self._insert([
            {"id": 1, "file_name": "Show - Scene 10 1080p.mp4"},
            {"id": 2, "file_name": "Show - Scene 2 1080p.mp4"},
            {"id": 3, "file_name": "Show - Scene 11 1080p.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Show site rip",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual(rows[1]["episode_num"], 10)
        self.assertEqual(rows[2]["episode_num"], 2)
        self.assertEqual(rows[3]["episode_num"], 11)
        self.assertEqual({rows[i]["series_title"] for i in rows}, {"Show"})

    def test_non_contiguous_leading_numbers_fall_back_to_sorted_order(self):
        self._insert([
            {"id": 1, "file_name": "010.mp4"},
            {"id": 2, "file_name": "020.mp4"},
            {"id": 3, "file_name": "030.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [1, 2, 3])

    def test_bare_number_files_use_pack_title(self):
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
        self.assertEqual({rows[i]["title"] for i in rows}, {"Massage Czech"})
        self.assertEqual(db.consolidate_series_groups(self.conn), 0)

    def test_classification_locked_blocks_pack_renumbering(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4"},
            {"id": 3, "file_name": "003.mp4", "classification_locked": 1},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        for i in (1, 2, 3):
            self.assertIsNone(rows[i]["episode_num"])
            self.assertIsNone(rows[i]["season_num"])
            self.assertNotEqual(rows[i]["series_title"], "Massage Czech")
        audit = {
            row["pack_key"]: dict(row)
            for row in self.conn.execute("SELECT * FROM pack_audit")
        }
        self.assertEqual(audit["torrent:9001"]["reason"], "classification_locked")

    def test_off_mode_leaves_manual_and_locked_rows_untouched(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4"},
            {"id": 3, "file_name": "003.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        db.consolidate_series_groups(self.conn)
        self.assertIsNotNone(self._rows()[1]["episode_num"])
        self.conn.execute("UPDATE media_items SET title_is_manual = 1 WHERE id = 1")
        self.conn.execute(
            "UPDATE media_items SET classification_locked = 1 WHERE id = 2"
        )
        self._pack_setting("off")
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual(rows[1]["episode_num"], 1)
        self.assertEqual(rows[2]["episode_num"], 2)
        self.assertIsNone(rows[3]["episode_num"])
        self.assertIsNone(rows[3]["season_num"])
        self.assertNotEqual(rows[3]["series_title"], "Massage Czech")
        self.assertEqual(rows[3]["title"], "003")

    def _pack_setting(self, mode, title="", start=1, item_id="9001"):
        self.conn.execute(
            "INSERT OR REPLACE INTO pack_settings (pack_key, numbering_mode,"
            " series_title, episode_start, updated_at) VALUES (?,?,?,?,?)",
            (f"torrent:{item_id}", mode, title, start, "2026-01-01T00:00:00"),
        )

    def test_sequential_mode_ignores_file_numbers(self):
        self._insert([
            {"id": 1, "file_name": "010.mp4"},
            {"id": 2, "file_name": "020.mp4"},
            {"id": 3, "file_name": "030.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        self._pack_setting("sequential")
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [1, 2, 3])
        self.assertEqual(rows[1]["series_title"], "Massage Czech")

    def test_manual_mode_uses_episode_start(self):
        self._insert([
            {"id": 1, "file_name": "010.mp4"},
            {"id": 2, "file_name": "020.mp4"},
            {"id": 3, "file_name": "030.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        self._pack_setting("manual", title="Massage Files", start=101)
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual([rows[i]["episode_num"] for i in (1, 2, 3)], [101, 102, 103])
        self.assertEqual(rows[1]["series_title"], "Massage Files")

    def test_off_mode_splits_a_grouped_pack_again(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4"},
            {"id": 3, "file_name": "003.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        db.consolidate_series_groups(self.conn)
        self.assertIsNotNone(self._rows()[1]["episode_num"])
        self._pack_setting("off")
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        for i in (1, 2, 3):
            self.assertIsNone(rows[i]["episode_num"])
            self.assertIsNone(rows[i]["season_num"])
        self.assertEqual(db.consolidate_series_groups(self.conn), 0)

    def test_audit_records_grouped_and_skipped_reasons(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4"},
            {"id": 3, "file_name": "003.mp4"},
            {"id": 4, "file_name": "scene1.mp4", "torbox_item_id": "9002"},
            {"id": 5, "file_name": "scene2.mp4", "torbox_item_id": "9002"},
            {"id": 6, "file_name": "scene3.mp4", "torbox_item_id": "9002"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = 'Massage Czech site rip'"
            " WHERE torbox_item_id = '9001'"
        )
        self.conn.execute(
            "UPDATE media_items SET parent_name = 'Some Film SPLIT SCENES'"
            " WHERE torbox_item_id = '9002'"
        )
        db.consolidate_series_groups(self.conn)
        audit = {
            row["pack_key"]: dict(row)
            for row in self.conn.execute("SELECT * FROM pack_audit")
        }
        self.assertEqual(audit["torrent:9001"]["decision"], "grouped")
        self.assertEqual(audit["torrent:9001"]["reason"], "auto")
        self.assertEqual(audit["torrent:9002"]["decision"], "skipped")
        self.assertEqual(audit["torrent:9002"]["reason"], "split_scenes")

    def test_pack_does_not_copy_unverified_sibling_poster(self):
        self._insert([
            {"id": 1, "file_name": "001.mp4"},
            {"id": 2, "file_name": "002.mp4", "poster_url": "https://example.test/a.jpg"},
            {"id": 3, "file_name": "003.mp4"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Massage Czech site rip",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertIsNone(rows[1]["poster_url"])
        self.assertIsNone(rows[3]["poster_url"])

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

    def test_czech_harem_multi_movies_pack_with_part_suffixes_is_grouped(self):
        self._insert([
            {"id": 1, "file_name": "czech-harem-7-part-1-1280x720-2000kbps.wmv", "content_category": "english_adult"},
            {"id": 2, "file_name": "czech-harem-5-part-2-1280x720-2000kbps.wmv", "content_category": "english_adult"},
            {"id": 3, "file_name": "czech-harem-6-part-1-1280x720-2000kbps.wmv", "content_category": "english_adult"},
        ])
        self.conn.execute(
            "UPDATE media_items SET parent_name = ?", ("Czech-Harem 12 Movies 2",)
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual(rows[2]["series_title"], "Czech-Harem 2")
        self.assertEqual(rows[2]["season_num"], 1)
        self.assertEqual(rows[2]["episode_num"], 1)
        self.assertEqual(rows[3]["episode_num"], 2)
        self.assertEqual(rows[1]["episode_num"], 3)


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

    def test_pack_series_title_keeps_a_bare_trailing_year(self):
        self.assertEqual(
            db._pack_series_title("Blade Runner 2049"), "Blade Runner 2049"
        )
        self.assertEqual(
            db._pack_series_title("Fucking The Boss 3 (Digital Sin) 2026.1080p.split scenes"),
            "Fucking The Boss 3",
        )

    def test_pack_series_title_year_rule_and_generic_names(self):
        self.assertEqual(
            db._pack_series_title(
                "[StudioX] Brand Name - Site Rip - 12 Videos 2024 1080p"
            ),
            "Brand Name",
        )
        self.assertEqual(db._pack_series_title("Brand Name 2024"), "Brand Name 2024")
        self.assertEqual(
            db._pack_series_title("Brand Name 2024 Site Rip"), "Brand Name 2024"
        )
        self.assertEqual(
            db._pack_series_title("Brand Name 2024 Site Rip 1080p"), "Brand Name"
        )
        self.assertEqual(db._pack_series_title("Downloads"), "")
        self.assertEqual(db._pack_series_title("Movies"), "")


class SeriesDisplayTitleOverrideTests(unittest.TestCase):
    def test_series_meta_display_title_wins_over_row_series_title(self):
        import routes_discovery

        overview = routes_discovery._series_overview_payload(
            [{"id": 1, "series_title": "Brand Name", "title": "001"}],
            meta={"display_title": "Renamed Pack"},
        )
        self.assertEqual(overview["display_title"], "Renamed Pack")


class PackSceneTests(unittest.TestCase):
    def test_scene_title_uses_the_shared_file_prefix(self):
        items = [
            {"id": 1, "file_name": "Team Skeet - Daughter Swap 19 Scene 1 1080p.mp4"},
            {"id": 2, "file_name": "Team Skeet - Daughter Swap 19 Scene 2 1080p.mp4"},
        ]
        self.assertEqual(db._pack_scene_title(items), "Team Skeet - Daughter Swap 19")

    def test_scene_title_is_empty_without_a_marker(self):
        self.assertEqual(
            db._pack_scene_title([{"id": 1, "file_name": "001.mp4"}]), ""
        )

    def test_scene_numbers_reject_mixed_names_and_duplicates(self):
        self.assertEqual(
            db._pack_scene_numbers([
                {"id": 1, "file_name": "Film Scene 1.mp4"},
                {"id": 2, "file_name": "Film.mp4"},
            ]),
            {},
        )
        self.assertEqual(
            db._pack_scene_numbers([
                {"id": 1, "file_name": "Film Scene 1.mp4"},
                {"id": 2, "file_name": "Film Scene 1.mp4"},
            ]),
            {},
        )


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
        groups = (ROOT / "static" / "ui" / "core" / "series-groups.js").read_text(encoding="utf-8")
        self.assertIn('"english_adult", "jav", "indo"', groups)
        self.assertIn("MIN_ADULT_PACK_ITEMS = 3", groups)
        self.assertIn("qualifiesForSeriesView", groups)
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
