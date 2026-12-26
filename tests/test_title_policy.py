"""Single title-naming policy golden tests (docs/TMH_TITLE_NAMING.md N1-N9)."""

import os
import tempfile
import unittest

import classification_engine as class_eng
import database_manager as db
import metadata_engine as meta_eng
import title_policy


GOLDEN_RELEASE_CASES = [
    # (filename, parent, expected title, expected category, season, episode)
    ("SPIDER-MAN.2002.1080p.BluRay.mkv", "", "SPIDER-MAN", "general_movie", None, None),
    ("(500).Days.of.Summer.2009.1080p.mkv", "", "(500) Days of Summer", "general_movie", None, None),
    ("[REC]2.2009.1080p.mkv", "", "REC 2", "general_movie", None, None),
    ("X-MEN.2000.1080p.mkv", "", "X-MEN", "general_movie", None, None),
    ("9-1-1.S01E01.1080p.mkv", "", "9-1-1", "tv_show", 1, 1),
    ("Severance.S02E01.Hello.Ms.Cobel.1080p.mkv", "", "Severance", "tv_show", 2, 1),
    ("Nosferatu.1922.1080p.mkv", "", "Nosferatu", "general_movie", None, None),
    ("1917.2019.1080p.mkv", "", "1917", "general_movie", None, None),
    ("[SubsPlease] One Piece - 1085 (1080p).mkv", "", "One Piece", "anime", 1, 1085),
    ("[SubsPlease] Sousou no Frieren - 12 (1080p) [ABCD1234].mkv", "", "Sousou no Frieren", "anime", 1, 12),
    ("[Group] Doupo Cangqiong - 105 [1080p].mkv", "", "Doupo Cangqiong", "donghua", 1, 105),
    ("BrandX.23.08.15.Scene.Title.XXX.1080p.MP4-WRB", "", "Scene Title", "english_adult", None, None),
    ("video.mkv", "My Great Series S02", "My Great Series", "tv_show", 2, None),
]


class TitlePolicyCleanTests(unittest.TestCase):
    def test_golden_clean_title_rules(self):
        cases = {
            "SPIDER-MAN.2002.1080p.BluRay.mkv": "SPIDER-MAN",
            "(500).Days.of.Summer.2009.1080p.mkv": "(500) Days of Summer",
            "[REC]2.2009.1080p.mkv": "REC 2",
            "X-MEN.2000.1080p.mkv": "X-MEN",
            "9-1-1.S01E01.1080p.mkv": "9-1-1",
            "Nosferatu.1922.1080p.mkv": "Nosferatu",
            "1917.2019.1080p.mkv": "1917",
            "2012 (2009).mkv": "2012",
            "[SubsPlease] One Piece - 1085 (1080p).mkv": "One Piece",
            "One Piece - 1085": "One Piece",
            "Blade Runner.2049.Final.Cut.mkv": "Blade Runner 2049",
            "Movie.Title.2025-FLUX.mkv": "Movie Title",
            "My Great Series S02": "My Great Series",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(title_policy.clean_title(raw), expected)

    def test_clean_title_is_idempotent(self):
        samples = [case[0] for case in GOLDEN_RELEASE_CASES] + [
            "www.Example.org - Blade.Runner.2049.2017.1080p.AMZN.WEB-DL.DDP5.1-FLUX.mkv",
            "[Oshi no Ko].S01E01.mkv",
            "Movie.Title.2025-FLUX.mkv",
            "Blade Runner 2049 Final Cut",
            "[REC] 2007 1080p BluRay.mkv",
        ]
        for raw in samples:
            with self.subTest(raw=raw):
                once = title_policy.clean_title(raw)
                self.assertEqual(title_policy.clean_title(once), once)

    def test_parent_mode_drops_all_brackets(self):
        self.assertEqual(
            title_policy.clean_title("Fucking The Boss 3 (Digital Sin)", keep_brackets=False),
            "Fucking The Boss 3",
        )

    def test_fold_identity_title(self):
        self.assertEqual(title_policy.fold_identity_title("Amélie"), "amelie")
        self.assertEqual(title_policy.fold_identity_title("Fast & Furious"), "fast and furious")
        self.assertEqual(title_policy.fold_identity_title("Fast and Furious"), "fast and furious")
        self.assertEqual(title_policy.fold_identity_title("Spider-Man"), "spider man")
        self.assertEqual(title_policy.fold_identity_title("Spider Man"), "spider man")
        self.assertEqual(title_policy.fold_identity_title("9-1-1"), "9 1 1")
        # The leading article is kept.
        self.assertEqual(title_policy.fold_identity_title("The Office"), "the office")
        # Non-Latin titles keep their characters instead of folding to empty.
        self.assertEqual(title_policy.fold_identity_title("葬送のフリーレン"), "葬送のフリーレン")


class TitlePolicyPipelineTests(unittest.TestCase):
    def test_parse_release_structure_golden(self):
        for filename, parent, expected_title, expected_cat, season, episode in GOLDEN_RELEASE_CASES:
            with self.subTest(filename=filename):
                parsed = meta_eng.parse_release_structure(filename, parent)
                self.assertEqual(parsed["clean_series_title"], expected_title)
                self.assertEqual(parsed["pre_category"], expected_cat)
                if season is not None:
                    self.assertEqual(parsed["season_num"], season)
                if episode is not None:
                    self.assertEqual(parsed["episode_num"], episode)

    def test_jav_code_is_preserved_and_title_deduplicated(self):
        parsed = meta_eng.parse_release_structure("www.site.com@SSIS-001-uncensored-4k.mp4")
        self.assertEqual(parsed["pre_category"], "jav")
        self.assertEqual(parsed["clean_series_title"], "SSIS-001")
        self.assertEqual(parsed["jav_code"], "SSIS-001")
        self.assertEqual(
            meta_eng._strip_jav_code_prefix("SSIS-001 Some Title", "SSIS-001"),
            "Some Title",
        )
        self.assertEqual(
            meta_eng._strip_jav_code_prefix("SSIS-001", "SSIS-001"),
            "SSIS-001",
        )

    def test_four_digit_episode_and_combined_episode_pattern(self):
        self.assertEqual(meta_eng._extract_season_episode("Show S01E1000"), (1, 1000))
        self.assertEqual(meta_eng._extract_season_episode("One Piece - 1085"), (1, 1085))

    def test_normalize_media_title_matches_clean_search_title(self):
        samples = [
            "SPIDER-MAN.2002.1080p.BluRay.mkv",
            "[REC]2.2009.1080p.mkv",
            "(500).Days.of.Summer.2009.1080p.mkv",
            "[SubsPlease] Anime.Title.S01E02.1080p.WEB-DL.mkv",
        ]
        for raw in samples:
            with self.subTest(raw=raw):
                self.assertEqual(
                    class_eng.normalize_media_title(raw),
                    meta_eng.clean_search_title(raw),
                )


class SeriesMetaIdentityMigrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.old_paths = {
            "DB_DIR": db.DB_DIR, "DB_PATH": db.DB_PATH, "BACKUP_DIR": db.BACKUP_DIR,
            "CACHE_DIR": db.CACHE_DIR, "PLAYLIST_DIR": db.PLAYLIST_DIR,
            "STATIC_DIR": db.STATIC_DIR,
        }

        def restore():
            for name, value in self.old_paths.items():
                setattr(db, name, value)

        self.addCleanup(restore)
        db.DB_DIR = os.path.join(self.temp_dir.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "test.db")
        db.BACKUP_DIR = os.path.join(self.temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(self.temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(self.temp_dir.name, "playlists")
        db.STATIC_DIR = os.path.join(self.temp_dir.name, "static")
        db.init_db()

    def _insert_legacy_meta(self, category, key, **fields):
        values = {
            "category": category,
            "series_key": key,
            "display_title": fields.get("display_title"),
            "aliases_json": fields.get("aliases_json", "[]"),
            "year": fields.get("year"),
            "poster_url": fields.get("poster_url"),
            "plot": fields.get("plot"),
            "genres_json": fields.get("genres_json", "[]"),
            "cast_json": fields.get("cast_json", "[]"),
            "studio": fields.get("studio"),
            "tmdb_id": fields.get("tmdb_id"),
            "anilist_id": fields.get("anilist_id"),
            "updated_at": fields.get("updated_at", "2026-01-01T00:00:00"),
        }
        with db.get_connection() as conn:
            conn.execute(
                "INSERT INTO series_meta (category, series_key, display_title, aliases_json, year, "
                "poster_url, plot, genres_json, cast_json, studio, tmdb_id, anilist_id, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    values["category"], values["series_key"], values["display_title"],
                    values["aliases_json"], values["year"], values["poster_url"],
                    values["plot"], values["genres_json"], values["cast_json"],
                    values["studio"], values["tmdb_id"], values["anilist_id"], values["updated_at"],
                ),
            )
            conn.execute(
                "DELETE FROM schema_migrations WHERE migration_id = ?",
                (db.SERIES_IDENTITY_MIGRATION_ID,),
            )
            conn.commit()

    def _meta_keys(self, category):
        with db.get_connection() as conn:
            rows = conn.execute(
                "SELECT series_key FROM series_meta WHERE category = ? ORDER BY series_key",
                (category,),
            ).fetchall()
        return [row["series_key"] for row in rows]

    def test_rekeys_legacy_title_rows_and_leaves_provider_keys(self):
        self._insert_legacy_meta("general_movie", "general_movie:title:spider-man", display_title="Spider-Man")
        self._insert_legacy_meta("general_movie", "general_movie:title:fast & furious", display_title="Fast & Furious")
        self._insert_legacy_meta("general_movie", "general_movie:title:amelie", display_title="Amelie")
        self._insert_legacy_meta("tv_show", "tv_show:tmdb:123", display_title="Provider Series")
        moved = db.migrate_series_meta_identity_keys()
        self.assertEqual(moved, 2)
        self.assertEqual(
            self._meta_keys("general_movie"),
            [
                "general_movie:title:amelie",
                "general_movie:title:fast and furious",
                "general_movie:title:spider man",
            ],
        )
        self.assertEqual(self._meta_keys("tv_show"), ["tv_show:tmdb:123"])
        self.assertEqual(db.get_series_meta("tv_show", "tv_show:tmdb:123")["display_title"], "Provider Series")

    def test_colliding_rows_merge_without_losing_display_data(self):
        self._insert_legacy_meta(
            "general_movie", "general_movie:title:spider-man",
            display_title="Spider-Man", aliases_json='["Spidey"]',
            year=2002, poster_url="https://cdn.example/spider.jpg",
            updated_at="2026-01-01T00:00:00",
        )
        self._insert_legacy_meta(
            "general_movie", "general_movie:title:spider man",
            display_title="Spider Man Display", aliases_json='["Friendly Neighborhood"]',
            plot="Newer plot", updated_at="2026-02-01T00:00:00",
        )
        moved = db.migrate_series_meta_identity_keys()
        self.assertEqual(moved, 1)
        self.assertEqual(self._meta_keys("general_movie"), ["general_movie:title:spider man"])
        merged = db.get_series_meta("general_movie", "general_movie:title:spider man")
        self.assertEqual(merged["display_title"], "Spider Man Display")
        self.assertEqual(merged["plot"], "Newer plot")
        self.assertEqual(merged["year"], 2002)
        self.assertEqual(merged["poster_url"], "https://cdn.example/spider.jpg")
        self.assertIn("Spidey", merged["aliases"])
        self.assertIn("Friendly Neighborhood", merged["aliases"])
        self.assertIn("Spider-Man", merged["aliases"])

    def test_migration_runs_once(self):
        self._insert_legacy_meta("anime", "anime:title:spider-man", display_title="Spider-Man")
        self.assertEqual(db.migrate_series_meta_identity_keys(), 1)
        self.assertEqual(db.migrate_series_meta_identity_keys(), 0)
        self.assertEqual(self._meta_keys("anime"), ["anime:title:spider man"])


class TitlePolicyIdentityTests(unittest.TestCase):
    def test_derive_series_title_is_idempotent_and_preserves_hyphenated_titles(self):
        for raw, expected in (
            ("SPIDER-MAN", "SPIDER-MAN"),
            ("X-MEN", "X-MEN"),
            ("9-1-1", "9-1-1"),
            ("My Great Series S02", "My Great Series"),
            ("Show Part 2", "Show"),
            ("SPIDER-MAN.2002.1080p.BluRay", "SPIDER-MAN"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(db.derive_series_title(raw), expected)
                self.assertEqual(db.derive_series_title(expected), expected)

    def test_series_identity_key_folds_punctuation_diacritics_and_ampersand(self):
        self.assertEqual(
            db.series_identity_key("general_movie", "Spider-Man"),
            db.series_identity_key("general_movie", "Spider Man"),
        )
        self.assertEqual(
            db.series_identity_key("general_movie", "Amélie"),
            db.series_identity_key("general_movie", "Amelie"),
        )
        self.assertEqual(
            db.series_identity_key("general_movie", "Fast & Furious"),
            db.series_identity_key("general_movie", "Fast and Furious"),
        )
        self.assertEqual(
            db.series_identity_key("tv_show", "9-1-1"),
            "tv_show:title:9 1 1",
        )
        # Provider IDs still win over any title folding.
        self.assertEqual(db.series_identity_key("tv_show", "Dark", tmdb_id=123), "tv_show:tmdb:123")

    def test_legacy_series_meta_title_key_is_still_resolved(self):
        temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        old_paths = {
            "DB_DIR": db.DB_DIR, "DB_PATH": db.DB_PATH, "BACKUP_DIR": db.BACKUP_DIR,
            "CACHE_DIR": db.CACHE_DIR, "PLAYLIST_DIR": db.PLAYLIST_DIR,
            "STATIC_DIR": db.STATIC_DIR,
        }

        def restore():
            for name, value in old_paths.items():
                setattr(db, name, value)

        self.addCleanup(restore)
        db.DB_DIR = os.path.join(temp_dir.name, "database")
        db.DB_PATH = os.path.join(db.DB_DIR, "test.db")
        db.BACKUP_DIR = os.path.join(temp_dir.name, "backups")
        db.CACHE_DIR = os.path.join(temp_dir.name, "cache")
        db.PLAYLIST_DIR = os.path.join(temp_dir.name, "playlists")
        db.STATIC_DIR = os.path.join(temp_dir.name, "static")
        db.init_db()
        legacy_key = "general_movie:title:spider-man"
        meta = db.upsert_series_meta("general_movie", legacy_key, display_title="Spider-Man Display")
        self.assertIsNotNone(meta)
        new_key = db.series_identity_key("general_movie", "Spider-Man")
        self.assertNotEqual(new_key, legacy_key)
        resolved = db.get_series_meta("general_movie", new_key)
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["display_title"], "Spider-Man Display")


if __name__ == "__main__":
    unittest.main()
