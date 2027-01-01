"""Adult site-rip packs must be English Adult and never promoted to TV Shows."""

from __future__ import annotations

import os
import sqlite3
import tempfile
import unittest

import classification_engine as ce
import database_manager as db
import metadata_engine as me


PARENT = "ShoplyfterMYLF 1080p Site Rip - Current as of 2nd Jan 2024"
FILES = [
    "ShoplyfterMYLF.19.11.08.Amber.Chase.1080p.mp4",
    "ShoplyfterMYLF.19.11.08.Dana.Dearmond.1080p.mp4",
    "ShoplyfterMYLF.19.11.08.Sheena.Ryder.1080p.mp4",
]


class AdultSiteRipClassificationTests(unittest.TestCase):
    def test_compound_adult_brand_in_site_rip_parent_is_recognized(self):
        self.assertEqual(me._known_adult_site_rip_parent(PARENT), "Shoplyfter")
        self.assertEqual(db._pack_series_title(PARENT), "ShoplyfterMYLF")

    def test_actual_shoplyfter_pack_file_classifies_as_english_adult(self):
        result = ce.classify_media(FILES[0], parent_name=PARENT)
        self.assertEqual(result["detected_category"], "english_adult")
        self.assertEqual(result["classification_method"], "known_adult_site_rip_parent")
        self.assertEqual(result["category_confidence"], 97)
        self.assertEqual(result["signals"], ["known_adult_site_rip_parent"])

    def test_unrelated_video_pack_without_adult_brand_stays_unclassified(self):
        self.assertIsNone(
            me._known_adult_site_rip_parent("Holiday Videos Pack 2024")
        )


class PackConsolidationGuardTests(unittest.TestCase):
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

    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(self.SCHEMA)

    def tearDown(self):
        self.conn.close()

    def _insert(self, rows):
        for row in rows:
            base = {
                "source_type": "cloud",
                "torbox_kind": "torrent",
                "torbox_item_id": "183639572",
                "parent_name": PARENT,
                "file_name": "sample.mp4",
                "title": "",
                "content_category": "english_adult",
                "series_title": None,
                "season_num": None,
                "episode_num": None,
                "title_is_manual": 0,
                "classification_locked": 0,
                "tmdb_id": None,
                "anilist_id": None,
                "local_poster_path": None,
                "poster_url": None,
            }
            base.update(row)
            self.conn.execute(
                "INSERT INTO media_items ("
                "id, source_type, torbox_kind, torbox_item_id, parent_name, file_name,"
                " title, content_category, series_title, season_num, episode_num,"
                " title_is_manual, classification_locked, tmdb_id, anilist_id,"
                " local_poster_path, poster_url"
                ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    base["id"],
                    base["source_type"],
                    base["torbox_kind"],
                    base["torbox_item_id"],
                    base["parent_name"],
                    base["file_name"],
                    base["title"] or base["file_name"],
                    base["content_category"],
                    base["series_title"],
                    base["season_num"],
                    base["episode_num"],
                    base["title_is_manual"],
                    base["classification_locked"],
                    base["tmdb_id"],
                    base["anilist_id"],
                    base["local_poster_path"],
                    base["poster_url"],
                ),
            )
        self.conn.commit()

    def _rows(self):
        return {
            int(row["id"]): dict(row)
            for row in self.conn.execute("SELECT * FROM media_items")
        }

    def test_pack_numbering_does_not_promote_general_movie_pack_to_tv_show(self):
        self._insert(
            [
                {"id": index + 1, "file_name": name, "content_category": "general_movie"}
                for index, name in enumerate(FILES)
            ]
        )
        db.consolidate_series_groups(self.conn)
        rows = self._rows()
        self.assertEqual({row["content_category"] for row in rows.values()}, {"general_movie"})
        self.assertEqual({row["series_title"] for row in rows.values()}, {"ShoplyfterMYLF"})
        self.assertEqual(sorted(row["episode_num"] for row in rows.values()), [1, 2, 3])

    def test_tv_master_cannot_pull_adult_site_rip_pack_out_of_english_adult(self):
        rows = [
            {"id": index + 1, "file_name": name, "content_category": "english_adult"}
            for index, name in enumerate(FILES)
        ]
        rows.append(
            {
                "id": 4,
                "torbox_item_id": "777",
                "parent_name": "Mainstream Series",
                "file_name": "ShoplyfterMYLF.S01E01.mp4",
                "title": "ShoplyfterMYLF S01E01",
                "content_category": "tv_show",
                "series_title": "ShoplyfterMYLF",
                "season_num": 1,
                "episode_num": 1,
            }
        )
        self._insert(rows)
        db.consolidate_series_groups(self.conn)
        result = self._rows()
        self.assertEqual(result[1]["content_category"], "english_adult")
        self.assertEqual(result[2]["content_category"], "english_adult")
        self.assertEqual(result[3]["content_category"], "english_adult")
        self.assertEqual(result[4]["content_category"], "tv_show")
        self.assertEqual(result[1]["series_title"], "ShoplyfterMYLF")


class RepairHelperTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tbh-adult-pack-repair-")
        self.old = {
            name: getattr(db, name)
            for name in (
                "DATA_DIR",
                "DB_DIR",
                "DB_PATH",
                "BACKUP_DIR",
                "CACHE_DIR",
                "PLAYLIST_DIR",
            )
        }
        root = self.tmp.name
        db.DATA_DIR = root
        db.DB_DIR = os.path.join(root, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "torbox_media_hub.db")
        db.BACKUP_DIR = os.path.join(root, "backups")
        db.CACHE_DIR = os.path.join(root, "cache")
        db.PLAYLIST_DIR = os.path.join(root, "playlists")
        for path in (db.DB_DIR, db.BACKUP_DIR, db.CACHE_DIR, db.PLAYLIST_DIR):
            os.makedirs(path, exist_ok=True)
        db.init_db()
        now = "2027-01-01T00:00:00"
        with db.get_connection() as conn:
            for index, name in enumerate(FILES, start=1):
                conn.execute(
                    """INSERT INTO media_items (
                         unique_key, source_type, torbox_kind, torbox_item_id,
                         parent_name, file_name, title, content_category,
                         classification_status, classification_method,
                         category_confidence, classification_signals_json,
                         is_adult, created_at, updated_at
                       ) VALUES (?, 'cloud', 'torrent', '183639572', ?, ?, ?,
                                 'tv_show', 'classified', 'title_plus_year', 82,
                                 '["recognizable_title", "release_year"]', 0, ?, ?)""",
                    (f"repair-fixture-{index}", PARENT, name, name, now, now),
                )
            conn.commit()

    def tearDown(self):
        for name, value in self.old.items():
            setattr(db, name, value)
        self.tmp.cleanup()

    def _rows(self):
        with db.get_connection() as conn:
            return [
                dict(row)
                for row in conn.execute(
                    "SELECT * FROM media_items ORDER BY id"
                ).fetchall()
            ]

    def test_dry_run_plans_but_does_not_mutate(self):
        before = self._rows()
        report = db.repair_adult_site_rip_pack_series(apply=False)
        self.assertTrue(report["ok"])
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["candidate_rows"], 3)
        self.assertEqual(report["groups"][0]["video_files"], 3)
        self.assertEqual(self._rows(), before)

    def test_apply_reclassifies_groups_and_records_history(self):
        report = db.repair_adult_site_rip_pack_series(apply=True)
        self.assertEqual(report["reclassified"], 3)
        rows = self._rows()
        self.assertEqual({row["content_category"] for row in rows}, {"english_adult"})
        self.assertEqual({row["classification_method"] for row in rows}, {"known_adult_site_rip_parent"})
        self.assertEqual({row["classification_status"] for row in rows}, {"classified"})
        self.assertEqual({row["series_title"] for row in rows}, {"ShoplyfterMYLF"})
        self.assertEqual(sorted(row["episode_num"] for row in rows), [1, 2, 3])
        self.assertEqual({row["is_adult"] for row in rows}, {1})
        with db.get_connection() as conn:
            history = conn.execute(
                "SELECT changed_by FROM media_classification_history"
            ).fetchall()
            audit = conn.execute("SELECT * FROM pack_audit").fetchall()
        self.assertEqual([row[0] for row in history], ["repair_adult_site_rip_pack"] * 3)
        self.assertEqual(len(audit), 1)
        self.assertEqual(audit[0]["decision"], "grouped")
        self.assertEqual(audit[0]["reason"], "auto")
        self.assertEqual(db.repair_adult_site_rip_pack_series(apply=False)["candidate_rows"], 0)

    def test_locked_pack_is_not_touched(self):
        with db.get_connection() as conn:
            conn.execute("UPDATE media_items SET classification_locked=1 WHERE id=1")
            conn.commit()
        report = db.repair_adult_site_rip_pack_series(apply=True)
        self.assertEqual(report["candidate_rows"], 0)
        self.assertEqual(report["reclassified"], 0)
        self.assertEqual({row["content_category"] for row in self._rows()}, {"tv_show"})


if __name__ == "__main__":
    unittest.main()
